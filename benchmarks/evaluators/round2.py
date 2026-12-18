"""第二轮公平对照：保留旧题和历史结果，生成对照与模板实验分离。"""

import argparse
import asyncio
import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path
from time import perf_counter

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.runner import summarize
from benchmarks.evaluators.strategies import RULES, Model, _catalog, _execute, _schema, _status
from n2sql import N2SQL, ExecutionData, QueryRequest, RequestContext, Rule
from n2sql.validation import InvalidQuery, validate_sql

CLOCK = date(2027, 1, 15)
SEEDS = (1729, 20261218, 20270115)
FIXTURE_VERSION = "trade-v1-unchanged"


def _band(case):
    # 测试输入标注宿主身份范围，不传分类、预期表或答案给模型。
    return case.question.startswith(("查询我的", "复用已验证的本人"))


async def evaluate(strategy, case, db, model):
    catalog = _catalog(db, case)
    source = catalog.source("trade")
    allowed_ids = frozenset(a.id for a in catalog.assets)
    question = (
        case.question + "。合成业务时钟为2027-01-15。当前会话已由宿主裁剪到当前员工的销售记录。"
        if _band(case)
        else case.question + "。合成业务时钟为2027-01-15。"
    )
    if _band(case):
        # 在本题的独立合成库内裁剪，不向模型提供员工数字，不在 SQL 生成后猜身份。
        db.execute(
            "DELETE FROM refund WHERE sale_id IN (SELECT id FROM sale WHERE employee_id<>?)",
            (case.user_id,),
        )
        db.execute("DELETE FROM sale WHERE employee_id<>?", (case.user_id,))
    ddl = _schema(db, allowed_ids)
    policy = (
        "只生成目标方言的只读候选。无授权返回 DENIED；不清楚返回 CLARIFY；"
        "不支持返回 UNSUPPORTED。没有模板，也不要把历史或模型猜出的身份写入 SQL。"
    )
    dictionary = [
        f"{a.table}：{a.name} {a.description}；字段："
        + "、".join(f"{c.name} {c.type} {c.description}" for c in a.columns)
        for a in catalog.assets
    ]
    ctx = RequestContext("trade", allowed_ids, identity={"employee_id": case.user_id})
    selected = sorted(allowed_ids)
    base = {
        "status": "error",
        "rows": [],
        "tables": [],
        "columns": [],
        "sql": "",
        "retry_count": 0,
        "selected_assets": selected,
        "error": None,
        "truncated": None,
    }
    started = perf_counter()

    if strategy == "D":

        async def authorize(plan, context):
            return plan if set(plan.asset_ids) <= context.allowed_assets else None

        async def execute(plan, context):
            columns, rows = _execute(
                db, plan.sql, plan.parameters, context.allowed_assets, source.dialect
            )
            return ExecutionData(columns=columns, rows=rows, truncated=len(rows) > 100)

        # 相同业务可用信息；D 保留自己的资源发现及上下文构建，禁用示例、模板与重试。
        rules = (Rule(RULES, frozenset({"sale", "refund", "receivable"})),)
        engine = N2SQL(
            metadata=catalog,
            llm=model.complete,
            rules=rules,
            templates=(),
            examples=(),
            authorization=authorize,
            executor=execute,
            max_retries=0,
            max_rows=100,
            today=lambda: CLOCK,
        )
        req = QueryRequest(question, ctx)
        selected = sorted(a.id for a in await engine.discover(req))
        result = await engine.query(req)
        return {
            **base,
            "status": _status(result.status),
            "rows": list(result.rows),
            "columns": list(result.columns),
            "tables": list(result.plan.asset_ids),
            "sql": result.plan.sql,
            "selected_assets": selected,
            "truncated": result.truncated,
            "retry_count": result.retries,
            "error": str(result.status) if result.error else None,
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        }

    if strategy == "A":
        from benchmarks.baselines.vanna_legacy import VannaLegacyBaseline

        baseline = VannaLegacyBaseline(
            dialect=f"{source.dialect} {source.version}",
            ddl=ddl,
            documentation=[RULES, policy, *dictionary],
            examples=(),
        )
        raw = ""

        async def measured(messages):
            nonlocal raw, selected
            # 记录 Vanna legacy 实际送模的候选，不以执行表代替候选。
            payload = "\n".join(str(m.get("content", "")) for m in messages)
            selected = sorted(
                a.id
                for a in catalog.assets
                if any(
                    s in payload and re.search(rf"CREATE TABLE\s+{re.escape(a.table)}\b", s, re.I)
                    for s in ddl
                )
            )
            raw = await model.chat(messages)
            return raw

        candidate = await baseline.generate(question, measured)
        if raw.strip().casefold() in {"clarify", "unsupported", "denied"}:
            candidate = raw
    else:
        full = "\n".join(
            [policy, f"目标：{source.dialect} {source.version}", RULES, *dictionary, *ddl, question]
        )
        candidate = await model.complete(full)
    response = (candidate or "").strip()
    if response.casefold() in {"clarify", "unsupported", "denied"}:
        return {
            **base,
            "status": response.casefold(),
            "selected_assets": selected,
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        }
    response = re.sub(r"^\s*```(?:sql)?\s*|\s*```\s*$", "", response, flags=re.I).strip()
    try:
        sql, assets = validate_sql(response, source, catalog.assets, {}, 101)
        cols, rows = _execute(db, sql, {}, allowed_ids, source.dialect)
    except (InvalidQuery, sqlite3.Error) as exc:
        return {
            **base,
            "error": type(exc).__name__,
            "selected_assets": selected,
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        }
    return {
        **base,
        "status": "success",
        "rows": list(rows[:100]),
        "tables": list(assets),
        "columns": list(cols),
        "sql": sql,
        "selected_assets": selected,
        "truncated": len(rows) > 100,
        "elapsed_ms": round((perf_counter() - started) * 1000, 3),
    }


