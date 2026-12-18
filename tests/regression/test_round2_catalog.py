"""第二轮：真实字典语义、权限投影、向量成本及上下文预算回归。"""

import asyncio
from dataclasses import replace

import pytest

from n2sql import N2SQL, Catalog, QueryRequest, RequestContext, Source
from n2sql.catalog import AssetVectorCache, discover
from n2sql.context import budgeted_context
from n2sql.dictionary import import_host_dictionary, project_host_dictionary
from n2sql.models import QueryExample


def test_ddl_import_without_manual_labels() -> None:
    catalog = Catalog.from_ddl(
        "CREATE TABLE sales.orders (id INT, amount INT /* 销售金额 */);"
        "CREATE TABLE sales.clients(id INT, name TEXT);",
        "s",
        "postgres",
        "16",
    )
    request = QueryRequest(
        "销售金额合计", RequestContext("s", frozenset(a.id for a in catalog.assets))
    )
    assert catalog.assets[0].columns[1].description == "销售金额"
    assert [a.id for a in asyncio.run(N2SQL(catalog).discover(request))] == ["sales.orders"]

    postgres = Catalog.from_ddl(
        "CREATE TABLE sales.orders(amount INT);"
        "COMMENT ON COLUMN sales.orders.amount IS '销售金额';"
        "COMMENT ON TABLE sales.orders IS '销售订单';",
        "s",
        "postgres",
    )
    mysql = Catalog.from_ddl(
        "CREATE TABLE sales.orders(amount INT COMMENT '销售金额') COMMENT='销售订单';",
        "s",
        "mysql",
    )
    assert all(c.assets[0].description == "销售订单" for c in (mysql, postgres))
    assert all(c.assets[0].columns[0].description == "销售金额" for c in (mysql, postgres))
    with pytest.raises(ValueError, match="未定义"):
        Catalog.from_ddl(
            "CREATE TABLE t(id INT); COMMENT ON COLUMN t.nope IS '未知';", "s", "postgres"
        )


def test_host_dictionary_visible_scope_and_same_name() -> None:
    raw = {
        "tableId": 77,
        "tableName": "orders",
        "tableSchema": "sales",
        "tableComment": "工资明细",
        "grain": "企业订单",
        "confirmed": True,
        "version": 8,
        "columns": [
            {"columnId": 1, "columnName": "amount", "dataType": "INT", "commentText": "销售金额"},
            {"columnId": 2, "columnName": "salary", "dataType": "INT", "commentText": "工资明细"},
        ],
        "indexes": [{"indexId": 9, "columnIds": [2, 1], "primary": True}],
        "foreignKeys": [
            {
                "foreignKeyId": 10,
                "columnIds": [2, 1],
                "targetTableId": 77,
                "targetColumnIds": [2, 1],
            }
        ],
        "rules": ["不得公开工资明细"],
    }
    catalog = import_host_dictionary(
        (Source("east", "postgres"), Source("west", "postgres")),
        ({**raw, "sourceId": "east"}, {**raw, "sourceId": "west"}),
    )
    order = catalog.assets[0]
    assert order.id == "77" and order.version == "8" and order.confirmed
    assert order.primary_key == ("salary", "amount")
    assert [(r.column, r.target_column) for r in order.relations] == [
        ("salary", "salary"),
        ("amount", "amount"),
    ]
    sliced = project_host_dictionary(catalog, "east", {"77": frozenset({"1"})})
    (east,) = sliced.assets
    assert east.source_id == "east" and east.columns[0].id == "1"
    assert not east.relations and not east.rules and not east.indexes and not east.primary_key
    assert not east.description
    rendered = budgeted_context(
        "semantic", sliced.sources[0], "销售金额合计", sliced.assets, [], [], [], 2000
    )
    assert "销售金额" in rendered and "salary" not in rendered and "工资" not in rendered


def test_engine_embedding_repeated_catalog_encodes_no_extra_assets() -> None:
    catalog = Catalog.from_ddl(
        "CREATE TABLE sales.orders(id INT); CREATE TABLE sales.clients(id INT);", "s", "postgres"
    )
    calls = []

    async def embedding(texts):
        calls.append(len(texts))
        return [[1.0, 0.0] for _ in texts]

    engine = N2SQL(catalog, embedding=embedding)
    request = QueryRequest("订单", RequestContext("s", frozenset(a.id for a in catalog.assets)))

    async def exercise():
        await engine.discover(request)
        await engine.discover(request)

    asyncio.run(exercise())
    assert calls == [1, 2, 1]


