"""HyperLiquid DEX market context for HYPE.

We trade HYPEUSDT on Binance, but HYPE is the native token of HyperLiquid — its price
is heavily driven by activity on HyperLiquid's own perp DEX. Pulling HyperLiquid's
funding rate and open interest gives a venue-specific positioning read that Binance
alone misses, and the funding *spread* (HL vs Binance) flags when one venue's crowd is
more one-sided (squeeze risk).

Public read-only HTTP (POST /info). Any failure degrades to zeros so a data gap never
blocks a trading cycle — same contract as execution.order_executor.fetch_market_context.
"""
import logging

import httpx

logger = logging.getLogger(__name__)

_INFO_URL = "https://api.hyperliquid.xyz/info"
_QUOTES = ("USDT", "USDC", "BUSD", "USD")


def coin_from_symbol(symbol: str) -> str:
    """'HYPEUSDT' -> 'HYPE'. Strips a trailing fiat/stable quote so we can look the
    base asset up in HyperLiquid's universe (which is keyed by base coin name)."""
    s = symbol.upper()
    for q in _QUOTES:
        if s.endswith(q):
            return s[: -len(q)]
    return s


def parse_asset_context(meta: dict, asset_ctxs: list, coin: str) -> dict:
    """Pick the per-asset context for `coin` out of a metaAndAssetCtxs payload.

    `meta['universe']` and `asset_ctxs` are parallel arrays, so the coin's index in
    the universe indexes its context. Missing coin or fields degrade to zeros.
    """
    default = {"funding_rate": 0.0, "open_interest": 0.0, "mark_price": 0.0}
    universe = (meta or {}).get("universe", []) or []
    idx = next((i for i, a in enumerate(universe) if a.get("name") == coin), None)
    if idx is None or idx >= len(asset_ctxs or []):
        return default
    ctx = asset_ctxs[idx] or {}

    def _f(key: str) -> float:
        try:
            return float(ctx.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    return {
        "funding_rate": _f("funding"),
        "open_interest": _f("openInterest"),
        "mark_price": _f("markPx"),
    }


def funding_spread(hl_funding: float, binance_funding: float) -> float:
    """HL funding minus Binance funding. Positive => HyperLiquid longs pay more than
    Binance longs (HL crowd more long-biased, elevated long-squeeze risk); negative =>
    the inverse. A persistent spread is a venue-positioning signal."""
    return hl_funding - binance_funding


def parse_onchain_context(meta: dict, asset_ctxs: list, coin: str) -> dict:
    """Pull `coin`'s mark / oracle price + premium out of a metaAndAssetCtxs payload
    (OPP-3). Mark-vs-oracle is the perp premium — a crowd long/short skew read that
    funding alone misses. Missing coin or fields degrade to zeros."""
    default = {"mark_price": 0.0, "oracle_price": 0.0, "premium": 0.0}
    universe = (meta or {}).get("universe", []) or []
    idx = next((i for i, a in enumerate(universe) if a.get("name") == coin), None)
    if idx is None or idx >= len(asset_ctxs or []):
        return default
    ctx = asset_ctxs[idx] or {}

    def _f(key: str) -> float:
        try:
            return float(ctx.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    return {
        "mark_price": _f("markPx"),
        "oracle_price": _f("oraclePx"),
        "premium": _f("premium"),
    }


async def fetch_hyperliquid_context(coin: str = "HYPE") -> dict:
    """POST metaAndAssetCtxs and parse out `coin`'s funding / OI / mark.
    Degrades to zeros on any error so a HyperLiquid outage never blocks a cycle."""
    default = {"funding_rate": 0.0, "open_interest": 0.0, "mark_price": 0.0}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(_INFO_URL, json={"type": "metaAndAssetCtxs"})
            r.raise_for_status()
            data = r.json()
        # Response is [meta, assetCtxs].
        if not isinstance(data, list) or len(data) < 2:
            return default
        return parse_asset_context(data[0], data[1], coin)
    except Exception as e:
        logger.warning("fetch_hyperliquid_context gagal (%s) — asumsi 0", e)
        return default


async def fetch_onchain_context(coin: str = "HYPE") -> dict:
    """POST metaAndAssetCtxs and parse out `coin`'s mark / oracle / premium (OPP-3).
    Degrades to zeros on any error so a HyperLiquid outage never blocks a cycle."""
    default = {"mark_price": 0.0, "oracle_price": 0.0, "premium": 0.0}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(_INFO_URL, json={"type": "metaAndAssetCtxs"})
            r.raise_for_status()
            data = r.json()
        if not isinstance(data, list) or len(data) < 2:
            return default
        return parse_onchain_context(data[0], data[1], coin)
    except Exception as e:
        logger.warning("fetch_onchain_context gagal (%s) — asumsi 0", e)
        return default


async def fetch_recent_trades(coin: str = "HYPE") -> list:
    """POST recentTrades for `coin` — the public taker-side trade feed used to read
    aggressive order flow (OPP-3 cascade / OPP-1 whale flow). Each row carries
    side ('B' taker-buy / 'A' taker-sell), px, sz, time, users. Degrades to [] on any
    error so a data gap never blocks a cycle."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(_INFO_URL, json={"type": "recentTrades", "coin": coin})
            r.raise_for_status()
            data = r.json()
        return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning("fetch_recent_trades gagal (%s) — []", e)
        return []
