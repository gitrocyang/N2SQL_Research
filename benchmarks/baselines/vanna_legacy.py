"""Vanna 2.0.2 独立对照；只生成候选，不运行 SQL。"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from importlib.metadata import version

Embedding = Callable[[str], Sequence[float]]
Chat = Callable[[list[dict[str, str]]], Awaitable[str]]


def _terms(text: str) -> Counter[str]:
    tokens = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]", text.casefold())
    return Counter(tokens + [a + b for a, b in zip(tokens, tokens[1:])])


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError("向量维度不一致或为空")
    if not all(math.isfinite(x) for vector in (a, b) for x in vector):
        raise ValueError("向量元素不为有限值")
    norm = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


class VannaLegacyBaseline:
    """只接受宿主已授权的 DDL、规则和合成训练示例。

    使用官方提示编排及 SQL 提取；存储和模型 transport 可替换。
    不将中间探查 SQL 发送给数据库。
    """

    def __init__(
        self,
        *,
        dialect: str,
        ddl: Sequence[str],
        documentation: Sequence[str] = (),
        examples: Sequence[Mapping[str, str]] = (),
        embedding: Embedding | None = None,
        top_k: int = 10,
        max_tokens: int = 14000,
    ) -> None:
        if not dialect.strip() or top_k < 1 or max_tokens < 1:
            raise ValueError("方言、召回数与提示预算必须有效")
        try:
            from vanna.legacy.base import VannaBase
            from vanna.legacy.mock.llm import MockLLM
            from vanna.legacy.mock.vectordb import MockVectorDB
        except ImportError as exc:
            raise RuntimeError("请在隔离评测环境安装 vanna==2.0.2") from exc
        if version("vanna") != "2.0.2":
            raise RuntimeError("对照环境必须锁定 Vanna 2.0.2")

        class PromptBuilder(MockLLM, MockVectorDB):
            """仅复用上游消息格式；模型响应由外部适配器提供。"""

            def __init__(self) -> None:
                VannaBase.__init__(self, {"dialect": dialect, "max_tokens": max_tokens})

            def log(self, message: object, title: str = "Info") -> None:
                # 不把生成的候选、问题或提示写入日志。
                return None

            def generate_embedding(self, data: str, **kwargs: object) -> list[float]:
                if embedding is None:
                    raise RuntimeError("未配置向量模型")
                return list(embedding(data))

        self._vanna = PromptBuilder()
        self._ddl = tuple(ddl)
        self._documentation = tuple(documentation)
        self._examples = tuple({"question": x["question"], "sql": x["sql"]} for x in examples)
        self._embedding = embedding
        self._top_k = top_k
        texts = dict.fromkeys((*ddl, *documentation, *(x["question"] for x in self._examples)))
        self._vectors = {item: tuple(embedding(item)) for item in texts} if embedding else {}

    def prompt(self, question: str) -> list[dict[str, str]]:
        """从训练材料分别召回 DDL、规则和例题，再交给上游编排。"""
        vector = tuple(self._embedding(question)) if self._embedding else ()
        terms = _terms(question)

        def score(item: str) -> float:
            if self._embedding is not None:
                return _cosine(vector, self._vectors[item])
            index = _terms(item)
            norm = math.hypot(*terms.values()) * math.hypot(*index.values())
            return sum(v * index[k] for k, v in terms.items()) / norm if norm else 0.0

        return self._vanna.get_sql_prompt(
            initial_prompt=None,
            question=question,
            ddl_list=sorted(self._ddl, key=score, reverse=True)[: self._top_k],
            doc_list=sorted(self._documentation, key=score, reverse=True)[: self._top_k],
            question_sql_list=sorted(
                self._examples, key=lambda x: score(x["question"]), reverse=True
            )[: self._top_k],
        )

    async def generate(self, question: str, chat: Chat) -> str | None:
        """返回待宿主校验的候选；无法生成时返回空值。"""
        response = await chat(self.prompt(question))
        if "intermediate_sql" in response.casefold():
            return None
        candidate = self._vanna.extract_sql(response).strip()
        if not re.match(r"(?is)^(?:select|with)\b", candidate):
            return None
        return candidate
