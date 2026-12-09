"""Strategy-edge metrics computed from closed trades (T7).

These measure *strategy* health (does it make money?) rather than *system* health
(latency, equity). Pure functions over a list of trade dicts so they are testable
and reusable for live, paper, and A/B-arm comparisons.
"""
from __future__ import annotations

import statistics

from backtest.friction import expectancy, profit_factor

MIN_MEANINGFUL_TRADES = 30  # below this, metrics are noise (sample-size guard)


def _r_multiple(t: dict) -> float | None:
    """PnL expressed in units of initial risk: pnl / (|entry - stop| * size)."""
    risk = abs(float(t["entry_price"]) - float(t["stop_loss"])) * abs(float(t["position_size"]))
    if risk == 0:
        return None
    return float(t["pnl_usdt"]) / risk


def _sharpe(pnls: list[float]) -> float:
    if len(pnls) < 2:
        return 0.0
    sd = statistics.stdev(pnls)
    return statistics.mean(pnls) / sd if sd > 0 else 0.0


def _sortino(pnls: list[float]) -> float:
    if len(pnls) < 2:
        return 0.0
    downside = [p for p in pnls if p < 0]
    if len(downside) < 1:
        return float("inf") if statistics.mean(pnls) > 0 else 0.0
    dd = statistics.pstdev(downside) if len(downside) > 1 else abs(downside[0])
    return statistics.mean(pnls) / dd if dd > 0 else 0.0


def compute_edge_metrics(trades: list[dict]) -> dict:
    """trades: dicts with pnl_usdt, entry_price, stop_loss, position_size."""
    pnls = [float(t["pnl_usdt"]) for t in trades if t.get("pnl_usdt") is not None]
    rs = [r for r in (_r_multiple(t) for t in trades) if r is not None]
    n = len(pnls)
    wins = [p for p in pnls if p > 0]
    return {
        "total_trades": n,
        "win_rate": (len(wins) / n) if n else 0.0,
        "expectancy_usdt": expectancy(pnls),
        "profit_factor": profit_factor(pnls),
        "avg_r": (sum(rs) / len(rs)) if rs else 0.0,
        "sharpe": _sharpe(pnls),
        "sortino": _sortino(pnls),
        "statistically_meaningful": n >= MIN_MEANINGFUL_TRADES,
    }
