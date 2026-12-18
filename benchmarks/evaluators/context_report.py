"""用生产上下文构建器和发现器测量字符/字节体积及表召回。"""

import argparse
import asyncio
import json
from pathlib import Path
from statistics import mean

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.strategies import _catalog
from n2sql import N2SQL, QueryRequest, RequestContext

FORMATS = ("json", "ddl", "markdown", "semantic", "hybrid")


async def run(scale):
    db, data = fixture(scale)
    rows = []
    try:
        for case in cases(data):
            if case.split != "holdout":
                continue
            catalog = _catalog(db, case)
            request = QueryRequest(
                case.question, RequestContext("trade", frozenset(a.id for a in catalog.assets))
            )
            base = N2SQL(metadata=catalog)
            selected = await base.discover(request)
            selected_ids = {a.id for a in selected}
            record = {
                "id": case.id,
                "category": case.category,
                "expected": case.tables,
                "selected": sorted(selected_ids),
                "formats": {},
            }
            for fmt in FORMATS:
                engine = N2SQL(metadata=catalog, context_format=fmt, max_context_chars=200000)
                variants = {"selected": selected, "all_authorized": catalog.assets}
                record["formats"][fmt] = {
                    label: {"characters": len(s), "utf8_bytes": len(s.encode("utf-8"))}
                    for label, a in variants.items()
                    if (s := engine.build_context(request, a))
                }
            rows.append(record)
    finally:
        db.close()
    relevant = [r for r in rows if r["expected"]]
    cover = sum(set(r["expected"]) <= set(r["selected"]) for r in relevant)
    hits = sum(len(set(r["expected"]) & set(r["selected"])) for r in relevant)
    expected = sum(len(r["expected"]) for r in relevant)
    output = {}
    for fmt in FORMATS:
        output[fmt] = {
            label: {
                key: round(mean(r["formats"][fmt][label][key] for r in rows), 2)
                for key in ("characters", "utf8_bytes")
            }
            for label in ("selected", "all_authorized")
        }
    return {
        "scale": scale,
        "cases": len(rows),
        "complete_table_coverage": cover,
        "cases_with_reference_tables": len(relevant),
        "table_hits": hits,
        "expected_tables": expected,
        "means": output,
        "records": rows,
    }


async def all_scales():
    return [await run(scale) for scale in (10, 40, 150)]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="仅测构建体积和表召回，不调用模型")
    p.add_argument("--output", type=Path, required=True)
    opts = p.parse_args()
    report = {
        "kind": "deterministic_length_not_tokens_or_accuracy",
        "split": "holdout",
        "scales": asyncio.run(all_scales()),
    }
    opts.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            [{k: v for k, v in x.items() if k != "records"} for x in report["scales"]],
            ensure_ascii=False,
        )
    )
