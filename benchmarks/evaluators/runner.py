"""独立评测入口；合成结果与实际模型结果分开记录。"""

import argparse
import asyncio
import importlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from time import perf_counter

from benchmarks.datasets.trade import cases, fixture


@dataclass
class Prediction:
    status: str
    rows: tuple = ()
    tables: tuple = ()
    sql: str = ""
    columns: tuple = ()
    calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: float | None = None
    retries: int = 0


async def run(adapter, *, scale=10, split="holdout", timeout=30.0):
    db, data = fixture(scale)
    records = []
    try:
        for case in cases(data):
            if case.split != split:
                continue
            start = perf_counter()
            error = None
            try:
                pred = await asyncio.wait_for(adapter(case, db), timeout)
            except (TimeoutError, ValueError, RuntimeError) as exc:
                pred = Prediction("error")
                error = type(exc).__name__
            rows_equal = tuple(map(tuple, pred.rows)) == case.rows
            ok = pred.status == case.expected_status and (pred.status != "success" or rows_equal)
            records.append(
                {
                    "id": case.id,
                    "category": case.category,
                    "expected_status": case.expected_status,
                    "expected_rows": case.rows,
                    "expected_tables": case.tables,
                    **asdict(pred),
                    "correct": ok,
                    "table_correct": set(pred.tables) == set(case.tables),
                    "duration_ms": round((perf_counter() - start) * 1000, 3),
                    "error": error,
                }
            )
    finally:
        db.close()
    return records


def summarize(records):
    if not records:
        raise ValueError("评测集为空")
    total = len(records)
    timings = sorted(x["duration_ms"] for x in records)
    groups = Counter(r["category"] for r in records)
    successes = [r for r in records if r["status"] == "success"]
    metrics = {
        "total": total,
        "correct": sum(r["correct"] for r in records),
        "accuracy": sum(r["correct"] for r in records) / total,
        "execution_success_rate": len(successes) / total,
        "result_accuracy_on_execution": (
            sum(r["correct"] for r in successes) / len(successes) if successes else None
        ),
        "table_accuracy": sum(r["table_correct"] for r in records) / total,
        "latency_mean_ms": mean(timings),
        "latency_p95_ms": timings[((95 * total + 99) // 100) - 1],
        "by_category": {
            k: {
                "total": groups[k],
                "correct": sum(r["correct"] for r in records if r["category"] == k),
            }
            for k in groups
        },
    }
    for name in ("calls", "input_tokens", "output_tokens", "cost"):
        values = [r[name] for r in records]
        metrics[name] = sum(values) if all(v is not None for v in values) else None
    return metrics


def main():
    p = argparse.ArgumentParser(description="运行 N2SQL 合成业务评测，不自动访问任何模型")
    p.add_argument("--adapter", required=True, help="显式选择可信本地异步适配器，格式 模块:函数")
    p.add_argument("--kind", choices=("reference", "mock", "live"), required=True)
    p.add_argument("--label", required=True, help="方案标签，例如 A/B/C/D")
    p.add_argument("--scale", choices=(10, 40, 150), type=int, default=10)
    p.add_argument("--split", choices=("examples", "development", "holdout"), default="holdout")
    p.add_argument("--output", type=Path, required=True)
    opts = p.parse_args()
    module, name = opts.adapter.split(":", 1)
    if module == "benchmarks.evaluators.reference" and opts.kind != "reference":
        p.error("参考答案校验不得标为模型结果")
    rows = asyncio.run(
        run(getattr(importlib.import_module(module), name), scale=opts.scale, split=opts.split)
    )
    result = {
        "kind": opts.kind,
        "label": opts.label,
        "scale": opts.scale,
        "split": opts.split,
        "summary": summarize(rows),
        "records": rows,
    }
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    opts.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
