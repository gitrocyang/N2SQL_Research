"""对第一轮假完整结果保留回归，并区分展示、意图及系统限制。"""

import sqlite3
from dataclasses import replace

import pytest

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    QueryRequest,
    RequestContext,
    StructuredQuery,
    Template,
)


def fixture(size):
    db = sqlite3.connect(":memory:")
    ddl = "CREATE TABLE orders (id INT)"
    db.execute(ddl)
    db.executemany("INSERT INTO orders VALUES (?)", [(i,) for i in range(size)])
    cat = Catalog.from_ddl(ddl, "s", "postgres", "16")
    ctx = RequestContext("s", frozenset({"orders"}))

    async def execute(plan, _context):
        cur = db.execute(plan.sql, dict(plan.parameters))
        return ExecutionData(tuple(column[0] for column in cur.description), tuple(cur.fetchall()))

    async def authorize(plan, _context):
        return plan

    async def model(_prompt):
        return '{"status":"ok","sql":"SELECT id FROM orders ORDER BY id LIMIT 1"}'

    template = Template(
        "all",
        "s",
        "SELECT id FROM orders ORDER BY id",
        {"orders": "1"},
        questions=("全部订单",),
        verified=True,
    )
    return db, cat, ctx, execute, authorize, model, template


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [0, 1, 2, 3, 10])
@pytest.mark.parametrize("path", ["structured", "dynamic", "template"])
async def test_probe_result_trim_and_not_model_limit(size, path):
    db, cat, ctx, execute, authorize, model, template = fixture(size)
    engine = N2SQL(
        cat,
        llm=model,
        executor=execute,
        authorization=authorize,
        templates=(template,) if path == "template" else (),
        max_rows=2,
    )
    structured = StructuredQuery("orders", fields=("id",)) if path == "structured" else None
    result = await engine.query(QueryRequest("全部订单", ctx, structured))
    assert result.row_count == min(2, size)
    assert result.truncated is (size > 2)
    assert result.complete is (size <= 2)
    assert result.plan.row_limit is not None and result.plan.row_limit.probe
    db.close()


@pytest.mark.asyncio
async def test_explicit_first_n_caps_and_host_tightening():
    db, cat, ctx, execute, authorize, model, _ = fixture(5)
    engine = N2SQL(cat, llm=model, executor=execute, authorization=authorize, max_rows=2)
    front2 = await engine.query(QueryRequest("订单", ctx, limit=2))
    front5 = await engine.query(QueryRequest("订单", ctx, limit=5))
    assert front2.target_satisfied and not front2.complete and front2.row_count == 2
    assert front5.truncated and not front5.complete
    assert front5.plan.row_limit is not None and front5.plan.row_limit.requested == 5

    async def narrower(plan, _context):
        return replace(plan, sql=plan.sql.removesuffix("LIMIT 3") + "LIMIT 1")

    engine = N2SQL(cat, llm=model, executor=execute, authorization=narrower, max_rows=2)
    narrowed = await engine.query(QueryRequest("订单", ctx))
    assert narrowed.row_count == 1 and narrowed.completeness == "unknown" and not narrowed.complete
    engine = N2SQL(
        cat, llm=model, executor=execute, authorization=authorize, max_rows=2, host_max_rows=2
    )
    exact_limit = await engine.query(QueryRequest("订单", ctx))
    assert exact_limit.row_count == 2 and exact_limit.completeness == "unknown"
    db.close()


@pytest.mark.asyncio
async def test_preview_and_offset_remain_partial_and_aggregate_is_complete():
    db, cat, ctx, execute, authorize, model, _ = fixture(150)
    engine = N2SQL(cat, llm=model, executor=execute, authorization=authorize)
    preview = await engine.query(
        QueryRequest("订单", ctx, StructuredQuery("orders", fields=("id",)))
    )
    page = await engine.query(QueryRequest("订单", ctx, offset=149))
    assert preview.row_count == 100 and preview.truncated
    assert preview.plan.row_limit is not None and preview.plan.row_limit.source == "preview"
    assert page.rows == ((149,),) and page.completeness == "unknown"

    async def aggregate_model(_prompt):
        return '{"status":"ok","sql":"SELECT COUNT(*) FROM orders"}'

    engine = N2SQL(
        cat,
        llm=aggregate_model,
        executor=execute,
        authorization=authorize,
        max_rows=2,
        host_max_rows=2,
    )
    aggregate = await engine.query(QueryRequest("订单数", ctx))
    assert aggregate.rows == ((150,),) and aggregate.complete
    db.close()


@pytest.mark.asyncio
async def test_chinese_top_two_not_confused_with_model_limit():
    db, cat, ctx, execute, authorize, model, _ = fixture(5)
    engine = N2SQL(cat, llm=model, executor=execute, authorization=authorize, max_rows=4)
    result = await engine.query(QueryRequest("订单取前二？", ctx))
    assert result.row_count == 2 and result.target_satisfied and not result.complete
    assert result.plan.row_limit is not None and result.plan.row_limit.requested == 2
    unbounded = await engine.query(QueryRequest("全部订单", ctx))
    assert unbounded.row_count == 4 and unbounded.truncated
    assert unbounded.plan.row_limit is not None and unbounded.plan.row_limit.requested is None
    db.close()


@pytest.mark.asyncio
async def test_executor_cannot_prove_end_of_cursor_below_visible_limit():
    db, cat, ctx, execute, authorize, model, _ = fixture(5)

    async def unread_cursor(plan, context):
        rows = await execute(plan, context)
        return replace(rows, rows=rows.rows[:1], exhausted=False)

    request = QueryRequest("全部订单", ctx)
    engine = N2SQL(cat, llm=model, executor=unread_cursor, authorization=authorize, max_rows=4)
    answer = await engine.query(request)
    assert answer.row_count == 1 and answer.completeness == "unknown" and not answer.complete
    assert not answer.truncated  # 未确认游标到底，不等于已经观测到被截断。
    db.close()
