"""Hyperliquid on-chain analytics (OPP-3).

HYPE trades on Hyperliquid — a transparent on-chain perp DEX — so its order flow and
positioning are public in a way a Binance pair's never are. This engine reads the
native `recentTrades` taker feed and the mark-vs-oracle premium to produce an advisory
`OnChainSignal`:

- flow_imbalance: aggressive taker buy-vs-sell notional in [-1, 1]. A strong one-sided
  spike is the public, observable proxy for a forced-positioning move — heavy taker
  SELLING = longs cascading out (bearish), heavy taker BUYING = shorts being squeezed
  (bullish). The public feed does NOT tag liquidations explicitly, so we read the flow
  imbalance rather than overclaim a liquidation count.
- premium_skew: (mark - oracle) / oracle. Perps rich to spot = crowd net long.

The signal feeds the reasoning prompt's D3 (positioning) component. It is advisory and
never gates an order; all fetches degrade safely (see ingestion.hyperliquid).
"""
from engines.types import OnChainSignal
from ingestion.hyperliquid import (
    coin_from_symbol,
    fetch_onchain_context,
    fetch_recent_trades,
)

# Default imbalance magnitude above which one-sided taker flow counts as a cascade/squeeze.
CASCADE_THRESHOLD = 0.6


def taker_flow_imbalance(trades: list) -> dict:
    """Aggregate taker buy vs sell notional. Hyperliquid `side`: 'B' = taker bought
    (long pressure), 'A' = taker sold (short pressure). Malformed rows are skipped."""
    buy = 0.0
    sell = 0.0
    for t in trades or []:
        try:
            notional = float(t.get("px")) * float(t.get("sz"))
        except (TypeError, ValueError):
            continue
        if t.get("side") == "B":
            buy += notional
        elif t.get("side") == "A":
            sell += notional
    total = buy + sell
    imbalance = (buy - sell) / total if total > 0 else 0.0
    return {"buy_notional": buy, "sell_notional": sell, "imbalance": imbalance}


def premium_skew(mark: float, oracle: float) -> float:
    """(mark - oracle) / oracle. Positive = perps trade rich to spot = crowd net long."""
    if not oracle:
        return 0.0
    return (mark - oracle) / oracle


def classify_cascade(imbalance: float, threshold: float = CASCADE_THRESHOLD) -> str:
    """Map a taker-flow imbalance to the side under pressure. Heavy aggressive buying
    (>= +threshold) squeezes SHORTs; heavy aggressive selling (<= -threshold) cascades
    LONGs out. Otherwise NONE."""
    if imbalance >= threshold:
        return "SHORT"
    if imbalance <= -threshold:
        return "LONG"
    return "NONE"


def onchain_score(cascade_side: str) -> int:
    """D3 contribution: a short squeeze is bullish (+1), a long cascade is bearish (-1)."""
    return {"SHORT": 1, "LONG": -1}.get(cascade_side, 0)


def interpret_onchain(
    trades: list, mark: float, oracle: float, threshold: float = CASCADE_THRESHOLD
) -> OnChainSignal:
    """Combine taker order flow + premium skew into an OnChainSignal."""
    flow = taker_flow_imbalance(trades)
    cascade = classify_cascade(flow["imbalance"], threshold)
    return OnChainSignal(
        premium_skew=premium_skew(mark, oracle),
        flow_imbalance=flow["imbalance"],
        cascade_side=cascade,
        score=onchain_score(cascade),
        trade_count=len(trades or []),
    )


def neutral_onchain_signal() -> OnChainSignal:
    return OnChainSignal(premium_skew=0.0, flow_imbalance=0.0, cascade_side="NONE", score=0, trade_count=0)


async def build_onchain_signal(symbol: str = "HYPEUSDT") -> OnChainSignal:
    """Fetch recent trades + mark/oracle for `symbol`'s coin and interpret them.
    Degrades to a neutral signal on any failure — never blocks a cycle."""
    coin = coin_from_symbol(symbol)
    trades = await fetch_recent_trades(coin)
    ctx = await fetch_onchain_context(coin)
    return interpret_onchain(trades, ctx["mark_price"], ctx["oracle_price"])
