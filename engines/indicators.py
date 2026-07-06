"""Pure indicator helpers kept from the removed TA vote stack (TASK_REPO_CLEANUP.md).

No signal, vote, or bias logic lives here — only deterministic building blocks
the future detector stack (EMA 13/21, fib golden pocket, deviation, liquidity
sweep, engulfing) will reuse. Implemented in plain pandas (no pandas-ta): EMA is
an exponential weighted mean, ATR uses Wilder's smoothing, swing levels use a
trailing window with no lookahead.
"""
from __future__ import annotations

import pandas as pd

from ingestion.types import OHLCV


def to_dataframe(candles: list[OHLCV]) -> pd.DataFrame:
    """OHLCV dataclasses -> DataFrame with open/high/low/close/volume columns."""
    return pd.DataFrame([
        {"open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume}
        for c in candles
    ])


def ema(closes: pd.Series, length: int) -> pd.Series:
    """Exponential moving average (span=length, adjust=False — TradingView-style)."""
    return closes.ewm(span=length, adjust=False).mean()


def true_range(df: pd.DataFrame) -> pd.Series:
    """max(high-low, |high-prev_close|, |low-prev_close|)."""
    prev_close = df["close"].shift(1)
    return pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def atr(df: pd.DataFrame, length: int = 14) -> pd.Series:
    """Average True Range with Wilder's smoothing (RMA, alpha=1/length)."""
    return true_range(df).ewm(alpha=1.0 / length, adjust=False).mean()


def swing_levels(df: pd.DataFrame, window: int = 20) -> tuple[float, float]:
    """(nearest support below price, nearest resistance above price) from trailing
    rolling extremes — no center=True lookahead, includes the latest swing.
    Falls back to price -/+2% when no level exists on that side."""
    highs = df["high"].rolling(window).max()
    lows = df["low"].rolling(window).min()
    price = df["close"].iloc[-1]
    resistances = sorted([h for h in highs.dropna() if h > price])
    supports = sorted([l for l in lows.dropna() if l < price], reverse=True)
    return (
        supports[0] if supports else price * 0.98,
        resistances[0] if resistances else price * 1.02,
    )


def last_value(series: pd.Series, default: float = 0.0) -> float:
    """Last value of a Series with NaN/None/empty guards."""
    try:
        v = float(series.iloc[-1])
        return v if v == v else default      # NaN != NaN
    except Exception:
        return default
