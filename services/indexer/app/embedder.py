"""Deterministic local 384-dim embedder with optional OpenAI-compatible HTTP backend."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

import httpx

TOKEN_RE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    """Embedding provider protocol."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return normalized dense embedding vectors for input texts."""


class LocalHashEmbedder:
    """Deterministic 384-dim feature-hashed word + char-trigram embedder."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed_one(self, text: str) -> list[float]:
        """Compute L2-normalized embedding vector for a single text string."""
        vec = [0.0] * self.dim
        lowered = text.lower()
        words = TOKEN_RE.findall(lowered)

        features: list[tuple[str, float]] = []
        for w in words:
            features.append((f"w:{w}", 2.0))
            if len(w) >= 3:
                for i in range(len(w) - 2):
                    features.append((f"c3:{w[i:i+3]}", 0.6))
        for i in range(len(words) - 1):
            features.append((f"bg:{words[i]}_{words[i+1]}", 1.5))

        if not features:
            features.append(("empty", 1.0))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            vec = [v / norm for v in vec]
        return vec

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return embeddings for a batch of texts."""
        return [self.embed_one(t) for t in texts]


class HttpEmbedder:
    """OpenAI-compatible `/embeddings` client."""

    def __init__(self, api_base: str, api_key: str, model: str, dim: int = 384) -> None:
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Call external embedding API."""
        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.post(
                f"{self.api_base}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"input": texts, "model": self.model, "dimensions": self.dim},
            )
            res.raise_for_status()
            data = res.json()["data"]
            return [item["embedding"] for item in sorted(data, key=lambda d: d["index"])]


def create_embedder(
    *,
    provider: str,
    model: str,
    dim: int,
    api_base: str,
    api_key: str | None,
) -> Embedder:
    """Factory returning configured embedder (defaults to deterministic local)."""
    if provider == "openai" and api_key:
        return HttpEmbedder(api_base=api_base, api_key=api_key, model=model, dim=dim)
    return LocalHashEmbedder(dim=dim)
