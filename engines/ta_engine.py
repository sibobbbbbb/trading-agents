import pandas as pd
import pandas_ta as ta

from engines.types import Bias, TASignal
from ingestion.types import OHLCV


def _find_support_resistance(df: pd.DataFrame, window: int = 20) -> tuple[float, float]:
    highs = df["high"].rolling(window, center=True).max()
    lows = df["low"].rolling(window, center=True).min()
    price = df["close"].iloc[-1]
    resistances = sorted([h for h in highs.dropna() if h > price])
    supports = sorted([l for l in lows.dropna() if l < price], reverse=True)
    return (
        supports[0] if supports else price * 0.98,
        resistances[0] if resistances else price * 1.02,
    )


def compute_ta_signal(candles: list[OHLCV]) -> TASignal:
    if len(candles) < 210:
        raise ValueError("compute_ta_signal requires at least 210 candles for EMA-200")

    df = pd.DataFrame([
        {"open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume}
        for c in candles
    ])
    df["ema9"] = ta.ema(df["close"], length=9)
    df["ema21"] = ta.ema(df["close"], length=21)
    df["ema200"] = ta.ema(df["close"], length=200)

    row = df.iloc[-1]
    price = row["close"]
    ema9, ema21, ema200 = float(row["ema9"]), float(row["ema21"]), float(row["ema200"])
    support, resistance = _find_support_resistance(df)

    near_support = (price - support) / price < 0.02
    near_resistance = (resistance - price) / price < 0.02

    if price > ema200 and ema9 > ema21 and near_support:
        bias = Bias.BULLISH
        entry, stop_loss = price, support * 0.995
        take_profit = entry + abs(entry - stop_loss) * 2.1
    elif price < ema200 and ema9 < ema21 and near_resistance:
        bias = Bias.BEARISH
        entry, stop_loss = price, resistance * 1.005
        take_profit = entry - abs(stop_loss - entry) * 2.1
    else:
        bias = Bias.NEUTRAL
        entry, stop_loss, take_profit = price, support * 0.995, resistance * 1.005

    return TASignal(
        bias=bias, entry=entry, stop_loss=stop_loss, take_profit=take_profit,
        support=support, resistance=resistance, ema9=ema9, ema21=ema21, ema200=ema200,
    )
