"""LEGACY types of the removed TA vote stack (TASK_REPO_CLEANUP.md).

Bias/TASignal are kept ONLY because the frozen evidence scripts under
scripts/session_* import them; no live code consumes them. New signal code
uses agents.state.TradeSignal via engines/signal_source.py instead.
"""
from dataclasses import dataclass
from enum import Enum


class Bias(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


@dataclass
class TASignal:
    bias: Bias
    entry: float
    stop_loss: float
    take_profit: float
    support: float
    resistance: float
    ema9: float
    ema21: float
    ema200: float
    rsi: float = 50.0
    macd: float = 0.0
    macd_signal: float = 0.0
    macd_hist: float = 0.0
    atr: float = 0.0
    adx: float = 0.0
    volume_ratio: float = 1.0


