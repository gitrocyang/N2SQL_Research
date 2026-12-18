import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Filter,
    Parameter,
    QueryRequest,
    RequestContext,
    StructuredQuery,
    Template,
)


async def run():
    path = os.environ.get("ANSHANG_DATA_DIR")
    if path:
        sys.path.insert(0, str(Path(path).resolve()))
        from sql_authorization import TablePolicy, authorize
    for dialect, version in [("postgres", "16"), ("mysql", "8")]:
        cat = Catalog.from_ddl(
            "CREATE TABLE sales.orders (id INT, amount INT, dept INT)", "s", dialect, version
        )
        asset = cat.assets[0]
        ctx = RequestContext("s", frozenset({asset.id}))
        for filters in [(), (Filter("amount", ">=", 12),)]:
            q = StructuredQuery(asset.id, fields=("amount",), filters=filters)
            p = await N2SQL(cat).generate(QueryRequest("订单金额", ctx, structured=q))
            print("P0-01", dialect, p.status, p.sql, dict(p.parameters))
            if not path:
                print("缺少案上授权器，宿主对接未验证")
                continue
            try:
                pol = TablePolicy(frozenset({"id", "dept", "amount"}), {"dept": (7,)})
                print(
                    authorize(
                        p.sql,
                        dialect=dialect,
                        namespace="sales",
                        policies={"orders": pol},
                        limit=100,
                    )
                )
            except Exception as exc:
                print(type(exc).__name__, str(exc))

    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE orders(id INT); INSERT INTO orders VALUES(1),(2),(3);")
    cat = Catalog.from_ddl("CREATE TABLE orders(id INT)", "s", "postgres", "16")
    ctx = RequestContext("s", frozenset({"orders"}))

    async def allow_test_only(plan, context):
        return plan

    async def execute(plan, context):
        rows = db.execute(plan.sql, dict(plan.parameters)).fetchmany(3)
        return ExecutionData(("id",), tuple(rows[:2]), truncated=len(rows) > 2)

    engine = N2SQL(cat, authorization=allow_test_only, executor=execute, max_rows=2)
    q = StructuredQuery("orders", fields=("id",))
    r = await engine.query(QueryRequest("全部订单", ctx, structured=q))
    print("P0-02", r.plan.sql, r.row_count, r.truncated, r.complete)
    db.close()

    cat = Catalog.from_ddl(
        "CREATE TABLE orders(id INT, amount INT);CREATE TABLE other(id INT)", "s", "postgres", "16"
    )
    ctx = RequestContext("s", frozenset({"orders"}), identity={"employee_id": 11})
    t = Template(
        "me",
        "s",
        "SELECT amount FROM orders WHERE id = :employee_id",
        {"orders": "1"},
        (Parameter("employee_id", "int", "identity"),),
        ("我的销售额",),
        verified=True,
    )

    async def stub(prompt):
        return json.dumps({"status": "ok", "sql": "SELECT SUM(amount) FROM orders"})

    engine = N2SQL(cat, templates=(t,), llm=stub)
    for question in ("我的销售额", "我的销售额？"):
        p = await engine.generate(QueryRequest(question, ctx))
        print("P0-03", question, p.status, p.strategy, p.sql, dict(p.parameters))

    cat = Catalog.from_ddl(
        "CREATE TABLE sales.orders (id INT, amount INT /* 销售金额 */);"
        "CREATE TABLE sales.clients(id INT, name TEXT);",
        "s",
        "postgres",
        "16",
    )
    ctx = RequestContext("s", frozenset(a.id for a in cat.assets))
    req = QueryRequest("销售金额合计", ctx)
    print(
        "P1-01",
        repr(cat.assets[0].columns[1].description),
        [a.id for a in await N2SQL(cat).discover(req)],
    )

    seen = []

    async def embed(texts):
        seen.append(len(texts))
        return [[1.0, 0.0] for _ in texts]

    engine = N2SQL(cat, embedding=embed)
    await engine.discover(req)
    await engine.discover(req)
    print("P1-02", seen)


asyncio.run(run())