def test_cache_updates_scope_model_revocation_and_disabled_path() -> None:
    east = Catalog.from_ddl(
        "CREATE TABLE orders(amount INT /* 销售金额 */,salary INT /* 工资 */);"
        "CREATE TABLE clients(id INT);",
        "east",
        "postgres",
    )
    west = Catalog.from_ddl("CREATE TABLE orders(amount INT);", "west", "postgres")
    catalog = Catalog(east.sources + west.sources, east.assets + west.assets)
    cache = AssetVectorCache(20)
    logs = []

    async def embedding(texts):
        logs.append(tuple(texts))
        return [[1.0, 0.0] for _ in texts]

    async def run(cat, context, version="v1", enabled=True):
        logs.clear()
        result = await discover(
            cat,
            context,
            "销售金额",
            embedding=embedding if enabled else None,
            cache=cache,
            model_version=version,
        )
        return result, [len(batch) for batch in logs]

    ctx = RequestContext("east", frozenset({"orders", "clients"}), user_id="alice")
    assert asyncio.run(run(catalog, ctx))[1] == [1, 2]
    assert asyncio.run(run(catalog, ctx))[1] == [1]
    edited = replace(catalog, assets=(replace(east.assets[0], version="2"), *catalog.assets[1:]))
    assert asyncio.run(run(edited, ctx))[1] == [1, 1]
    assert asyncio.run(run(edited, ctx, "v2"))[1] == [1, 2]
    sliced = replace(
        ctx, allowed_columns={"orders": frozenset({"amount"}), "clients": frozenset({"id"})}
    )
    assert asyncio.run(run(edited, sliced, "v2"))[1] == [1, 1]
    assert all("salary" not in line and "工资" not in line for group in logs for line in group)
    assert asyncio.run(run(edited, replace(sliced, source_id="west"), "v2"))[1] == [1, 1]
    result, sizes = asyncio.run(
        run(edited, replace(sliced, allowed_assets=frozenset({"clients"})), "v2")
    )
    assert [a.id for a in result] == ["clients"] and sizes == [1]
    removed = replace(edited, assets=edited.assets[1:])
    assert [a.id for a in asyncio.run(run(removed, sliced, "v2"))[0]] == ["clients"]
    assert asyncio.run(run(edited, sliced, "v2", enabled=False))[1] == []


def test_budget_preserves_fields_and_rules_or_requests_clarification() -> None:
    cat = Catalog.from_ddl(
        "CREATE TABLE parent(id INT PRIMARY KEY);"
        "CREATE TABLE child(id INT, parent_id INT, FOREIGN KEY (parent_id) REFERENCES parent(id));",
        "s",
        "postgres",
    )
    rules = ["已确认规则：沿 parent_id 关联"]
    arguments = ("json", cat.sources[0], "查询明细", cat.assets, rules, [])
    huge = QueryExample("旧问题" * 900, "SELECT id FROM child", frozenset({"child"}), "s", True)
    payload = budgeted_context(*arguments, [huge], 2000)
    assert "旧问题" not in payload and "parent_id" in payload and rules[0] in payload
    with pytest.raises(ValueError, match="上下文预算"):
        budgeted_context(*arguments, [huge], 20)


def test_engine_column_scope_filters_external_semantics_and_templates() -> None:
    from n2sql import Measure, Metric, Rule, Template

    catalog = Catalog.from_ddl(
        "CREATE TABLE orders(amount INT /* 销售金额 */,salary INT /* 薪酬 */);",
        "s",
        "postgres",
    )
    scope = RequestContext(
        "s",
        frozenset({"orders"}),
        allowed_columns={"orders": frozenset({"amount"})},
    )
    request = QueryRequest("销售金额", scope)
    engine = N2SQL(
        catalog,
        rules=(Rule("内部口径 salary", frozenset({"orders"})),),
        metrics=(Metric("内部工资指标", "orders", Measure("sum", "salary", "salary_sum")),),
        examples=(
            QueryExample(
                "内部工资示例",
                "SELECT salary FROM orders",
                frozenset({"orders"}),
                "s",
                True,
            ),
        ),
        templates=(
            Template(
                "salary-report",
                "s",
                "SELECT salary FROM orders",
                {"orders": "1"},
                verified=True,
            ),
        ),
    )
    context = engine.build_context(request, catalog.assets)
    assert "amount" in context and "销售金额" in context
    assert not any(value in context for value in ("salary", "薪酬", "内部口径", "内部工资"))
    assert (
        asyncio.run(engine.generate(replace(request, template_id="salary-report"))).status != "ok"
    )


def test_engine_budget_clarifies_before_model_when_key_structure_cannot_fit() -> None:
    columns = ", ".join(f"field_{i}_with_explicit_metadata INT" for i in range(80))
    catalog = Catalog.from_ddl(
        f"CREATE TABLE orders(amount INT /* 销售金额 */, {columns});",
        "s",
        "postgres",
    )
    request = QueryRequest("销售金额合计", RequestContext("s", frozenset({"orders"})))
    calls = 0

    async def llm(prompt: str) -> str:
        nonlocal calls
        calls += 1
        return '{"status":"ok","sql":"SELECT SUM(amount) FROM orders"}'

    plan = asyncio.run(N2SQL(catalog, llm=llm, max_context_chars=1500).generate(request))
    assert plan.status == "clarify"
    assert "预算" in plan.error
    assert calls == 0
