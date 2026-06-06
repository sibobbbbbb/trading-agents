"""FRED macro-regime context.

A coarse risk-on / risk-off read derived from the US policy rate (FRED series DFF,
effective federal funds rate). Crypto is high-beta to global liquidity: a tightening
cycle (rates rising) is a risk-off backdrop, an easing cycle (rates falling) is
risk-on. This is advisory context fed into the reasoning prompt — it never gates an
order on its own.

FRED data is daily and slow-moving, so the live cycle caches the result (see config
fred_refresh_seconds). Requires a free API key (config fred_api_key); with no key the
fetch degrades to NEUTRAL and makes no HTTP call.
"""
import logging

import httpx

logger = logging.getLogger(__name__)

_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"
_FED_FUNDS_SERIES = "DFF"
_MISSING = "."  # FRED marks an unavailable observation with a literal dot


def latest_two_values(observations: list) -> tuple[float | None, float | None]:
    """From newest-first observations, return (latest, previous) numeric values,
    skipping FRED '.' missing markers. (None, None) if fewer than two usable points."""
    vals: list[float] = []
    for obs in observations or []:
        raw = obs.get("value")
        if raw is None or raw == _MISSING:
            continue
        try:
            vals.append(float(raw))
        except (TypeError, ValueError):
            continue
        if len(vals) == 2:
            break
    if len(vals) < 2:
        return (vals[0] if vals else None, None)
    return (vals[0], vals[1])


def classify_rate_regime(
    latest: float | None, previous: float | None, threshold: float = 0.10
) -> str:
    """RISK_OFF if the policy rate rose by more than `threshold`, RISK_ON if it fell by
    more than `threshold`, otherwise NEUTRAL. Unknown inputs -> NEUTRAL."""
    if latest is None or previous is None:
        return "NEUTRAL"
    delta = latest - previous
    if delta > threshold:
        return "RISK_OFF"
    if delta < -threshold:
        return "RISK_ON"
    return "NEUTRAL"


async def fetch_fred_series(series_id: str, api_key: str, limit: int = 40) -> list:
    """Fetch the newest `limit` observations for a FRED series (newest first).
    Returns [] on any error."""
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "sort_order": "desc",
        "limit": limit,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(_OBS_URL, params=params)
            r.raise_for_status()
            return r.json().get("observations", []) or []
    except Exception as e:
        logger.warning("fetch_fred_series(%s) gagal (%s) — []", series_id, e)
        return []


async def fetch_macro_regime(api_key: str) -> dict:
    """Classify the current macro regime from the effective fed funds rate.
    No key -> NEUTRAL with no HTTP call. Degrades to NEUTRAL on any failure."""
    out = {"regime": "NEUTRAL", "fed_funds": 0.0, "fed_funds_prev": 0.0}
    if not api_key:
        return out
    # ~1-month lookback: compare the latest print against one from roughly a month ago
    # so day-to-day noise in DFF doesn't flip the regime.
    obs = await fetch_fred_series(_FED_FUNDS_SERIES, api_key, limit=40)
    latest, _ = latest_two_values(obs)
    reference, _ = latest_two_values(obs[22:]) if len(obs) > 22 else (None, None)
    out["regime"] = classify_rate_regime(latest, reference)
    out["fed_funds"] = latest or 0.0
    out["fed_funds_prev"] = reference or 0.0
    return out
