"""演示外部授权与绑定执行；只打开当前进程的合成 SQLite 数据库。"""

import asyncio
import sqlite3

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Filter,
    Measure,
    QueryPlan,
    QueryRequest,
    RequestContext,
    StructuredQuery,
)

DDL = """
CREATE TABLE sales (
    id INT PRIMARY KEY,
    department INT NOT NULL,
    amount DECIMAL(16,2) NOT NULL
)
"""


async def main() -> None:
    # 例子只执行 SQLite、MySQL 都支持的语句；生产必须接上自己的数据库适配器。
    catalog = Catalog.from_ddl(DDL, "sample", "mysql", "8.0")
    with sqlite3.connect(":memory:") as connection:
        connection.executescript(DDL + "; INSERT INTO sales VALUES (1, 10, 50), (2, 20, 200);")

        async def authorize(plan: QueryPlan, context: RequestContext) -> QueryPlan | None:
            # 整条规则由宿主提供，本例仅允许合成库内的确定性唯一查询形态。
            expected = (
                "SELECT SUM(`amount`) AS `total` FROM `sales` WHERE `department` = :p0 LIMIT 101"
            )
            if plan.sql != expected or plan.parameters != {
                "p0": context.identity.get("department_id")
            }:
                return None
            return plan

        async def execute(plan: QueryPlan, _context: RequestContext) -> ExecutionData:
            cursor = connection.execute(plan.sql, dict(plan.parameters))
            return ExecutionData(tuple(c[0] for c in cursor.description), tuple(cursor.fetchall()))

        ctx = RequestContext(
            "sample",
            frozenset({"sales"}),
            {"department_id": 10},
            department_columns={"sales": "department"},
        )
        request = QueryRequest(
            "查询我的部门销售额",
            ctx,
            StructuredQuery(
                "sales",
                measures=(Measure("sum", "amount", "total"),),
                filters=(Filter("department", "=", ctx.identity["department_id"]),),
            ),
        )
        result = await N2SQL(catalog, authorization=authorize, executor=execute).query(request)
        if result.status != "ok" or result.rows != ((50,),):
            raise RuntimeError(f"示例查询未通过：{result.status} {result.error}")
        print(f"结果字段：{result.columns}，结果行：{result.rows}")


if __name__ == "__main__":
    asyncio.run(main())
