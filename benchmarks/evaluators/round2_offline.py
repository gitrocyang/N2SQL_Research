"""三分布离线验证：参考、编译与模板三条分开，不产出生成准确率。"""

import argparse
import asyncio
import json
from pathlib import Path

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.reference import evaluate
from benchmarks.evaluators.round2 import CLOCK, FIXTURE_VERSION, SEEDS, _band
from benchmarks.evaluators.strategies import _catalog, _execute, c
from n2sql import N2SQL, ExecutionData, Parameter, QueryRequest, RequestContext, Template

TEMPLATES = (
    Template(
        "self_count",
        "trade",
        "SELECT COUNT(*) FROM sale WHERE active=1 AND employee_id=:employee_id",
        {"sale": "1"},
        (Parameter("employee_id", "int", "identity"),),
        ("查询我的有效订单数，身份以宿主当前员工为准",),
        verified=True,
    ),
    Template(
        "self_sales",
        "trade",
        "SELECT SUM(amount) FROM sale WHERE active=1 AND month=13 AND employee_id=:employee_id",
        {"sale": "1"},
        (Parameter("employee_id", "int", "identity"),),
        ("复用已验证的本人销售模板：第13月有效订单金额合计",),
        verified=True,
    ),
)


async def template_lane(case, db):
    """使用未裁剪的合成库，结果必须真实依赖可信身份绑定。"""
    cat = _catalog(db, case)
    ctx = RequestContext(
        "trade",
        frozenset(a.id for a in cat.assets),
        {"employee_id": case.user_id},
        employee_columns={"sale": "employee_id"},
    )
    calls = 0

    async def no_model(_):
        nonlocal calls
        calls += 1
        raise AssertionError("模板链路不允许调用模型")

    async def authorize(plan, context):
        return plan if set(plan.asset_ids) <= context.allowed_assets else None

    async def execute(plan, context):
        cols, rows = _execute(
            db,
            plan.sql,
            plan.parameters,
            context.allowed_assets,
            cat.source(plan.source_id).dialect,
        )
        return ExecutionData(cols, rows)

    engine = N2SQL(
        cat,
        today=lambda: CLOCK,
        llm=no_model,
        templates=TEMPLATES,
        authorization=authorize,
        executor=execute,
    )
    req = QueryRequest(case.question, ctx)
    result = await engine.query(req)
    variant = await engine.query(QueryRequest("  " + case.question + " ？ ", ctx))
    missing = await engine.query(
        QueryRequest(case.question, RequestContext("trade", ctx.allowed_assets))
    )
    return {
        "status": result.status,
        "rows": result.rows,
        "expected_rows": case.rows,
        "strategy": result.plan.strategy,
        "variant_matches": variant.rows == case.rows,
        "missing_identity_clarifies": missing.status == "clarify" and not missing.rows,
        "calls": calls,
        "correct": result.rows == case.rows
        and result.status == "ok"
        and result.plan.strategy == "template"
        and variant.rows == case.rows
        and missing.status == "clarify"
        and not missing.rows
        and calls == 0,
    }


async def report():
    results = []
    for seed in SEEDS:
        for scale in (10, 40, 150):
            db, data = fixture(scale, seed)
            records = []
            try:
                for case in cases(data):
                    reference = await evaluate(case, db)
                    assert reference.status == case.expected_status and reference.rows == case.rows
                    if case.split != "holdout":
                        continue
                    pred = await c(case, db)
                    compiled = pred.status == case.expected_status and pred.rows == case.rows
                    row = {
                        "id": case.id,
                        "question": case.question,
                        "category": case.category,
                        "reference_correct": True,
                        "compiler_correct": compiled,
                        "expected_status": case.expected_status,
                        "expected_rows": case.rows,
                        "compiler_status": pred.status,
                        "compiler_rows": pred.rows,
                    }
                    if _band(case):
                        row["template"] = await template_lane(case, db)
                    records.append(row)
            finally:
                db.close()
            templates = [x["template"] for x in records if "template" in x]
            results.append(
                {
                    "seed": seed,
                    "scale": scale,
                    "reference_checked_all_splits": 120,
                    "compiler_executed": sum(x["compiler_status"] == "success" for x in records),
                    "compiler_correct": sum(x["compiler_correct"] for x in records),
                    "holdout_total": len(records),
                    "template_total": len(templates),
                    "template_correct": sum(x["correct"] for x in templates),
                    "records": records,
                }
            )
    return {
        "kind": "offline_reference_compiler_template_not_model_accuracy",
        "fixture": FIXTURE_VERSION,
        "clock": CLOCK.isoformat(),
        "distributions": results,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="按三种子和三规模复跑离线基线")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        p.error("旧报告不可覆盖")
    output = asyncio.run(report())
    args.output.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            [{k: v for k, v in x.items() if k != "records"} for x in output["distributions"]],
            ensure_ascii=False,
        )
    )
