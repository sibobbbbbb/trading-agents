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


@dataclass
class SentimentSignal:
    score: float  # -1.0 to 1.0
    item_count: int


@dataclass
class OnChainSignal:
    """Hyperliquid on-chain positioning read (OPP-3). Advisory: feeds the reasoning
    prompt's D3 (liquidation-cascade) component, never gates an order on its own."""
    premium_skew: float    # (mark-oracle)/oracle; + = perps rich = crowd net long
    flow_imbalance: float  # taker buy-vs-sell notional imbalance in [-1, 1]; + = aggressive buying
    cascade_side: str      # "LONG" (longs cascading out) | "SHORT" (shorts squeezed) | "NONE"
    score: int             # D3 contribution: +1 short-squeeze, -1 long-cascade, 0 none
    trade_count: int       # recent trades sampled
