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


def test_bullish_when_price_above_all_emas():
    prices = [40000 + i * 60 for i in range(250)]
    assert compute_ta_signal(_candles(prices)).bias == Bias.BULLISH


def test_bearish_when_price_below_all_emas():
    prices = [55000 - i * 60 for i in range(250)]
    assert compute_ta_signal(_candles(prices)).bias == Bias.BEARISH


def test_requires_minimum_candles():
    with pytest.raises(ValueError, match="at least 210"):
        compute_ta_signal(_candles([50000] * 10))


def test_risk_reward_at_least_two():
    prices = [40000 + i * 60 for i in range(250)]
    sig = compute_ta_signal(_candles(prices))
    if sig.bias != Bias.NEUTRAL:
        reward = abs(sig.take_profit - sig.entry)
        risk = abs(sig.stop_loss - sig.entry)
        assert reward >= risk * 2
