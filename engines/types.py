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


@dataclass
class SentimentSignal:
    score: float  # -1.0 to 1.0
    item_count: int
