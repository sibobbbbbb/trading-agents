"""Walk-forward out-of-sample harness (T2).

A single in-sample backtest is the classic overfitting trap. This splits the window
into sequential (train, test) folds, runs the strategy on each OUT-OF-SAMPLE test
window only, tags each window's market regime, and reports per-fold and per-regime
metrics plus variance — so regime-dependence and fragility are visible.

Usage:
  python -m backtest.walkforward --symbol HYPEUSDT --timeframe 1h \
      --start 2024-01-01 --end 2024-12-31 --folds 6
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

TREND_THRESHOLD = 0.03  # |relative drift| above this = trending, else chop


@dataclass
class Fold:
    index: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime


def split_folds(start: datetime, end: datetime, folds: int) -> list[Fold]:
    """Expanding-window split: the first segment is the initial train set; each of the
    `folds` subsequent equal segments is one OOS test window. Train always precedes
    test, and test windows are sequential and non-overlapping."""
    if folds < 1:
        raise ValueError("folds must be >= 1")
    seg = (end - start) / (folds + 1)
    out: list[Fold] = []
    for i in range(folds):
        test_start = start + seg * (i + 1)
        test_end = end if i == folds - 1 else start + seg * (i + 2)
        out.append(Fold(index=i, train_start=start, train_end=test_start,
                        test_start=test_start, test_end=test_end))
    return out


def tag_regime(closes: list[float], trend_threshold: float = TREND_THRESHOLD) -> str:
    """Deterministic regime label from a close series.

    Compares the mean of the first third vs the last third (robust to intrabar
    oscillation, unlike a raw first-vs-last drift): a large positive shift is
    trending_up, large negative is trending_down, otherwise chop.
    """
    n = len(closes)
    if n < 6:
        return "chop"
    k = max(1, n // 3)
    mean_first = statistics.mean(closes[:k])
    mean_last = statistics.mean(closes[-k:])
    if mean_first == 0:
        return "chop"
    rel = (mean_last - mean_first) / mean_first
    if rel > trend_threshold:
        return "trending_up"
    if rel < -trend_threshold:
        return "trending_down"
    return "chop"


async def _window_regime(symbol: str, timeframe: str, lo: datetime, hi: datetime) -> str:
    from store.postgres import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT close FROM ohlcv WHERE symbol=$1 AND timeframe=$2
               AND open_time >= $3 AND open_time <= $4 ORDER BY open_time""",
            symbol, timeframe, lo, hi,
        )
    return tag_regime([float(r["close"]) for r in rows])


async def _fetch_result(run_id: str) -> dict:
    from store.postgres import get_pool
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT total_return_pct, buyhold_return_pct, alpha_pct, max_drawdown_pct, "
            "win_rate, profit_factor, expectancy_usdt, total_trades FROM backtest_results "
            "WHERE id=$1", run_id,
        )
    return dict(row) if row else {}


async def run_walkforward(symbol: str, start: str, end: str,
                          timeframe: str = "1h", folds: int = 6) -> dict:
    from backtest.runner import run as backtest_run

    start_dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end_dt = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)
    fold_defs = split_folds(start_dt, end_dt, folds)

    per_fold: list[dict] = []
    for f in fold_defs:
        regime = await _window_regime(symbol, timeframe, f.test_start, f.test_end)
        run_id = await backtest_run(
            symbol, f.test_start.isoformat(), f.test_end.isoformat(), timeframe,
            fold_index=f.index, regime=regime, is_out_of_sample=True,
        )
        metrics = await _fetch_result(run_id)
        rec = {"fold": f.index, "regime": regime, "run_id": run_id, **metrics}
        per_fold.append(rec)
        logger.info("Fold %d [%s] %s→%s: return=%.2f%% alpha=%.2f%% trades=%s",
                    f.index, regime, f.test_start.date(), f.test_end.date(),
                    float(metrics.get("total_return_pct") or 0) * 100,
                    float(metrics.get("alpha_pct") or 0) * 100,
                    metrics.get("total_trades"))

    def _vals(key: str) -> list[float]:
        return [float(r.get(key) or 0.0) for r in per_fold]

    returns = _vals("total_return_pct")
    alphas = _vals("alpha_pct")
    by_regime: dict[str, list[float]] = {}
    for r in per_fold:
        by_regime.setdefault(r["regime"], []).append(float(r.get("alpha_pct") or 0.0))

    summary = {
        "symbol": symbol, "timeframe": timeframe, "folds": folds,
        "per_fold": per_fold,
        "mean_return_pct": statistics.mean(returns) if returns else 0.0,
        "stddev_return_pct": statistics.pstdev(returns) if len(returns) > 1 else 0.0,
        "mean_alpha_pct": statistics.mean(alphas) if alphas else 0.0,
        "stddev_alpha_pct": statistics.pstdev(alphas) if len(alphas) > 1 else 0.0,
        "positive_alpha_folds": sum(1 for a in alphas if a > 0),
        "regime_mean_alpha": {k: statistics.mean(v) for k, v in by_regime.items()},
    }
    logger.info("Walk-forward summary: mean_alpha=%.2f%% (±%.2f) positive_alpha_folds=%d/%d | by regime: %s",
                summary["mean_alpha_pct"] * 100, summary["stddev_alpha_pct"] * 100,
                summary["positive_alpha_folds"], folds,
                {k: f"{v*100:.2f}%" for k, v in summary["regime_mean_alpha"].items()})
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--timeframe", default="1h")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--folds", type=int, default=6)
    args = p.parse_args()
    asyncio.run(run_walkforward(args.symbol, args.start, args.end, args.timeframe, args.folds))
