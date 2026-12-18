"""同条件评测、固定业务时钟及独立合成回归。"""

import asyncio
import importlib.util
import json
import sqlite3
import unittest

from benchmarks.datasets.trade import cases, fixture
from benchmarks.evaluators.round2 import CLOCK, SEEDS, evaluate, run


class Reply:
    def __init__(self, strategy):
        self.strategy = strategy
        self.calls = self.input_tokens = self.output_tokens = 0

    async def chat(self, messages):
        self.calls += 1
        assert "2027-01-15" in str(messages)
        candidate = "SELECT quantity FROM stock WHERE product_id=4"
        return json.dumps({"status": "ok", "sql": candidate}) if self.strategy == "D" else candidate

    async def complete(self, prompt):
        return await self.chat([{"content": prompt, "role": "user"}])


class Round2Protocol(unittest.TestCase):
    def test_same_case_and_sources_match(self):
        for seed in SEEDS:
            db, data = fixture(seed=seed)
            item = next(c for c in cases(data) if c.user_id == 4 and c.category == "单表")
            families = ("A", "B", "D") if importlib.util.find_spec("vanna") else ("B", "D")
            try:
                for strategy in families:
                    with self.subTest(seed=seed, strategy=strategy):
                        model = Reply(strategy)
                        output = asyncio.run(evaluate(strategy, item, db, model))
                        self.assertEqual(tuple(output["rows"]), item.rows)
                        self.assertEqual(output["tables"], ["stock"])
                        self.assertEqual(model.calls, 1)
                        self.assertEqual(output["retry_count"], 0)
            finally:
                db.close()

    def test_failures_remain_in_denominator(self):
        class FailedModel(Reply):
            async def complete(self, prompt):
                self.calls += 1
                raise RuntimeError("独立测试模拟模型服务失败")

        result = asyncio.run(run("holdout", SEEDS[0], 10, ("B",), lambda: FailedModel("B")))
        self.assertEqual(result["summary"]["B"]["total"], 60)
        self.assertEqual(result["summary"]["B"]["correct"], 0)
        self.assertEqual(result["summary"]["B"]["calls"], 60)
        self.assertEqual(result["records"]["B"][0]["error"], "RuntimeError")
        self.assertIsNone(result["records"]["B"][0]["cost"])

    def test_independent_grain_and_year_boundary(self):
        sql = """WITH sale AS (
          SELECT order_id,SUM(cents) sold FROM sale_line GROUP BY order_id
        ), paid AS (
          SELECT order_id,SUM(cents) paid FROM repayment
          WHERE day >= ? AND day < ? GROUP BY order_id
        ), refunded AS (
          SELECT order_id,SUM(cents) returned FROM refund_line GROUP BY order_id
        )
        SELECT o.id,sale.sold-COALESCE(refunded.returned,0),paid.paid
        FROM sales_order o JOIN sale ON sale.order_id=o.id
        LEFT JOIN paid ON paid.order_id=o.id
        LEFT JOIN refunded ON refunded.order_id=o.id ORDER BY o.id"""
        self.assertEqual(CLOCK.isoformat(), "2027-01-15")
        for i, seed in enumerate(SEEDS):
            db = sqlite3.connect(":memory:")
            try:
                db.executescript("""CREATE TABLE sales_order(id INT);
                CREATE TABLE sale_line(order_id INT,cents INT);
                CREATE TABLE repayment(order_id INT,cents INT,day TEXT);
                CREATE TABLE refund_line(order_id INT,cents INT);
                INSERT INTO sales_order VALUES(101),(102);""")
                # 两笔明细金额刻意相同；用 DISTINCT 金额会得到错误结果。
                amount = 700 + seed % 23
                db.executemany(
                    "INSERT INTO sale_line VALUES (?,?)", [(101, amount), (101, amount), (102, 200)]
                )
                db.executemany(
                    "INSERT INTO repayment VALUES (?,?,?)",
                    [
                        (101, 40, "2026-12-01"),
                        (101, 30, "2026-12-31"),
                        (101, 20, "2026-12-31"),
                        (101, 50, "2027-01-01"),
                    ],
                )
                db.execute("INSERT INTO refund_line VALUES (?,?)", (101, 40 + i))
                self.assertEqual(
                    db.execute(sql, ("2026-12-01", "2027-01-01")).fetchall(),
                    [(101, 2 * amount - 40 - i, 90), (102, 200, None)],
                )
            finally:
                db.close()
