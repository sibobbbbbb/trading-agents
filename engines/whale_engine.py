"""Whale / smart-money tracking (OPP-1).

Neurobro tracks thousands of whale wallets; crypto-agents has the comparative advantage
that HYPE trades on Hyperliquid, whose taker feed is fully public. Rather than a generic
whale tracker, we read large prints straight from HYPE's own DEX: a trade whose notional
clears a threshold is smart-money-sized, and the buy-vs-sell split of those large prints
is a direct read on whether big traders are accumulating (net long) or distributing
(net short).

Produces an advisory `WhaleSignal` feeding the reasoning prompt's E (Smart Money, ±2)
component. Advisory only — never gates an order. Reuses the verified recentTrades feed
(ingestion.hyperliquid.fetch_recent_trades); degrades to a neutral signal on any failure.
The public feed is a recent window, so when no large print is present the signal is
simply neutral (whales aren't always active) — that is honest, not a failure.
"""
from engines.types import WhaleSignal
from ingestion.hyperliquid import coin_from_symbol, fetch_recent_trades

# Default notional (USD) above which a single taker print is treated as smart-money-sized.
WHALE_MIN_NOTIONAL = 50_000.0


def _notional(trade: dict) -> float | None:
    try:
        return float(trade.get("px")) * float(trade.get("sz"))
    except (TypeError, ValueError):
        return None


def filter_large_trades(trades: list, min_notional: float = WHALE_MIN_NOTIONAL) -> list:
    """Keep only prints whose notional (px*sz) clears the whale threshold."""
    out = []
    for t in trades or []:
        n = _notional(t)
        if n is not None and n >= min_notional:
            out.append(t)
    return out


def whale_flow(large_trades: list) -> dict:
    """Split large prints into long (taker-buy 'B') vs short (taker-sell 'A') notional.
    Empty -> balanced (long_pct 0.5) so 'no whales' reads as neutral, not directional."""
    long_notional = 0.0
    short_notional = 0.0
    for t in large_trades or []:
        n = _notional(t)
        if n is None:
            continue
        if t.get("side") == "B":
            long_notional += n
        elif t.get("side") == "A":
            short_notional += n
    total = long_notional + short_notional
    long_pct = long_notional / total if total > 0 else 0.5
    return {
        "long_notional": long_notional,
        "short_notional": short_notional,
        "long_pct": long_pct,
        "short_pct": 1.0 - long_pct,
        "net_flow_usd": long_notional - short_notional,
    }


def whale_score(long_pct: float) -> int:
    """Map large-trader long share to the E (Smart Money) component (-2..+2)."""
    if long_pct > 0.65:
        return 2
    if long_pct >= 0.55:
        return 1
    if long_pct > 0.45:
        return 0
    if long_pct >= 0.35:
        return -1
    return -2


def interpret_whale(trades: list, min_notional: float = WHALE_MIN_NOTIONAL) -> WhaleSignal:
    """Filter to large prints, then read their long/short split into a WhaleSignal."""
    large = filter_large_trades(trades, min_notional)
    flow = whale_flow(large)
    conviction = abs(flow["long_pct"] - 0.5) * 2 if large else 0.0
    return WhaleSignal(
        long_pct=flow["long_pct"],
        short_pct=flow["short_pct"],
        net_flow_usd=flow["net_flow_usd"],
        conviction=conviction,
        score=whale_score(flow["long_pct"]) if large else 0,
        whale_count=len(large),
    )


def neutral_whale_signal() -> WhaleSignal:
    return WhaleSignal(long_pct=0.5, short_pct=0.5, net_flow_usd=0.0, conviction=0.0, score=0, whale_count=0)


async def build_whale_signal(symbol: str = "HYPEUSDT", min_notional: float = WHALE_MIN_NOTIONAL) -> WhaleSignal:
    """Fetch recent trades for `symbol`'s coin and read whale flow from the large prints.
    Degrades to a neutral signal on any failure — never blocks a cycle."""
    trades = await fetch_recent_trades(coin_from_symbol(symbol))
    return interpret_whale(trades, min_notional)