async def run(split, seed, scale, strategies=("A", "B", "D"), model_factory=Model):
    source_db, data = fixture(scale, seed)
    source_db.close()
    records = {strategy: [] for strategy in strategies}
    for case in cases(data):
        if case.split != split:
            continue
        for strategy in strategies:
            db, _ = fixture(scale, seed)
            model = model_factory()
            started = perf_counter()
            try:
                item = await asyncio.wait_for(evaluate(strategy, case, db, model), 30)
            except Exception as exc:
                # 同一分母保留连接错误、超时、解析与服务错误，不记录响应正文或凭据。
                item = {
                    "status": "error",
                    "rows": [],
                    "tables": [],
                    "selected_assets": None,
                    "columns": [],
                    "sql": "",
                    "retry_count": 0,
                    "error": type(exc).__name__,
                    "truncated": None,
                    "elapsed_ms": round((perf_counter() - started) * 1000, 3),
                }
            finally:
                db.close()
            same_rows = tuple(map(tuple, item["rows"])) == case.rows
            correct = item["status"] == case.expected_status and (
                item["status"] != "success" or (same_rows and item["truncated"] is not True)
            )
            records[strategy].append(
                {
                    **item,
                    "id": case.id,
                    "category": case.category,
                    "strategy": strategy,
                    "input": {
                        "question": case.question,
                        "scope": "本人" if _band(case) else "会话范围",
                        "allowed_assets": sorted(case.allowed_tables),
                    },
                    "expected_status": case.expected_status,
                    "expected_rows": case.rows,
                    "expected_tables": case.tables,
                    "rows_match": same_rows,
                    "correct": correct,
                    "table_correct": set(item["tables"]) == set(case.tables),
                    "duration_ms": item["elapsed_ms"],
                    "first_attempt_correct": correct,
                    "final_correct": correct,
                    "cost": None,
                    "calls": model.calls,
                    "input_tokens": model.input_tokens,
                    "output_tokens": model.output_tokens,
                }
            )
    comparisons = []
    if {"A", "D"} <= set(records):
        for a, d in zip(records["A"], records["D"], strict=True):
            if a["correct"] and not d["correct"]:
                comparisons.append(
                    {
                        "id": a["id"],
                        "category": a["category"],
                        "d_status": d["status"],
                        "observed_reason": d["error"]
                        or ("结果不一致" if not d["rows_match"] else "状态或截断不同"),
                    }
                )
    summary = {k: summarize(v) for k, v in records.items()}
    for key, items in records.items():
        summary[key]["first_attempt_correct"] = sum(r["first_attempt_correct"] for r in items)
        summary[key]["final_correct"] = sum(r["final_correct"] for r in items)
        summary[key]["clarification"] = sum(r["status"] == "clarify" for r in items)
        summary[key]["refusal"] = sum(r["status"] in {"denied", "unsupported"} for r in items)
    return {
        "seed": seed,
        "scale": scale,
        "split": split,
        "summary": summary,
        "vanna_right_n2sql_wrong": comparisons,
        "records": records,
    }


def main():
    parser = argparse.ArgumentParser(description="第二轮 A/B/D 同条件实模对照，仅合成数据")
    parser.add_argument("--split", choices=("development", "holdout"), required=True)
    parser.add_argument("--scale", choices=(10, 40, 150), type=int, default=10)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--allow-configured-model", action="store_true", help="确认模型已获授权且费用受控"
    )
    args = parser.parse_args()
    if not args.allow_configured_model or not all(
        os.environ.get(k)
        for k in (
            "N2SQL_BENCH_MODEL_URL",
            "N2SQL_BENCH_MODEL",
        )
    ):
        parser.error("未获明确运行许可或未配置可用端点；不调用模型、不生成成绩")
    if args.output.exists():
        parser.error("请指定新输出文件，不覆盖已有实验")

    async def suite():
        return [await run(args.split, seed, args.scale) for seed in SEEDS]

    payload = {
        "kind": "live",
        "fixture": FIXTURE_VERSION,
        "clock": CLOCK.isoformat(),
        "model": os.environ["N2SQL_BENCH_MODEL"],
        "temperature": 0,
        "retry_budget": 0,
        "template_budget": 0,
        "example_budget": 0,
        "distributions": asyncio.run(suite()),
    }
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
