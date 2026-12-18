"""使用合成订单和 SQLite 共同 SQL 子集验证调用链。"""

import asyncio
import sqlite3

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    ExecutionError,
    Filter,
    Measure,
    ModelResponse,
    Parameter,
    QueryRequest,
    RequestContext,
    StructuredQuery,
    Template,
)

DDL = "CREATE TABLE sales (id INT PRIMARY KEY, employee INT, amount INT)"


def setup():
    db = sqlite3.connect(":memory:")
    db.executescript(DDL + "; INSERT INTO sales VALUES (1, 4, 40),(2, 5, 70),(3, 4, 10);")
    return db, Catalog.from_ddl(DDL, "demo", "mysql", "8.0")


def test_structured_with_actual_rows_and_binds():
    db, catalog = setup()
    a = RequestContext("demo", frozenset({"sales"}))
    q = StructuredQuery(
        "sales",
        measures=(Measure("sum", "amount", "total"),),
        filters=(Filter("employee", "=", 4),),
    )

    async def authorizer(plan, _context):
        return plan

    async def executor(plan, _context):
        cursor = db.execute(plan.sql, dict(plan.parameters))
        return ExecutionData(tuple(c[0] for c in cursor.description), tuple(cursor.fetchall()))

    engine = N2SQL(catalog, authorization=authorizer, executor=executor)
    result = asyncio.run(engine.query(QueryRequest("", a, q)))
    assert result.status == "ok"
    assert result.columns == ("total",)
    assert result.rows == ((50,),)
    assert result.complete
    db.close()


def test_template_separates_trusted_identities():
    db, catalog = setup()
    template = Template(
        "self",
        "demo",
        "SELECT SUM(amount) FROM sales WHERE employee = :emp",
        {"sales": "1"},
        (Parameter("emp", "int", "identity", "employee"),),
        verified=True,
    )

    async def authorizer(plan, _context):
        return plan

    async def executor(plan, _context):
        rows = tuple(db.execute(plan.sql, dict(plan.parameters)).fetchall())
        return ExecutionData(("total",), rows)

    async def model(_prompt):
        raise AssertionError("模板不应调用模型")

    engine = N2SQL(
        catalog, llm=model, templates=(template,), authorization=authorizer, executor=executor
    )

    async def query(employee):
        ctx = RequestContext("demo", frozenset({"sales"}), {"employee": employee})
        request = QueryRequest("", ctx, parameters={"emp": 99}, template_id="self")
        return await engine.query(request)

    assert asyncio.run(query(4)).rows == ((50,),)
    assert asyncio.run(query(5)).rows == ((70,),)
    db.close()


def test_retry_reauthorizes_and_denial_stops():
    _, catalog = setup()
    events = []

    async def model(_prompt):
        events.append("model")
        return ModelResponse('{"status":"ok","sql":"SELECT amount FROM sales"}', 21)

    async def auth(plan, _context):
        events.append("auth")
        return plan

    async def exec_retry(_plan, _context):
        events.append("execute")
        if events.count("execute") == 1:
            raise ExecutionError("unknown_column")
        return ExecutionData(("amount",), ((40,),))

    r = QueryRequest("sales", RequestContext("demo", frozenset({"sales"})))
    result = asyncio.run(
        N2SQL(catalog, llm=model, authorization=auth, executor=exec_retry).query(r)
    )
    assert result.status == "ok" and result.retries == 1 and result.plan.token_usage == 42
    assert events == ["model", "auth", "execute", "model", "auth", "execute"]

    async def deny(_plan, _context):
        events.append("deny")
        return None

    events.clear()
    result = asyncio.run(
        N2SQL(catalog, llm=model, authorization=deny, executor=exec_retry).query(r)
    )
    assert result.status == "denied" and events == ["model", "deny"]


def test_scoped_metric_filters_and_zero_denominator():
    from n2sql import Metric

    db, catalog = setup()
    metrics = (
        Metric(
            "emp4", "sales", Measure("sum", "amount", "emp4"), filters=(Filter("employee", "=", 4),)
        ),
        Metric(
            "emp5", "sales", Measure("sum", "amount", "emp5"), filters=(Filter("employee", "=", 5),)
        ),
        Metric(
            "ratio",
            "sales",
            Measure("sum", "amount", "ratio"),
            denominator=Measure("count", "*", "count"),
            denominator_filters=(Filter("employee", "=", 9),),
        ),
    )

    async def authorizer(plan, _context):
        return plan

    async def executor(plan, _context):
        cursor = db.execute(plan.sql, dict(plan.parameters))
        return ExecutionData(tuple(c[0] for c in cursor.description), tuple(cursor.fetchall()))

    r = QueryRequest(
        "",
        RequestContext("demo", frozenset({"sales"})),
        StructuredQuery("sales", metric_ids=("emp4", "emp5", "ratio")),
    )
    result = asyncio.run(
        N2SQL(catalog, metrics=metrics, authorization=authorizer, executor=executor).query(r)
    )
    assert result.status == "ok" and result.rows == ((50, 70, None),)
    db.close()
