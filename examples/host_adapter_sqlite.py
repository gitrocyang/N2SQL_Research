"""合成宿主演示，不代替案上授权器，也不连接业务库。"""

import asyncio
import sqlite3

from sqlglot import exp

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Filter,
    QueryRequest,
    RequestContext,
    StructuredQuery,
)
from n2sql.host_adapter import HostAdapter, HostApproval


async def main():
    catalog = Catalog.from_ddl(
        "CREATE TABLE orders (amount INT, dept INT)", "demo", "postgres", "16"
    )
    asset = catalog.assets[0]
    context = RequestContext("demo", frozenset({asset.id}), user_id="demo-reader")
    department_by_reader = {"demo-reader": 7}

    async def authorize(tree, ctx, params):
        department = department_by_reader.get(ctx.user_id)
        # 仅允许此夹具中的单表查询；生产系统应保留现有完整授权器。
        if department is None or not isinstance(tree, exp.Select):
            return None
        if {table.name for table in tree.find_all(exp.Table)} != {"orders"}:
            return None
        if {column.name for column in tree.find_all(exp.Column)} - {"amount", "dept"}:
            return None
        predicate = exp.EQ(this=exp.column("dept"), expression=exp.Placeholder(this="af0"))
        return HostApproval(tree.where(predicate), {"af0": department})

    with sqlite3.connect(":memory:") as database:
        database.execute("CREATE TABLE orders(amount INT, dept INT)")
        database.executemany(
            "INSERT INTO orders VALUES (?, ?)",
            [(amount, department) for department in (7, 8) for amount in (10, 12, 20)],
        )

        async def execute(plan, ctx):
            return ExecutionData(
                ("amount",), tuple(database.execute(plan.sql, dict(plan.parameters)))
            )

        engine = N2SQL(
            catalog, authorization=HostAdapter("postgres", authorize).authorize, executor=execute
        )
        request = QueryRequest(
            "金额至少十二",
            context,
            structured=StructuredQuery(
                asset.id, fields=("amount",), filters=(Filter("amount", ">=", 12),)
            ),
        )
        result = await engine.query(request)
        assert result.status == "ok" and sorted(result.rows) == [(12,), (20,)]
        print("仅返回有权限部门的 12、20；业务值和行权限值均由驱动绑定。")


if __name__ == "__main__":
    asyncio.run(main())
