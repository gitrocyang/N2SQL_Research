"""核对合成题库规模、分割与两份独立答案。"""

import asyncio
import unittest

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.reference import evaluate
from benchmarks.evaluators.runner import run, summarize


class ReferenceTest(unittest.TestCase):
    def test_reference_all_scales_and_splits(self):
        for scale in (10, 40, 150):
            for split, count in (("examples", 20), ("development", 40), ("holdout", 60)):
                row = summarize(asyncio.run(run(evaluate, scale=scale, split=split)))
                self.assertEqual((row["total"], row["correct"]), (count, count))

    def test_case_ids_unique_and_fixture_scaled(self):
        for scale in (10, 40, 150):
            db, data = fixture(scale)
            try:
                names = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                self.assertEqual(len(names), scale)
                question_set = cases(data)
                self.assertEqual(len({q.id for q in question_set}), 120)
                self.assertEqual(len({q.category for q in question_set}), 20)
            finally:
                db.close()

    def test_structured_subset_and_dynamic_pipeline(self):
        import importlib.util
        from unittest.mock import patch

        from benchmarks.evaluators.strategies import Model, c, d

        if importlib.util.find_spec("n2sql") is None or importlib.util.find_spec("sqlglot") is None:
            self.skipTest("独立核心依赖未安装")
        result = summarize(asyncio.run(run(c)))
        self.assertEqual(result["correct"], 33)
        self.assertEqual(result["calls"], 0)
        db, data = fixture()
        calls = []

        async def model(self, prompt):
            calls.append(prompt)
            self.calls += 1
            return '{"status":"ok","sql":"SELECT quantity FROM stock WHERE product_id=4"}'

        try:
            selected = [
                case
                for case in cases(data)
                if case.user_id == 4 and case.category in {"单表", "身份绑定", "模板复用"}
            ]
            with patch.object(Model, "complete", model):
                for case in selected:
                    actual = asyncio.run(d(case, db))
                    self.assertEqual(
                        (actual.status, actual.rows), (case.expected_status, case.rows)
                    )
            self.assertEqual(len(calls), 1)
        finally:
            db.close()

    def test_direct_and_vanna_pipeline_with_model_double(self):
        import importlib.util
        from unittest.mock import patch

        from benchmarks.evaluators.strategies import Model, a, b

        if importlib.util.find_spec("n2sql") is None or importlib.util.find_spec("sqlglot") is None:
            self.skipTest("独立核心依赖未安装")
        db, data = fixture()
        item = next(x for x in cases(data) if x.user_id == 4 and x.category == "单表")

        async def model(self, messages):
            self.calls += 1
            assert messages
            return "SELECT quantity FROM stock WHERE product_id=4"

        try:
            with patch.object(Model, "chat", model):
                adapters = (a, b) if importlib.util.find_spec("vanna") else (b,)
                for adapter in adapters:
                    result = asyncio.run(adapter(item, db))
                    self.assertEqual(
                        (result.status, result.rows, result.calls), ("success", item.rows, 1)
                    )
        finally:
            db.close()
