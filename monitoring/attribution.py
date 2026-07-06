"""Trade performance slicing (OPP-6 survivor, TASK_REPO_CLEANUP.md).

edge.py answers "is the strategy profitable overall?". This slices closed trades
into buckets (e.g. direction) and computes the same edge metrics per bucket, plus
N-day period summaries. Pure functions over trade-row dicts so they stay testable
and reusable across the Telegram commands and Grafana panels. Reuses
edge.compute_edge_metrics rather than re-deriving win-rate / expectancy.
The removed-layer bucket helpers (sentiment band, fear-greed band, decision arm,
TA bias) died with their signal sources; historical signal_attribution rows remain
queryable in Postgres.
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
