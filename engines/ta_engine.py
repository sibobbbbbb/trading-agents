import pandas as pd
import pandas_ta as ta

from engines.types import Bias, TASignal
from ingestion.types import OHLCV

_ADX_TREND = 20.0          # below this = chop, no directional bias


def _last(series, default: float = 0.0) -> float:
    """Last value of a Series with NaN/None/empty guards."""
    try:
        v = float(series.iloc[-1])
        return v if v == v else default      # NaN != NaN
    except Exception:
        return default


def _pick(df, substr: str):
    """Return the first column whose (upper-cased) name contains substr — robust to
    pandas-ta version-specific column suffixes (e.g. MACD_12_26_9, ADX_14)."""
    if df is None:
        return None
    for c in df.columns:
        if substr in c.upper():
            return df[c]
    return None


def _find_support_resistance(df: pd.DataFrame, window: int = 20) -> tuple[float, float]:
    # trailing window only — no center=True lookahead, includes the latest swing
    highs = df["high"].rolling(window).max()
    lows = df["low"].rolling(window).min()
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
    df["rsi"] = ta.rsi(df["close"], length=14)
    df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)
    df["vol_sma20"] = ta.sma(df["volume"], length=20)
    macd_df = ta.macd(df["close"], fast=12, slow=26, signal=9)
    adx_df = ta.adx(df["high"], df["low"], df["close"], length=14)

    row = df.iloc[-1]
    price = float(row["close"])
    ema9 = _last(df["ema9"], price)
    ema21 = _last(df["ema21"], price)
    ema200 = _last(df["ema200"], price)
    rsi = _last(df["rsi"], 50.0)
    atr = _last(df["atr"], price * 0.01)
    macd_line = _last(_pick(macd_df, "MACD_"), 0.0)
    macd_sig = _last(_pick(macd_df, "MACDS"), 0.0)
    macd_hist = _last(_pick(macd_df, "MACDH"), 0.0)
    adx = _last(_pick(adx_df, "ADX"), 0.0)
    vol_sma = _last(df["vol_sma20"], float(row["volume"]) or 1.0)
    volume_ratio = (float(row["volume"]) / vol_sma) if vol_sma > 0 else 1.0
    support, resistance = _find_support_resistance(df)

    # --- Directional vote, decoupled from S/R proximity ---------------------
    bull = bear = 0
    for cond in (price > ema200, ema9 > ema21, macd_hist > 0, rsi >= 50):
        if cond:
            bull += 1
        else:
            bear += 1
    trending = adx >= _ADX_TREND

    # Bias from the trend/momentum vote, gated only by ADX (real trend vs chop).
    # RSI extremes are deliberately NOT a veto — riding strong RSI is the momentum
    # edge; exhaustion handling is delegated to the reasoning layer.
    if bull >= 3 and trending:
        bias = Bias.BULLISH
    elif bear >= 3 and trending:
        bias = Bias.BEARISH
    else:
        bias = Bias.NEUTRAL

    # --- ATR-sized levels (RR ~2.1 → clears risk_gate MIN_RISK_REWARD=2.0) --
    risk = max(atr * 1.5, price * 0.005)
    if bias == Bias.BEARISH:
        entry, stop_loss, take_profit = price, price + risk, price - risk * 2.1
    else:  # BULLISH or NEUTRAL → long-oriented default levels
        entry, stop_loss, take_profit = price, price - risk, price + risk * 2.1

    return TASignal(
        bias=bias, entry=entry, stop_loss=stop_loss, take_profit=take_profit,
        support=support, resistance=resistance,
        ema9=ema9, ema21=ema21, ema200=ema200,
        rsi=rsi, macd=macd_line, macd_signal=macd_sig, macd_hist=macd_hist,
        atr=atr, adx=adx, volume_ratio=volume_ratio,
    )
