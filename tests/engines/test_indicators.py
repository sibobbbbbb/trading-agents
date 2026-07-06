import math
from datetime import datetime, timezone

import pandas as pd

from engines.indicators import atr, ema, last_value, swing_levels, to_dataframe, true_range
from ingestion.types import OHLCV


def _candles(prices: list[float], spread: float = 10.0) -> list[OHLCV]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24),
              p - spread, p + spread, p - 2 * spread, p, 1.0)
        for i, p in enumerate(prices)
    ]


def test_to_dataframe_columns_and_order():
    df = to_dataframe(_candles([100.0, 101.0, 102.0]))
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert list(df["close"]) == [100.0, 101.0, 102.0]


def test_ema_constant_series_is_constant():
    s = pd.Series([50.0] * 100)
    assert ema(s, 21).iloc[-1] == 50.0


def test_ema_tracks_direction_and_shorter_reacts_faster():
    s = pd.Series([100.0] * 50 + [110.0] * 10)
    e9, e21 = ema(s, 9).iloc[-1], ema(s, 21).iloc[-1]
    assert 100.0 < e21 < e9 <= 110.0  # both rising, short EMA closer to price


def test_true_range_includes_gap_from_prev_close():
    # bar 2 gaps far above bar 1's close: the gap makes |high - prev_close| the
    # largest term, so TR must be measured from the previous close
    df = pd.DataFrame({
        "open": [100, 130], "high": [105, 135], "low": [95, 125],
        "close": [100, 130], "volume": [1, 1],
    })
    tr = true_range(df)
    assert tr.iloc[1] == 35.0  # high(135) - prev_close(100)


def test_atr_converges_to_constant_range():
    prices = [100.0 for _ in range(300)]
    df = to_dataframe(_candles(prices, spread=10.0))  # constant H-L = 30
    val = atr(df, 14).iloc[-1]
    assert math.isclose(val, 30.0, rel_tol=1e-3)


def test_swing_levels_trailing_no_lookahead():
    # 100 flat bars at 100, then a dip to 90 and recovery to 95: support must be
    # below price, resistance above, both from trailing extremes only.
    prices = [100.0] * 100 + [90.0] + [95.0] * 30
    df = to_dataframe(_candles(prices, spread=1.0))
    support, resistance = swing_levels(df, window=20)
    price = df["close"].iloc[-1]
    assert support < price < resistance


def test_swing_levels_fallback_when_one_sided():
    # monotonically rising closes -> little/no resistance above the last price
    prices = [100.0 + i for i in range(60)]
    df = to_dataframe(_candles(prices, spread=0.1))
    support, resistance = swing_levels(df, window=20)
    price = df["close"].iloc[-1]
    assert support < price
    assert resistance > price


def test_last_value_guards():
    assert last_value(pd.Series([1.0, 2.0])) == 2.0
    assert last_value(pd.Series([1.0, float("nan")]), default=7.0) == 7.0
    assert last_value(pd.Series([], dtype=float), default=3.0) == 3.0
