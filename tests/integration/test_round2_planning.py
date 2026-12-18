"""从中文问题选择可审计策略，跨事实粒度用已验证模板编排。"""

import sqlite3
from datetime import date

import pytest

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Measure,
    Metric,
    QueryRequest,
    RequestContext,
    Template,
)


@pytest.mark.asyncio
async def test_intent_selects_metric_and_structured_without_model():
    db = sqlite3.connect(":memory:")
    ddl = "CREATE TABLE orders (id INT, employee_id INT, amount INT, booked TEXT)"
    db.executescript(
        ddl + "; INSERT INTO orders VALUES(1,11,90,'2025-12-01'),"
        "(2,11,10,'2025-12-31'),(3,11,50,'2026-01-01'),(4,12,200,'2025-12-31');"
    )
    catalog = Catalog.from_ddl(ddl, "s", "postgres", "16")
    scope = RequestContext(
        "s", frozenset({"orders"}), {"employee_id": 11}, employee_columns={"orders": "employee_id"}
    )
    metric = Metric(
        "sale_amount",
        "orders",
        Measure("sum", "amount", "total"),
        questions=("销售额",),
        time_field="booked",
        asset_version="1",
    )
    calls = 0

    async def model(_prompt):
        nonlocal calls
        calls += 1
        return '{"status":"clarify"}'

    async def allow(plan, _scope):
        return plan

    async def execute(plan, _scope):
        cursor = db.execute(plan.sql, dict(plan.parameters))
        return ExecutionData(tuple(c[0] for c in cursor.description), tuple(cursor.fetchall()))

    engine = N2SQL(
        catalog,
        metrics=(metric,),
        llm=model,
        authorization=allow,
        executor=execute,
        today=lambda: date(2026, 1, 9),
    )
    answer = await engine.query(QueryRequest("我上个月的销售额？", scope))
    assert answer.rows == ((100,),) and answer.plan.strategy == "metric"
    assert answer.plan.intent is not None and answer.plan.intent.period == "上月"
    assert answer.plan.intent.subject == "self"
    assert set(answer.plan.parameters.values()) == {"2025-12-01", "2026-01-01", 11}
    count = await engine.query(QueryRequest("orders数量", scope))
    assert count.rows == ((4,),) and count.plan.strategy == "structured"
    assert calls == 0
    db.close()


@pytest.mark.asyncio
async def test_verified_multifact_business_grain_and_zero_denominator():
    db = sqlite3.connect(":memory:")
    ddl = (
        "CREATE TABLE orders (id INT); CREATE TABLE line (order_id INT, amount INT);"
        "CREATE TABLE payment (order_id INT, amount INT); CREATE TABLE refund (order_id INT, amount INT);"
    )
    db.executescript(
        ddl + "INSERT INTO orders VALUES(1),(2),(3);"
        "INSERT INTO line VALUES(1,50),(1,50),(2,100),(3,0);"
        "INSERT INTO payment VALUES(1,10),(1,10),(1,20),(3,1);"
        "INSERT INTO refund VALUES(1,20);"
    )
    cat = Catalog.from_ddl(ddl, "s", "postgres", "16")
    ctx = RequestContext("s", frozenset(a.id for a in cat.assets))
    sql = """
    WITH sold AS (SELECT order_id, SUM(amount) AS sold FROM line GROUP BY order_id),
    paid AS (SELECT order_id, SUM(amount) AS paid FROM payment GROUP BY order_id),
    returned AS (SELECT order_id, SUM(amount) AS refund FROM refund GROUP BY order_id)
    SELECT orders.id, sold.sold - COALESCE(returned.refund, 0) AS net,
           COALESCE(paid.paid, 0) AS payment,
           1.0 * COALESCE(paid.paid, 0) /
           NULLIF(sold.sold - COALESCE(returned.refund, 0), 0) AS ratio
    FROM orders JOIN sold ON orders.id = sold.order_id
    LEFT JOIN paid ON orders.id = paid.order_id
    LEFT JOIN returned ON orders.id = returned.order_id
    ORDER BY orders.id
    """
    template = Template(
        "receipt_ratio",
        "s",
        sql,
        {a.id: a.version for a in cat.assets},
        questions=("各订单的净销售额、回款额和回款率",),
        verified=True,
    )

    async def allow(plan, _scope):
        return plan

    async def execute(plan, _scope):
        cursor = db.execute(plan.sql, dict(plan.parameters))
        return ExecutionData(tuple(c[0] for c in cursor.description), tuple(cursor.fetchall()))

    engine = N2SQL(cat, templates=(template,), authorization=allow, executor=execute)
    result = await engine.query(QueryRequest("各订单的净销售额、回款额和回款率", ctx))
    assert result.rows == ((1, 80, 40, 0.5), (2, 100, 0, 0.0), (3, 0, 1, None))
    mysql57_catalog = Catalog.from_ddl(ddl, "s", "mysql", "5.7")
    result57 = await N2SQL(mysql57_catalog, templates=(template,)).generate(
        QueryRequest("各订单的净销售额、回款额和回款率", ctx)
    )
    assert result57.status == "invalid" and "MySQL 5.7" in result57.error
    db.close()


@pytest.mark.asyncio
async def test_unconfirmed_status_and_noncomparable_period_clarify():
    cat = Catalog.from_ddl("CREATE TABLE sales (amount INT, state TEXT)", "s", "postgres")
    scope = RequestContext("s", frozenset({"sales"}))
    metric = Metric("销售额", "sales", Measure("sum", "amount", "amount"))

    async def model(_prompt):
        raise AssertionError("明确缺少口径时不应调用模型")

    engine = N2SQL(cat, metrics=(metric,), llm=model)
    for q in ("状态为未配置的销售额", "去年与本月销售额同比"):
        assert (await engine.generate(QueryRequest(q, scope))).status == "clarify"


@pytest.mark.asyncio
async def test_explicit_independent_source_plans_not_federated_execution():
    from n2sql import StructuredQuery

    west = Catalog.from_ddl("CREATE TABLE orders (id INT)", "west", "postgres")
    east = Catalog.from_ddl("CREATE TABLE orders (id INT)", "east", "mysql", "8")
    engine = N2SQL(Catalog((*west.sources, *east.sources), (*west.assets, *east.assets)))
    requests = tuple(
        QueryRequest(
            "订单",
            RequestContext(source, frozenset({"orders"})),
            StructuredQuery("orders", fields=("id",)),
        )
        for source in ("west", "east")
    )
    result = await engine.generate_sources(requests)
    assert result.status == "ok"
    assert [(p.source_id, p.asset_ids) for p in result.plans] == [
        ("west", ("orders",)),
        ("east", ("orders",)),
    ]
    assert (await engine.generate_sources(requests, requires_join=True)).status == "clarify"
