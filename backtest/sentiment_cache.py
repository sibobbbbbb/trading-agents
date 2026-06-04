"""Sentiment score cache (T1) so backtests are reproducible and don't re-bill the LLM.

Keyed by SHA-256 of the news text + model id. A cache hit returns the stored
(score, relevance) and skips the LLM call entirely.
"""
from __future__ import annotations

import hashlib

from store.postgres import get_pool


def content_hash(text: str, model: str) -> str:
    return hashlib.sha256(f"{text}\n{model}".encode()).hexdigest()


class InMemorySentimentCache:
    """Process-local cache (used in tests and short backtests)."""

    def __init__(self) -> None:
        self._d: dict[str, tuple[float, float]] = {}

    async def get(self, h: str) -> tuple[float, float] | None:
        return self._d.get(h)

    async def set(self, h: str, score: float, relevance: float, model: str) -> None:
        self._d[h] = (score, relevance)


class PostgresSentimentCache:
    """Durable cache backed by the sentiment_cache table."""

    async def get(self, h: str) -> tuple[float, float] | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT score, relevance FROM sentiment_cache WHERE content_hash=$1", h
            )
        return (float(row["score"]), float(row["relevance"])) if row else None

    async def set(self, h: str, score: float, relevance: float, model: str) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO sentiment_cache (content_hash, score, relevance, model)
                   VALUES ($1,$2,$3,$4)
                   ON CONFLICT (content_hash) DO NOTHING""",
                h, score, relevance, model,
            )
