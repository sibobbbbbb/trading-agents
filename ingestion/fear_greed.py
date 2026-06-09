"""Crypto Fear & Greed Index context.

A single market-wide macro-sentiment read (0 = extreme fear, 100 = extreme greed)
from alternative.me. HYPE is a high-beta asset that follows broad crypto risk
appetite, and the index is one of the stronger contrarian signals for it: extreme
greed flags reversal/long-exhaustion risk, extreme fear flags capitulation/possible
bounce. This is advisory context fed into the reasoning prompt and metrics — it never
gates an order on its own.

Public read-only HTTP (no key). The index updates ~daily, so the live cycle caches
the result (see config fear_greed_refresh_seconds). Any failure degrades to None so a
data gap never blocks a trading cycle — same contract as the other advisory pollers.
"""
import logging

import httpx

logger = logging.getLogger(__name__)

_FNG_URL = "https://api.alternative.me/fng/"


def classify_fear_greed(value: int) -> str:
    """Map a 0..100 index value to a normalized band. Out-of-range inputs clamp to
    the nearest extreme so a malformed feed never raises."""
    v = max(0, min(100, int(value)))
    if v < 25:
        return "EXTREME_FEAR"
    if v < 45:
        return "FEAR"
    if v <= 55:
        return "NEUTRAL"
    if v <= 75:
        return "GREED"
    return "EXTREME_GREED"


def parse_fng_response(data: dict | None) -> dict | None:
    """Pull {value:int, classification:str, timestamp:int} out of a Fear & Greed
    payload. Returns None for an empty/malformed response (value not numeric)."""
    if not data:
        return None
    points = data.get("data") or []
    if not points:
        return None
    point = points[0] or {}
    raw = point.get("value")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    try:
        ts = int(point.get("timestamp"))
    except (TypeError, ValueError):
        ts = 0
    return {
        "value": value,
        "classification": point.get("value_classification") or classify_fear_greed(value),
        "timestamp": ts,
    }


async def fetch_fear_greed() -> dict | None:
    """GET the latest Fear & Greed index point. Returns {value, classification,
    timestamp} or None on any failure (timeout/HTTP/parse) so a data gap never
    blocks a cycle."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(_FNG_URL, params={"limit": 1})
            r.raise_for_status()
            return parse_fng_response(r.json())
    except Exception as e:
        logger.warning("fetch_fear_greed gagal (%s) — None", e)
        return None
