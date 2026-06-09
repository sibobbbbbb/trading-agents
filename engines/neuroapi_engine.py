"""NeuroAPI external market-intelligence layer (OPP-4) — optional, strictly opt-in.

Rather than building every enrichment ourselves, NeuroAPI can be a single endpoint that
returns pre-processed market intelligence (composite score, whale flow, active narrative)
for the asset. It is treated as a SECONDARY reference fed to the reasoning prompt — never
a deterministic scoring component, never on the critical signal path.

Opt-in by design: fetch_neuro_signal returns None (no HTTP call) unless NEUROAPI_KEY is
set, so the agent's default behaviour is unchanged and there is no vendor dependency on
the critical path. NOTE: the request/response shape follows NeuroAPI's published docs and
could not be live-verified here (no key available), which is exactly why it stays dormant
by default and degrades to None on any error.
"""
import logging

import httpx

from config import settings
from engines.types import NeuroSignal
from ingestion.hyperliquid import coin_from_symbol

logger = logging.getLogger(__name__)


def parse_neuro_response(data: dict | None) -> NeuroSignal | None:
    """Parse a NeuroAPI composite-signal payload into a NeuroSignal. None in -> None out;
    missing/garbage fields degrade to neutral defaults (score 0, flow 'unknown')."""
    if data is None:
        return None
    try:
        score = float(data.get("score"))
    except (TypeError, ValueError):
        score = 0.0
    return NeuroSignal(
        score=score,
        whale_flow=str(data.get("whale_flow") or "unknown"),
        narrative=str(data.get("narrative") or ""),
    )


async def fetch_neuro_signal(symbol: str = "HYPEUSDT") -> NeuroSignal | None:
    """Fetch NeuroAPI composite intelligence for `symbol`'s coin. Returns None — with NO
    HTTP call — when NEUROAPI_KEY is unset, and None on any failure, so it never blocks a
    cycle and is inert unless explicitly configured."""
    if not settings.neuroapi_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{settings.neuroapi_base}/v1/signals",
                params={"asset": coin_from_symbol(symbol), "type": "composite"},
                headers={"Authorization": f"Bearer {settings.neuroapi_key}"},
            )
            r.raise_for_status()
            return parse_neuro_response(r.json())
    except Exception as e:
        logger.warning("fetch_neuro_signal gagal (%s) — None", e)
        return None
