"""元数据、检索和方言契约的防御性测试。"""

import asyncio

import pytest

from n2sql import N2SQL, Asset, Catalog, Column, QueryRequest, RequestContext, Source
from n2sql.validation import InvalidQuery, validate_sql


def test_foreign_key_and_authorized_discovery():
    ddl = """
    CREATE TABLE customer (id INT PRIMARY KEY);
    CREATE TABLE sale (id INT PRIMARY KEY, customer_id INT,
    CONSTRAINT fk_customer FOREIGN KEY (customer_id) REFERENCES customer(id));
    """
    catalog = Catalog.from_ddl(ddl, "demo", "postgres")
    assert catalog.assets[1].relations[0].target_asset == "customer"
    assert catalog.assets[0].primary_key == ("id",)
    engine = N2SQL(catalog)
    context = RequestContext("demo", frozenset({"sale", "customer"}))
    assert {a.id for a in asyncio.run(engine.discover(QueryRequest("sale", context)))} == {
        "sale",
        "customer",
    }
    restricted = RequestContext("demo", frozenset({"sale"}))
    assert {a.id for a in asyncio.run(engine.discover(QueryRequest("sale", restricted)))} == {
        "sale"
    }


def test_duplicate_table_across_sources_is_scoped():
    a = Asset("sales", "west", "sales", (Column("id"),), name="西区订单")
    b = Asset("sales", "east", "sales", (Column("id"),), name="东区订单")
    cat = Catalog((Source("west", "postgres"), Source("east", "mysql")), (a, b))
    req = QueryRequest("订单", RequestContext("west", frozenset({"sales"})))
    assert asyncio.run(N2SQL(cat).discover(req)) == (a,)


def test_mysql_57_rejects_modern_window_syntax():
    catalog = Catalog.from_ddl("CREATE TABLE sale (id INT, amount INT)", "demo", "mysql", "5.7")
    with pytest.raises(InvalidQuery, match="MySQL"):
        validate_sql(
            "SELECT ROW_NUMBER() OVER(ORDER BY id) FROM sale",
            catalog.sources[0],
            catalog.assets,
            {},
            10,
        )


def test_unknown_field_and_limit():
    catalog = Catalog.from_ddl("CREATE TABLE sale (id INT, amount INT)", "demo", "postgres")
    with pytest.raises(InvalidQuery):
        validate_sql("SELECT missing FROM sale", catalog.sources[0], catalog.assets, {}, 10)
    result, ids = validate_sql(
        "SELECT id FROM sale LIMIT 200", catalog.sources[0], catalog.assets, {}, 10
    )
    assert result.endswith("LIMIT 10")
    assert ids == ("sale",)


@pytest.mark.parametrize("dialect", ["mysql", "postgres"])
def test_unified_named_parameter_contract(dialect):
    catalog = Catalog.from_ddl("CREATE TABLE sales (department INT)", "demo", dialect)
    sql, _ = validate_sql(
        "SELECT department FROM sales WHERE department = :department",
        catalog.sources[0],
        catalog.assets,
        {"department": 7},
        10,
    )
    assert " = :department" in sql


def test_public_context_uses_canonical_authorized_metadata():
    a = Asset("sales", "west", "sales", (Column("public_column"),))
    b = Asset("catalog", "west", "catalog", (Column("private_column"),))
    overridden = Asset("sales", "west", "sales", (Column("forged_column"),))
    engine = N2SQL(Catalog((Source("west", "postgres"),), (a, b)))
    request = QueryRequest("sales", RequestContext("west", frozenset({"sales"})))
    context = engine.build_context(request, (overridden, b))
    assert "public_column" in context
    assert "private_column" not in context and "forged_column" not in context


def test_postgres_join_cte_aggregate_structure():
    catalog = Catalog.from_ddl(
        "CREATE TABLE buyer (id INT PRIMARY KEY); CREATE TABLE sale (id INT, buyer_id INT, amount INT)",
        "demo",
        "postgres",
    )
    sql, assets = validate_sql(
        "WITH totals AS (SELECT buyer_id, SUM(amount) AS total FROM sale GROUP BY buyer_id) "
        "SELECT buyer.id, totals.total FROM buyer JOIN totals ON buyer.id = totals.buyer_id "
        "ORDER BY totals.total DESC",
        catalog.sources[0],
        catalog.assets,
        {},
        10,
    )
    assert assets == ("buyer", "sale")
    assert "GROUP BY buyer_id" in sql and sql.endswith("LIMIT 10")
