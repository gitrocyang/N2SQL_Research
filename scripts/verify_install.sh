#!/usr/bin/env sh
# 通过仓库外的全新环境验证 wheel，而不是验证源码导入。
set -eu
repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export UV_CACHE_DIR=${UV_CACHE_DIR:-/tmp/n2sql-uv-cache}
(cd "$repo" && uv build --wheel --out-dir "$tmp/dist")
uv venv --python 3.12 "$tmp/venv"
uv pip install --python "$tmp/venv/bin/python" "$tmp"/dist/*.whl
cd "$tmp"
"$tmp/venv/bin/python" -I - <<'PY'
import asyncio
import importlib.metadata as metadata
import importlib.util
import sqlite3
from pathlib import Path

import n2sql
from n2sql import Catalog, ExecutionData, Filter, N2SQL, QueryRequest, RequestContext, StructuredQuery

assert Path(n2sql.__file__).is_relative_to(Path.cwd() / "venv")
assert importlib.util.find_spec("vanna") is None
assert not any("vanna" in x.lower() for x in metadata.requires("n2sql") or [])

async def main():
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, quantity INTEGER)")
        db.executemany("INSERT INTO items VALUES (?, ?)", [(1, 12), (2, 18)])
        catalog = Catalog.from_ddl(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, quantity INTEGER)",
            "fixture", "postgres", "16",
        )
        asset = catalog.assets[0]
        context = RequestContext("fixture", frozenset({asset.id}))
        request = QueryRequest(
            "读取测试库存", context,
            structured=StructuredQuery(
                asset.id, fields=("id", "quantity"),
                filters=(Filter("quantity", ">=", 12),), order_by=(("id", False),),
            ),
        )

        async def authorize(plan, ctx):
            return plan if ctx == context and set(plan.asset_ids) == {asset.id} else None

        async def execute(plan, ctx):
            assert ctx == context
            cursor = db.execute(plan.sql, dict(plan.parameters))
            return ExecutionData(tuple(x[0] for x in cursor.description), tuple(cursor.fetchall()))

        engine = N2SQL(metadata=catalog, authorization=authorize, executor=execute)
        plan = await engine.generate(request)
        assert plan.status == "ok" and tuple(plan.parameters.values()) == (12,), plan
        result = await engine.query(request)
        assert result.status == "ok" and result.rows == ((1, 12), (2, 18)), result
        blocked = await N2SQL(metadata=catalog, executor=execute).query(request)
        assert blocked.status == "denied", blocked
        print("通过：独立 wheel 安装、隔离导入、无 Vanna、实际合成 SQLite 查询及授权边界。")

asyncio.run(main())
PY
