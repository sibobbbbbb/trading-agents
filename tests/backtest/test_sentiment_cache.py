import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from ingestion.types import NewsItem
from engines.sentiment_engine import compute_sentiment_signal, _LLMScore
from backtest.sentiment_cache import InMemorySentimentCache


def _news(n: int) -> list[NewsItem]:
    return [
        NewsItem(id=str(i), title=f"Headline number {i}", url="http://x",
                 published_at=datetime.now(timezone.utc))
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_cache_miss_then_hit_avoids_second_llm_call():
    cache = InMemorySentimentCache()
    news = _news(2)
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.return_value = _LLMScore(score=0.5, relevance=1.0)

        await compute_sentiment_signal(news, "NORMAL", cache=cache)
        assert mock.await_count == 2  # both headlines were cache misses

        mock.reset_mock()
        sig = await compute_sentiment_signal(news, "NORMAL", cache=cache)
        assert mock.await_count == 0  # second run is fully served from cache

    assert sig.score == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_cache_returns_stored_score_and_relevance():
    cache = InMemorySentimentCache()
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.return_value = _LLMScore(score=-0.8, relevance=0.9)
        await compute_sentiment_signal(_news(1), "NORMAL", cache=cache)
        mock.reset_mock()
        sig = await compute_sentiment_signal(_news(1), "NORMAL", cache=cache)
    assert mock.await_count == 0
    assert sig.score == pytest.approx(-0.8)
