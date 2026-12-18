"""上下文的五种表示共享授权范围、业务口径和预算。"""

from dataclasses import replace

import pytest

from n2sql import (
    CONTEXT_FORMATS,
    N2SQL,
    Catalog,
    Column,
    Measure,
    Metric,
    QueryExample,
    QueryRequest,
    Relation,
    RequestContext,
    Rule,
)
from n2sql.validation import InvalidQuery


def fixture():
    catalog = Catalog.from_ddl(
        "CREATE TABLE department (id INT PRIMARY KEY); "
        "CREATE TABLE sale (id INT PRIMARY KEY, dept_id INT, amount INT, state VARCHAR(9)); "
        "CREATE TABLE private_cost (id INT PRIMARY KEY)",
        "demo",
        "postgres",
        "17",
    )
    department, sale, private = catalog.assets
    sale = replace(
        sale,
        name="销售订单",
        grain="每单一行",
        columns=(*sale.columns[:3], Column("state", "TEXT", "确认状态", {"已确认": "ok"})),
        relations=(Relation(department.id, "dept_id", "id"), Relation(private.id, "id", "id")),
    )
    catalog = Catalog(catalog.sources, (department, sale, private))
    rules = (
        Rule("仅计入已确认订单", frozenset({"sale"})),
        Rule("不应出现的隐藏规则", frozenset({"private_cost"})),
    )
    examples = (
        QueryExample("销售额", "SELECT SUM(amount) FROM sale", frozenset({"sale"}), "demo", True),
        QueryExample(
            "隐藏示例", "SELECT id FROM private_cost", frozenset({"private_cost"}), "demo", True
        ),
    )
    metrics = (
        Metric("销售额口径", "sale", Measure("sum", "amount", "amount_total")),
        Metric("隐藏指标", "private_cost", Measure("count", "*", "cost_count")),
    )
    request = QueryRequest(
        "查询部门销售额", RequestContext("demo", frozenset({"sale", "department"}))
    )
    return catalog, rules, examples, metrics, request


@pytest.mark.parametrize("kind", CONTEXT_FORMATS)
def test_formats_keep_needed_metadata_and_filter_scope(kind):
    catalog, rules, examples, metrics, request = fixture()
    engine = N2SQL(catalog, rules=rules, examples=examples, metrics=metrics, context_format=kind)
    rendered = engine.build_context(request, catalog.assets)
    for fragment in (
        "postgres",
        "17",
        "部门销售额",
        "department",
        "dept_id",
        "many-to-one",
        "amount",
        "每单一行",
        "仅计入已确认订单",
        "销售额口径",
        "SELECT SUM(amount) FROM sale",
    ):
        assert fragment in rendered
    for fragment in ("private_cost", "隐藏规则", "隐藏指标", "隐藏示例"):
        assert fragment not in rendered
    if kind in {"ddl", "hybrid"}:
        assert 'CREATE TABLE "sale"' in rendered
    elif kind == "markdown":
        assert '### 资产 "sale"' in rendered
    elif kind == "semantic":
        assert '资产 {"id":"sale"' in rendered


@pytest.mark.parametrize("kind", CONTEXT_FORMATS)
def test_formats_apply_same_budget(kind):
    catalog, rules, examples, metrics, request = fixture()
    engine = N2SQL(
        catalog,
        rules=rules,
        examples=examples,
        metrics=metrics,
        context_format=kind,
        max_context_chars=1500,
    )
    with pytest.raises(InvalidQuery, match="预算"):
        engine.build_context(replace(request, question="检索" * 1000), catalog.assets)
