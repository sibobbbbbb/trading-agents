"""Signal performance attribution (OPP-6, Neuroarena-inspired).

edge.py answers "is the strategy profitable overall?". This answers "WHICH signal
source / regime is profitable?" — by slicing closed trades into buckets (decision arm,
direction, sentiment band, fear-greed band, ...) and computing the same edge metrics per
bucket, plus N-day period summaries. Pure functions over trade-row dicts so they stay
testable and reusable across the Telegram commands and Grafana panels. Reuses
edge.compute_edge_metrics rather than re-deriving win-rate / expectancy.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from monitoring.edge import compute_edge_metrics


def filter_recent(trades: list[dict], now: datetime, days: int) -> list[dict]:
    """Keep trades whose exit_time falls within the last `days`. Rows without an
    exit_time (still-open trades) are excluded."""
    cutoff = now - timedelta(days=days)
    out = []
    for t in trades or []:
        exit_time = t.get("exit_time")
        if exit_time is None:
            continue
        if exit_time >= cutoff:
            out.append(t)
    return out


def ta_bias_to_score(bias: str | None) -> int:
    """Map a TA bias enum value to its directional integer for signal_attribution
    (GATE 4 / OPP-6). BULLISH=+1, BEARISH=-1; anything else (NEUTRAL, missing, garbage)
    degrades to 0 so a bad value never raises at trade-record time."""
    return {"BULLISH": 1, "BEARISH": -1}.get(bias or "", 0)


def sentiment_bucket(score: float) -> str:
    """Bucket a -1..1 sentiment score into positive / neutral / negative."""
    if score > 0.2:
        return "positive"
    if score < -0.2:
        return "negative"
    return "neutral"


def fear_greed_bucket(value: int) -> str:
    """Bucket a 0..100 Fear & Greed value into the standard bands."""
    from ingestion.fear_greed import classify_fear_greed
    return classify_fear_greed(value)


def attribution_by(trades: list[dict], key: str) -> dict[str, dict]:
    """Group trades by row[key] (missing -> 'unknown') and compute edge metrics per
    group. Returns {group_label: edge_metrics}."""
    groups: dict[str, list[dict]] = {}
    for t in trades or []:
        label = str(t.get(key)) if t.get(key) is not None else "unknown"
        groups.setdefault(label, []).append(t)
    return {label: compute_edge_metrics(rows) for label, rows in groups.items()}


def rank_buckets(attribution: dict[str, dict], metric: str = "expectancy_usdt") -> list[tuple[str, dict]]:
    """Order attribution groups by `metric`, best first."""
    return sorted(attribution.items(), key=lambda kv: kv[1].get(metric, 0.0), reverse=True)
