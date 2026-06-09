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


@dataclass
class WhaleSignal:
    """Smart-money flow read (OPP-1) from large Hyperliquid taker prints. Advisory:
    feeds the reasoning prompt's E (Smart Money, ±2) component, never gates an order."""
    long_pct: float       # large buy notional / total large notional (0.5 = balanced/no data)
    short_pct: float      # 1 - long_pct
    net_flow_usd: float   # large buy notional - large sell notional
    conviction: float     # 0..1; how one-sided the whale flow is (0 = balanced/no whales)
    score: int            # E contribution, -2..+2
    whale_count: int      # number of large prints sampled


@dataclass
class NeuroSignal:
    """Optional external market-intelligence read (OPP-4, NeuroAPI). Strictly opt-in
    (only fetched when NEUROAPI_KEY is set). Fed to the reasoning prompt as SECONDARY
    external context — never a deterministic scoring component, never gates an order."""
    score: float       # composite 0..100
    whale_flow: str    # e.g. "accumulating" | "distributing" | "neutral" | "unknown"
    narrative: str     # active narrative text for the asset
