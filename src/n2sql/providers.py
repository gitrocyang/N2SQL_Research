"""OpenAI 兼容接口，仅使用调用方显式提供的连接配置。"""

from dataclasses import dataclass, field
from typing import Sequence

import httpx

from .models import ModelResponse


@dataclass(frozen=True)
class OpenAICompatible:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 30
    max_output_tokens: int = 1024

    async def _post(self, route: str, data: dict) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self.base_url.rstrip("/") + route, json=data, headers=headers
            )
            response.raise_for_status()
            return response.json()

    async def complete(self, prompt: str) -> ModelResponse:
        payload = await self._post(
            "/chat/completions",
            {
                "model": self.model,
                "temperature": 0,
                "max_tokens": self.max_output_tokens,
                "messages": [
                    {"role": "system", "content": "只按用户提供的查询契约返回 JSON。"},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        return ModelResponse(
            payload["choices"][0]["message"]["content"],
            payload.get("usage", {}).get("total_tokens"),
        )

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        payload = await self._post("/embeddings", {"model": self.model, "input": list(texts)})
        return [
            entry["embedding"] for entry in sorted(payload["data"], key=lambda row: row["index"])
        ]
