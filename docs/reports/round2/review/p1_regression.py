import pytest

from n2sql import N2SQL, Catalog, QueryRequest, RequestContext

DDL = """CREATE TABLE sales.orders (id INT, amount INT /* 销售金额 */);
CREATE TABLE sales.clients(id INT, name TEXT);"""


def sample():
    catalog = Catalog.from_ddl(DDL, "s", "postgres", "16")
    context = RequestContext("s", frozenset(a.id for a in catalog.assets))
    return catalog, QueryRequest("销售金额合计", context)


@pytest.mark.asyncio
async def test_import_keeps_field_comment_and_finds_asset():
    catalog, request = sample()
    assert catalog.assets[0].columns[1].description == "销售金额"
    assert [a.table for a in await N2SQL(catalog).discover(request)] == ["orders"]


@pytest.mark.asyncio
async def test_same_engine_encodes_assets_only_once():
    catalog, request = sample()
    batches = []

    async def embed(texts):
        batches.append(len(texts))
        return [[1.0, 0.0] for _ in texts]

    engine = N2SQL(catalog, embedding=embed)
    await engine.discover(request)
    await engine.discover(request)
    assert sorted(batches) == [1, 1, 2]
