import pytest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from ingestion.types import NewsItem
from engines.sentiment_engine import compute_sentiment_signal, _LLMScore


def _news(n: int) -> list[NewsItem]:
    return [
        NewsItem(id=str(i), title=f"News {i}", url="http://x.com",
                 published_at=datetime.now(timezone.utc))
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_empty_news_returns_neutral():
    sig = await compute_sentiment_signal([], "NORMAL")
    assert sig.score == 0.0 and sig.item_count == 0


@pytest.mark.asyncio
async def test_high_risk_flag_does_not_suppress_sentiment():
    # HIGH_RISK must NOT zero the score (regression guard for the old bug): a bearish
    # macro should still produce a bearish signal so SHORTs remain possible.
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.return_value = _LLMScore(score=-0.8, relevance=1.0)
        sig = await compute_sentiment_signal(_news(3), "HIGH_RISK")
    assert sig.score == pytest.approx(-0.8)
    assert sig.item_count == 3


@pytest.mark.asyncio
async def test_aggregates_weighted_by_relevance():
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.side_effect = [
            _LLMScore(score=1.0, relevance=1.0),
            _LLMScore(score=-1.0, relevance=0.0),
        ]
        sig = await compute_sentiment_signal(_news(2), "NORMAL")
    assert sig.score == pytest.approx(1.0)
