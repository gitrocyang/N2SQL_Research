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

from sqlglot import exp
from n2sql import (
    Catalog, ExecutionData, Filter, N2SQL, Parameter, QueryRequest, RequestContext,
    StructuredQuery, Template,
)
from n2sql.host_adapter import HostAdapter, HostApproval
import n2sql

assert Path(n2sql.__file__).is_relative_to(Path.cwd() / "venv")
assert metadata.version("n2sql") == "0.2.0"
assert importlib.util.find_spec("vanna") is None
assert not any("vanna" in x.lower() for x in metadata.requires("n2sql") or [])


async def main():
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE items (employee_id INTEGER, quantity INTEGER, dept INTEGER)")
        db.executemany(
            "INSERT INTO items VALUES (?, ?, ?)",
            [(11, 12, 7), (12, 18, 7), (11, 25, 7), (11, 90, 8)],
        )
        catalog = Catalog.from_ddl(
            "CREATE TABLE items (employee_id INT, quantity INT, dept INT)",
            "fixture", "postgres", "16",
        )
        asset = catalog.assets[0]
        scope = frozenset({asset.id})
        a = RequestContext("fixture", scope, identity={"employee_id": 11}, user_id="a")
        b = RequestContext("fixture", scope, identity={"employee_id": 12}, user_id="b")
        departments = {"a": 7, "b": 7}
        executions = 0

        async def authorize(tree, ctx, candidate):
            department = departments.get(ctx.user_id)
            if department is None or not isinstance(tree, exp.Select):
                return None
            if {table.name for table in tree.find_all(exp.Table)} != {"items"}:
                return None
            if {col.name for col in tree.find_all(exp.Column)} - {"employee_id", "quantity", "dept"}:
                return None
            predicate = exp.EQ(this=exp.column("dept"), expression=exp.Placeholder(this="af0"))
            return HostApproval(tree.where(predicate), {"af0": department})

        async def execute(plan, ctx):
            nonlocal executions
            executions += 1
            cursor = db.execute(plan.sql, dict(plan.parameters))
            return ExecutionData(tuple(x[0] for x in cursor.description), tuple(cursor.fetchall()))

        template = Template(
            "mine", "fixture",
            "SELECT SUM(quantity) AS total FROM items WHERE employee_id = :employee",
            {asset.id: asset.version},
            (Parameter("employee", "int", "identity", key="employee_id"),),
            verified=True,
        )
        bridge = HostAdapter("postgres", authorize)
        engine = N2SQL(
            metadata=catalog, authorization=bridge.authorize, executor=execute,
            templates=(template,), max_rows=2, host_max_rows=3,
        )
        structured = StructuredQuery(
            asset.id, fields=("quantity",),
            filters=(Filter("quantity", ">=", 12),), order_by=(("quantity", False),),
        )
        request = QueryRequest("读取测试库存", a, structured=structured)
        plan = await engine.generate(request)
        assert plan.status == "ok" and tuple(plan.parameters.values()) == (12,), plan
        allowed = await bridge.authorize(plan, a)
        assert allowed is not None and allowed.parameters["af0"] == 7
        assert (await execute(allowed, a)).rows == ((12,), (18,), (25,))

        result = await engine.query(request)
        assert result.rows == ((12,), (18,)) and result.truncated and not result.complete, result
        assert result.plan.row_limit is not None and result.plan.row_limit.probe
        assert not result.target_satisfied

        targeted = await engine.query(QueryRequest("前2条", a, structured=structured, limit=2))
        assert targeted.rows == ((12,), (18,)) and targeted.target_satisfied
        assert not targeted.complete

        mine_a = await engine.query(QueryRequest("按模板查询", a, template_id="mine"))
        mine_b = await engine.query(QueryRequest("按模板查询", b, template_id="mine"))
        assert mine_a.rows == ((37,),) and mine_b.rows == ((18,),)
        assert mine_a.complete and mine_b.complete

        before = executions
        departments.pop("a")
        blocked = await engine.query(request)
        assert blocked.status == "denied" and executions == before, blocked
        print("通过：独立 Wheel，无 Vanna，绑定、授权拒绝、身份切换与结果完整性。")

asyncio.run(main())
PY
