import sqlite3
from contextlib import closing

import pytest

from n2sql import N2SQL, Catalog, ExecutionData, Measure, Metric, QueryRequest, RequestContext


@pytest.mark.asyncio
async def test_chinese_question_resolves_confirmed_metric_without_model():
    ddl = "CREATE TABLE orders(id INT, amount INT)"
    catalog = Catalog.from_ddl(ddl, "s", "postgres")
    metric = Metric("销售额", "orders", Measure(function="sum", field="amount", alias="total"))
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(ddl + "; INSERT INTO orders VALUES(1,100),(2,200);")

        async def allow(plan, _):
            return plan

        async def execute(plan, _):
            cursor = db.execute(plan.sql, dict(plan.parameters))
            return ExecutionData(("total",), tuple(cursor.fetchall()))

        engine = N2SQL(catalog, metrics=(metric,), authorization=allow, executor=execute)
        context = RequestContext("s", frozenset({"orders"}))
        result = await engine.query(QueryRequest("查询销售额", context))
        assert result.status == "ok", (result.status, result.error)
        assert result.plan.strategy == "metric"
        assert result.rows == ((300,),)
