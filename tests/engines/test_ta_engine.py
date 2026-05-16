import pytest
from datetime import datetime, timezone
from ingestion.types import OHLCV
from engines.types import Bias
from engines.ta_engine import compute_ta_signal


def _candles(prices: list[float]) -> list[OHLCV]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24), p - 10, p + 10, p - 20, p, 1.0)
        for i, p in enumerate(prices)
    ]


def _bullish_pullback_prices() -> list[float]:
    """Uptrend → sharp pullback to support → tiny bounce. Final price is near support, above EMAs."""
    prices: list[float] = []
    # Phase 1: 200 candles slow uptrend 40000 -> 50000 (establishes EMAs below current)
    for i in range(200):
        prices.append(40000 + i * 50.0)
    # Phase 2: 30 candles drop 50000 -> 47000 (creates new local low)
    high = prices[-1]
    for i in range(30):
        prices.append(high - (i + 1) * 100.0)
    # Phase 3: 40 candles bounce 47000 -> 47600 (ema9 crosses above ema21, price still near support)
    low = prices[-1]
    for i in range(40):
        prices.append(low + (i + 1) * 15.0)
    return prices


def _bearish_bounce_prices() -> list[float]:
    """Downtrend → sharp bounce to resistance → tiny pullback. Final price near resistance, below EMAs."""
    prices: list[float] = []
    # Phase 1: 200 candles slow downtrend 60000 -> 50000 (establishes EMAs above current)
    for i in range(200):
        prices.append(60000 - i * 50.0)
    # Phase 2: 30 candles bounce 50000 -> 53000 (creates new local high)
    low = prices[-1]
    for i in range(30):
        prices.append(low + (i + 1) * 100.0)
    # Phase 3: 40 candles pullback 53000 -> 52400 (ema9 crosses below ema21, price still near resistance)
    high = prices[-1]
    for i in range(40):
        prices.append(high - (i + 1) * 15.0)
    return prices


def test_bullish_when_price_above_emas_near_support():
    sig = compute_ta_signal(_candles(_bullish_pullback_prices()))
    assert sig.bias == Bias.BULLISH


def test_bearish_when_price_below_emas_near_resistance():
    sig = compute_ta_signal(_candles(_bearish_bounce_prices()))
    assert sig.bias == Bias.BEARISH


def test_requires_minimum_candles():
    with pytest.raises(ValueError, match="at least 210"):
        compute_ta_signal(_candles([50000] * 10))


def test_risk_reward_at_least_two_for_directional_signals():
    sig = compute_ta_signal(_candles(_bullish_pullback_prices()))
    if sig.bias != Bias.NEUTRAL:
        reward = abs(sig.take_profit - sig.entry)
        risk = abs(sig.stop_loss - sig.entry)
        assert reward >= risk * 2
