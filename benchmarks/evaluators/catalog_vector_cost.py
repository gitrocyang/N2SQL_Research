"""以计数 Embedding 复测三档规模；不代表真实模型的耗时或费用。"""

import asyncio
import json
from dataclasses import replace
from time import perf_counter

from n2sql import Catalog, RequestContext
from n2sql.catalog import AssetVectorCache, discover


async def trial(size: int) -> dict:
    """每档固定候选，分别记录冷启动、重复及单资产更新。"""
    ddl = ";".join(
        f"CREATE TABLE facts_{i}(id INT, amount INT /* 销售金额 */)" for i in range(size)
    )
    catalog = Catalog.from_ddl(ddl, "synthetic", "postgres")
    scope = RequestContext("synthetic", frozenset(a.id for a in catalog.assets))
    cache = AssetVectorCache()
    sizes = []

    async def embed(texts):
        sizes.append(len(texts))
        return [[1.0, 0.0] for _ in texts]

    updated = replace(
        catalog, assets=(replace(catalog.assets[0], version="2"), *catalog.assets[1:])
    )
    result = {}
    for phase, snapshot, expected in (
        ("冷启动", catalog, size),
        ("重复", catalog, 0),
        ("单资产更新", updated, 1),
    ):
        sizes.clear()
        start = perf_counter()
        await discover(snapshot, scope, "销售金额", embedding=embed, cache=cache)
        assert sizes and sizes[0] == 1 and sum(sizes[1:]) == expected
        result[phase] = {
            "问题编码数": sizes[0],
            "资产编码数": sum(sizes[1:]),
            "资产批次数": len(sizes) - 1,
            "本机替身耗时毫秒": round((perf_counter() - start) * 1000, 3),
        }
    return {"表数": size, **result}


async def main() -> None:
    results = [await trial(size) for size in (10, 40, 150)]
    print(json.dumps({"模式": "合成计数替身", "场景": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
