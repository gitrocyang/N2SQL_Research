"""只在测试启动器创建的原生数据库上核对确定性业务执行。"""

import asyncio
import json
import re
import sys
from pathlib import Path

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Filter,
    Measure,
    Parameter,
    QueryRequest,
    RequestContext,
    StructuredQuery,
    Template,
)

DDL = "CREATE TABLE sale_record(id INTEGER PRIMARY KEY, employee_id INTEGER, amount INTEGER, active INTEGER)"


async def run(dialect, socket):
    path = Path(socket).resolve()
    if not str(path).startswith("/tmp/n2sql-native-check."):
        raise ValueError("仅可使用测试启动器创建的 Unix socket")
    if dialect == "postgres":
        import psycopg

        conn = psycopg.connect(host=str(path), port=55427, user="n2sql", dbname="postgres")
    else:
        import pymysql

        conn = pymysql.connect(unix_socket=str(path), user="root")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            version = cur.fetchone()[0]
            if dialect == "mysql":
                cur.execute("CREATE DATABASE n2sql_synthetic")
                cur.execute("USE n2sql_synthetic")
            cur.execute(DDL)
            cur.executemany(
                "INSERT INTO sale_record VALUES (%s,%s,%s,%s)",
                [(1, 7, 800, 1), (2, 7, 200, 1), (3, 8, 300, 1), (4, 7, 100, 0)],
            )
        conn.commit()
        cat = Catalog.from_ddl(DDL, "fixture", dialect=dialect, version=version)
        actor = RequestContext("fixture", frozenset({"sale_record"}), {"employee_id": 7})

        async def authorize(plan, ctx):
            return plan if set(plan.asset_ids) <= ctx.allowed_assets else None

        async def execute(plan, ctx):
            with conn.cursor() as cur:
                cur.execute("START TRANSACTION READ ONLY")
                try:
                    sql = plan.sql
                    if dialect == "mysql":
                        sql = re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", r"%(\1)s", sql)
                    cur.execute(sql, dict(plan.parameters) or None)
                    return ExecutionData(
                        tuple(x[0] for x in cur.description), tuple(cur.fetchall())
                    )
                finally:
                    conn.rollback()

        calls = 0

        async def model(prompt):
            nonlocal calls
            calls += 1
            # 固定候选只用于打通原生执行链，不计模型准确率。
            return json.dumps(
                {
                    "status": "ok",
                    "sql": "SELECT employee_id, SUM(amount) AS total FROM sale_record "
                    "WHERE active=1 GROUP BY employee_id ORDER BY employee_id",
                }
            )

        template = Template(
            "mine",
            "fixture",
            "SELECT SUM(amount) AS total FROM sale_record WHERE active=1 AND employee_id="
            + ("%(employee_id)s" if dialect == "postgres" else ":employee_id"),
            {"sale_record": "1"},
            (Parameter("employee_id", "int", "identity"),),
            verified=True,
        )
        engine = N2SQL(
            metadata=cat,
            llm=model,
            templates=(template,),
            authorization=authorize,
            executor=execute,
        )
        q = StructuredQuery(
            "sale_record",
            measures=(Measure("sum", "amount", "total"),),
            filters=(Filter("active", "=", 1), Filter("employee_id", "=", 7)),
        )
        for request, expected in (
            (QueryRequest("结构化销售金额", actor, structured=q), ((1000,),)),
            (QueryRequest("我的销售金额", actor, template_id="mine"), ((1000,),)),
            (
                QueryRequest("按 employee_id 分组的 sale_record 销售金额", actor),
                ((7, 1000), (8, 300)),
            ),
        ):
            result = await engine.query(request)
            assert result.status == "ok" and result.rows == expected, (
                request.question,
                result.status,
                result.error,
            )
        assert calls == 1
        blocked = await engine.query(
            QueryRequest("我的销售金额", RequestContext("fixture", frozenset()), template_id="mine")
        )
        assert blocked.status == "denied"
        return {
            "database": dialect,
            "version": version,
            "passed": 4,
            "calls_to_model_double": calls,
            "isolation": "临时 Unix socket，查询事务只读",
        }
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in {"postgres", "mysql"}:
        raise SystemExit("请使用 scripts/benchmark_native.sh 创建临时数据库")
    print(json.dumps(asyncio.run(run(*sys.argv[1:])), ensure_ascii=False))
