from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import ModelProviderSettings
from llm.openai_compatible import OpenAICompatibleClient


@dataclass
class OpenAICompatibleEmbeddingClient:
    provider: ModelProviderSettings
    model_name: str = ""
    timeout: float = 30.0
    extra_headers: dict[str, str] = field(default_factory=dict)

    @property
    def model(self) -> str:
        return self.model_name.strip() or self.provider.embedding_model

    @property
    def model_key(self) -> str:
        return f"{self.provider.base_url.rstrip('/')}|{self.model}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self.model
        if not model:
            raise RuntimeError("Embedding model is not configured.")
        payload = {"model": model, "input": list(texts)}
        headers = OpenAICompatibleClient(
            self.provider,
            timeout=self.timeout,
            extra_headers=self.extra_headers,
        )._headers()
        request = Request(
            f"{self.provider.base_url.rstrip('/')}/embeddings",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
            data: Any = json.loads(body)
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(str(exc)) from exc
        return _extract_vectors(data, len(texts))


def _extract_vectors(payload: Any, expected: int) -> list[list[float]]:
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise RuntimeError("Embedding response missing data.")
    indexed: list[tuple[int, Any]] = []
    for position, item in enumerate(items):
        raw_index = item.get("index", position) if isinstance(item, dict) else position
        index = raw_index if isinstance(raw_index, int) and not isinstance(raw_index, bool) else position
        indexed.append((index, item))
    indexed.sort(key=lambda pair: pair[0])
    if len(indexed) != expected:
        raise RuntimeError("Embedding response count mismatch.")
    vectors: list[list[float]] = []
    for _, item in indexed:
        raw = item.get("embedding") if isinstance(item, dict) else None
        if not isinstance(raw, list) or not raw:
            raise RuntimeError("Embedding response item missing embedding.")
        vector: list[float] = []
        for value in raw:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RuntimeError("Embedding response contains a non-numeric value.")
            numeric = float(value)
            if not math.isfinite(numeric):
                raise RuntimeError("Embedding response contains a non-finite value.")
            vector.append(numeric)
        vectors.append(vector)
    return vectors


__all__ = ["OpenAICompatibleEmbeddingClient"]
