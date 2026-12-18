"""独立基线功能测试；模型响应为固定替身，不衡量准确率。"""

from asyncio import run
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from benchmarks.baselines.vanna_legacy import VannaLegacyBaseline


@skipUnless(find_spec("vanna") is not None, "需安装独立 Vanna 评测依赖")
class TestVannaBaseline(TestCase):
    def test_actual_upstream_prompt_and_extraction(self) -> None:
        baseline = VannaLegacyBaseline(
            dialect="PostgreSQL",
            ddl=["CREATE TABLE inventory(id int)", "CREATE TABLE sales(id int)"],
            documentation=["销售订单使用有效单据"],
            examples=[{"question": "查销售订单", "sql": "SELECT id FROM sales"}],
            top_k=1,
        )

        async def chat(messages: list[dict[str, str]]) -> str:
            self.assertIn("CREATE TABLE sales", messages[0]["content"])
            self.assertNotIn("CREATE TABLE inventory", messages[0]["content"])
            self.assertIn("有效单据", messages[0]["content"])
            self.assertEqual(messages[-1]["role"], "user")
            return "SELECT id FROM sales;"

        self.assertEqual(
            run(baseline.generate("查销售订单 sales", chat)),
            "SELECT id FROM sales;",
        )

    def test_no_intermediate_queries(self) -> None:
        baseline = VannaLegacyBaseline(dialect="MySQL 8", ddl=["CREATE TABLE t(id int)"])

        async def chat(messages: list[dict[str, str]]) -> str:
            self.assertTrue(messages)
            return "-- intermediate_sql\nSELECT id FROM t;"

        self.assertIsNone(run(baseline.generate("未知值", chat)))
