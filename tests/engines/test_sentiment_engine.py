import pytest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from ingestion.types import NewsItem
from engines.sentiment_engine import (
    compute_sentiment_signal,
    _LLMScore,
    macro_flag_from_fear_greed,
    update_macro_flag,
)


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


# ── GATE 3: deterministic Fear & Greed → macro_flag (OPP-2) ──────────────────


@pytest.mark.parametrize("value,expected", [
    (0, "HIGH_RISK"),
    (10, "HIGH_RISK"),
    (19, "HIGH_RISK"),
    (20, "NORMAL"),     # boundary: < 20 only
    (50, "NORMAL"),
    (80, "NORMAL"),     # boundary: > 80 only
    (81, "CAUTION_GREED"),
    (90, "CAUTION_GREED"),
    (100, "CAUTION_GREED"),
])
def test_macro_flag_from_fear_greed_bands(value, expected):
    assert macro_flag_from_fear_greed(value) == expected


def test_fear_greed_extreme_fear_drives_high_risk_even_with_neutral_sentiment():
    # Extreme fear must escalate macro_flag deterministically, not just appear as prompt text.
    assert update_macro_flag("NORMAL", 0.0, fear_greed_value=10) == "HIGH_RISK"


def test_fear_greed_extreme_greed_sets_caution_greed():
    assert update_macro_flag("NORMAL", 0.0, fear_greed_value=92) == "CAUTION_GREED"


def test_extreme_bearish_sentiment_wins_over_extreme_greed():
    # A capitulation headline during a greedy tape is still HIGH_RISK (bearish wins).
    assert update_macro_flag("NORMAL", -0.9, fear_greed_value=92) == "HIGH_RISK"


def test_update_macro_flag_backward_compatible_without_fear_greed():
    # No fear_greed arg → identical to the original sentiment-only behaviour.
    assert update_macro_flag("NORMAL", 0.5) == "NORMAL"
    assert update_macro_flag("HIGH_RISK", -0.5) == "HIGH_RISK"   # mid-band holds current
    assert update_macro_flag("NORMAL", -0.9) == "HIGH_RISK"
