"""用独立合成宿主验证契约；不等同于现有案上授权器通过。"""

import sqlite3
from dataclasses import replace

import pytest
from sqlglot import exp

from n2sql import (
    N2SQL,
    Catalog,
    ExecutionData,
    Filter,
    Parameter,
    QueryPlan,
    QueryRequest,
    RequestContext,
    StructuredQuery,
    Template,
)
from n2sql.host_adapter import HostAdapter, HostApproval


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
@pytest.mark.parametrize("external", [False, True])
async def test_host_bindings_and_revocation(dialect, external):
    catalog = Catalog.from_ddl(
        "CREATE TABLE orders (amount INT, dept INT, label TEXT, sale_date DATE)",
        "synthetic",
        dialect,
        "16" if dialect == "postgres" else "8",
    )
    asset = catalog.assets[0]
    ctx = RequestContext("synthetic", frozenset({asset.id}), user_id="reader")
    allowed = {"reader": (7, {"amount", "dept", "label", "sale_date"})}
    executions = 0

    async def policy(tree, context, params):
        grant = allowed.get(context.user_id)
        if grant is None or set(c.name for c in tree.find_all(exp.Column)) - grant[1]:
            return None
        if not isinstance(tree, exp.Select):
            return None
        if {table.name for table in tree.find_all(exp.Table)} != {"orders"}:
            return None
        return HostApproval(
            tree.where(exp.EQ(this=exp.column("dept"), expression=exp.Placeholder(this="af0"))),
            {"af0": grant[0]},
        )

    adapter = HostAdapter(dialect, policy)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE orders(amount INT, dept INT, label TEXT, sale_date DATE)")
        db.executemany(
            "INSERT INTO orders VALUES(?, ?, ?, ?)",
            [(x, dept, "O'Reilly 25%", "2026-01-02") for dept in (7, 8) for x in (10, 12, 20)],
        )

        async def execute(plan, context):
            nonlocal executions
            executions += 1
            rows = tuple(db.execute(plan.sql, dict(plan.parameters)))
            return ExecutionData(("amount",), rows)

        template = Template(
            "t",
            "synthetic",
            "SELECT amount FROM orders WHERE sale_date=:day AND label=:label",
            {asset.id: "1"},
            (Parameter("day", "str"), Parameter("label", "str")),
            verified=True,
        )
        engine = N2SQL(
            catalog, authorization=adapter.authorize, executor=execute, templates=(template,)
        )
        request = QueryRequest(
            "金额至少十二",
            ctx,
            structured=StructuredQuery(
                asset.id, fields=("amount",), filters=(Filter("amount", ">=", 12),)
            ),
        )

        async def run(req):
            if not external:
                result = await engine.query(req)
                return result.rows if result.status == "ok" else None
            plan = await engine.generate(req)
            approved = await adapter.authorize(plan, req.context)
            return (await execute(approved, req.context)).rows if approved is not None else None

        assert sorted(await run(request)) == [(12,), (20,)]
        no_filter = replace(request, structured=StructuredQuery(asset.id, fields=("amount",)))
        assert sorted(await run(no_filter)) == [(10,), (12,), (20,)]
        templated = QueryRequest(
            "带日期标签",
            ctx,
            parameters={"day": "2026-01-02", "label": "O'Reilly 25%"},
            template_id="t",
        )
        assert sorted(await run(templated)) == [(10,), (12,), (20,)]
        allowed["reader"] = (7, {"dept"})
        assert await run(request) is None
        allowed.clear()
        assert await run(request) is None
        assert executions == 3


@pytest.mark.parametrize("case", ["重复", "冲突", "少参", "多参", "策略缺参", "策略多参"])
async def test_parameter_contract(case):
    ctx = RequestContext("s", frozenset({"orders"}))
    calls = 0

    async def policy(tree, context, values):
        nonlocal calls
        calls += 1
        key = "p0" if case == "冲突" else "af0"
        clause = exp.EQ(this=exp.column("dept"), expression=exp.Placeholder(this=key))
        policy_params = {} if case == "策略缺参" else {key: 7}
        if case == "策略多参":
            policy_params["unused"] = 1
        return HostApproval(tree.where(clause), policy_params)

    params = {} if case == "少参" else {"p0": 12}
    if case == "多参":
        params["unused"] = 1
    plan = QueryPlan(
        "ok", "s", "SELECT amount FROM orders WHERE amount >= :p0 OR amount = :p0", params
    )
    approved = await HostAdapter("postgres", policy).authorize(plan, ctx)
    if case == "重复":
        assert approved is not None and approved.sql.count(":p0") == 2
        assert approved.parameters == {"p0": 12, "af0": 7}
    else:
        assert approved is None
    assert calls == (0 if case in {"少参", "多参"} else 1)
