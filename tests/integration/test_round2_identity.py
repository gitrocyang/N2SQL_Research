"""经理可见全公司时，模板仍只计算所问的可信人员范围。"""

import sqlite3
from datetime import date

import pytest

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Parameter,
    QueryRequest,
    RequestContext,
    Template,
)


@pytest.mark.asyncio
async def test_own_question_variants_and_fixed_calendar():
    db = sqlite3.connect(":memory:")
    ddl = "CREATE TABLE sales (id INT, employee_id INT, amount INT, sold_at TEXT)"
    db.executescript(
        ddl + "; INSERT INTO sales VALUES(1,11,100,'2025-12-31'),"
        "(2,12,200,'2025-12-15'),(3,13,50,'2026-01-01');"
    )
    cat = Catalog.from_ddl(ddl, "sales-db", "postgres")
    params = (Parameter("eid", "int", "identity", "employee_id"),)
    sql = "SELECT SUM(amount) FROM sales WHERE employee_id = :eid"
    templates = (
        Template("mine", "sales-db", sql, {"sales": "1"}, params, ("我的销售额",), verified=True),
        Template(
            "previous",
            "sales-db",
            sql + " AND sold_at >= :start AND sold_at < :end",
            {"sales": "1"},
            (
                *params,
                Parameter("start", "str", "previous_month_start"),
                Parameter("end", "str", "month_start"),
            ),
            ("我上月的销售额",),
            verified=True,
        ),
    )
    model_calls = 0

    async def model(_prompt):
        nonlocal model_calls
        model_calls += 1
        return '{"status":"ok","sql":"SELECT SUM(amount) FROM sales"}'

    async def allow(plan, _context):
        return plan

    async def execute(plan, _context):
        return ExecutionData(
            ("total",), tuple(db.execute(plan.sql, dict(plan.parameters)).fetchall())
        )

    def ctx(eid=None):
        return RequestContext("sales-db", frozenset({"sales"}), {"employee_id": eid} if eid else {})

    engine = N2SQL(
        cat,
        templates=templates,
        llm=model,
        today=lambda: date(2026, 1, 5),
        authorization=allow,
        executor=execute,
    )
    for question in ("我的销售额", "我的销售额？", " 我 的 销售额 ？ ", "查询本人销售额"):
        answer = await engine.query(QueryRequest(question, ctx(11)))
        assert answer.rows == ((100,),) and answer.plan.strategy == "template"
    assert (await engine.query(QueryRequest("我的销售额？", ctx(12)))).rows == ((200,),)
    previous = await engine.query(QueryRequest("我上个月的销售额？", ctx(11)))
    assert previous.rows == ((100,),)
    assert previous.plan.parameters == {"eid": 11, "start": "2025-12-01", "end": "2026-01-01"}
    absent = await engine.query(QueryRequest("我的销售额？", ctx()))
    assert absent.status == "clarify" and not absent.rows
    for unrelated in ("本部门销售额", "全公司销售额", "指定员工销售额", "我上月的销售额"):
        plan = await engine.generate(QueryRequest(unrelated, ctx(11), template_id="mine"))
        assert plan.status == "clarify"
    assert model_calls == 0
    no_template = N2SQL(cat, llm=model, authorization=allow, executor=execute)
    for question in (
        "我的销售额？",
        "销售额只看我自己",
        "请问我的销售额",
        "请告诉我，我上月销售额",
        "统计一下我的销售额",
    ):
        missed = await no_template.query(QueryRequest(question, ctx(11)))
        assert missed.status == "clarify" and not missed.rows and model_calls == 0
    wrong = Template(
        "wrong",
        "sales-db",
        "SELECT SUM(amount) FROM sales WHERE id = :eid",
        {"sales": "1"},
        params,
        ("我的销售额",),
        verified=True,
    )
    wrong_engine = N2SQL(cat, templates=(wrong,), llm=model)
    assert (await wrong_engine.generate(QueryRequest("我的销售额", ctx(11)))).status == "clarify"
    db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "question",
    [
        "指定员工销售额",
        "员工11销售额",
        "我的和本部门的销售额",
        "我与全公司的销售额",
        "我的销售额及全公司销售额",
    ],
)
async def test_explicit_competing_subjects_do_not_compile_unfiltered_query(question):
    from n2sql import StructuredQuery

    catalog = Catalog.from_ddl("CREATE TABLE sales (employee_id INT, amount INT)", "s", "postgres")
    scope = RequestContext(
        "s", frozenset({"sales"}), {"employee_id": 11}, employee_columns={"sales": "employee_id"}
    )
    request = QueryRequest(question, scope, StructuredQuery("sales", fields=("amount",)))
    plan = await N2SQL(catalog).generate(request)
    assert plan.status == "clarify" and not plan.sql
