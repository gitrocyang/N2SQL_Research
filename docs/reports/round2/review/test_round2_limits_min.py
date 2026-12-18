import sqlite3

import pytest

from n2sql import N2SQL, Catalog, ExecutionData, QueryRequest, RequestContext, StructuredQuery


@pytest.mark.asyncio
async def test_three_input_rows_two_output_must_not_claim_complete():
    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE orders(id INT); INSERT INTO orders VALUES(1),(2),(3);")
    cat = Catalog.from_ddl("CREATE TABLE orders(id INT)", "s", "postgres")

    async def allow(plan, _):
        return plan

    async def execute(plan, _):
        return ExecutionData(("id",), tuple(db.execute(plan.sql, dict(plan.parameters)).fetchall()))

    engine = N2SQL(cat, authorization=allow, executor=execute, max_rows=2)
    result = await engine.query(
        QueryRequest(
            "全部订单",
            RequestContext("s", frozenset({"orders"})),
            structured=StructuredQuery("orders", fields=("id",)),
        )
    )
    assert (
        result.status == "ok" and len(result.rows) == 2 and result.truncated and not result.complete
    )
