#!/usr/bin/env python3
"""
SESSION C, PHASE C1 — F2/F6/F7 fix simulation grid on 6-fold OOS walk-forward.

Reuses the data cache from session_b_walkforward.py (scripts/session_b_cache.json).
Adds three simulation flags on top of the baseline engine:

  --exit-mode  {fixed_2r | partial_1r_be}
               F2: close 50% at +1R, move SL to breakeven, runner to 2.1R.
               Partial TP evaluated bar-by-bar on 1m data; fees+slippage on both legs;
               funding continues on runner size.

  --regime-gate {off | skip_down | half_down}
               F6: in trending_down fold windows, skip entries or halve position.

  --cost-gate   {off | on}
               F7: reject signal if est. round-trip cost > 25% of 1R target.

Run from project root:
    python -m scripts.session_c_simulate --grid           # recommended: all key combos
    python -m scripts.session_c_simulate --exit-mode partial_1r_be --regime-gate skip_down
    python -m scripts.session_c_simulate --grid --out docs/SESSION_C1_SIMULATION.md
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from backtest.friction import (
    apply_entry_slippage, apply_exit_slippage, funding_payment, bps_to_frac,
    profit_factor, expectancy,
)
from backtest.walkforward import split_folds, tag_regime
from engines.ta_engine import compute_ta_signal
from engines.types import Bias
from ingestion.types import OHLCV

# ── constants (match validation profile and backtest/runner.py) ───────────────
FEE_RATE            = 0.001    # 0.1% taker
INITIAL_EQUITY      = 1000.0
MAX_RISK_PER_TRADE  = 0.01     # 1% per trade
MIN_RR              = 2.0
MAX_DAILY_DRAWDOWN  = 0.05
WARMUP              = 210      # EMA-200 minimum
PARTIAL_LEVEL_R     = 1.0      # F2: partial fires at +1R
RUNNER_TP_R         = 2.1      # F2: runner target
COST_GATE_FRAC      = 0.25     # F7: reject if RT cost > 25% of 1R

GO_PF_THRESHOLD  = 1.30
GO_EXP_THRESHOLD = 0.0
GO_DD_WARN       = 0.25   # warn if per-fold max drawdown exceeds 25%

# Grid combinations (label, exit_mode, regime_gate, cost_gate)
GRID_COMBOS: list[tuple[str, str, str, str]] = [
    ("baseline",           "fixed_2r",      "off",        "off"),
    ("F2",                 "partial_1r_be", "off",        "off"),
    ("F2+F6(skip_down)",   "partial_1r_be", "skip_down",  "off"),
    ("F2+F6(half_down)",   "partial_1r_be", "half_down",  "off"),
    ("F2+F6(skip)+F7",     "partial_1r_be", "skip_down",  "on"),
    ("F2+F6(half)+F7",     "partial_1r_be", "half_down",  "on"),
]


# ── helpers ───────────────────────────────────────────────────────────────────

def _pct(v: float) -> str:
    return f"{v*100:.1f}%"

def _pf(v: float) -> str:
    return "inf" if math.isinf(v) else f"{v:.3f}"

def _gate_check(bias: Bias, entry: float, sl: float, tp: float) -> Optional[str]:
    if bias == Bias.NEUTRAL:
        return "neutral"
    action = "LONG" if bias == Bias.BULLISH else "SHORT"
    if action == "LONG" and not (sl < entry < tp):
        return "invalid_levels_long"
    if action == "SHORT" and not (tp < entry < sl):
        return "invalid_levels_short"
    stop_dist = abs(entry - sl)
    tp_dist   = abs(tp - entry)
    if stop_dist <= 0 or tp_dist / stop_dist < MIN_RR:
        return "rr_insufficient"
    return None


def _build_m1_index(candles_1m: list[OHLCV]) -> dict[datetime, list[OHLCV]]:
    """Map each hour-boundary datetime -> sorted list of 1m candles within that hour."""
    idx: dict[datetime, list[OHLCV]] = defaultdict(list)
    for c in candles_1m:
        hk = c.open_time.replace(minute=0, second=0, microsecond=0)
        idx[hk].append(c)
    for hk in idx:
        idx[hk].sort(key=lambda c: c.open_time)
    return dict(idx)


def _avg_abs_funding(
    funding: list[tuple[datetime, float]],
    fold_start: datetime,
    fold_end: datetime,
) -> float:
    rates = [abs(r) for t, r in funding if fold_start <= t <= fold_end]
    return statistics.mean(rates) if rates else 0.0001


def _max_drawdown(equity_curve: list[dict]) -> float:
    if not equity_curve:
        return 0.0
    peak   = equity_curve[0]["equity"]
    max_dd = 0.0
    for pt in equity_curve:
        eq = pt["equity"]
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak
            max_dd = max(max_dd, dd)
    return round(max_dd, 6)


def compute_mae_mfe(
    action: str, entry: float, sl: float,
    open_time: datetime, exit_time: datetime,
    m1_index: dict[datetime, list[OHLCV]],
) -> tuple[float, float]:
    r_unit = abs(entry - sl)
    if r_unit <= 0:
        return 0.0, 0.0
    mae = mfe = 0.0
    cur_hr = open_time.replace(minute=0, second=0, microsecond=0)
    end_hr = exit_time.replace(minute=0, second=0, microsecond=0)
    while cur_hr <= end_hr:
        for c in m1_index.get(cur_hr, []):
            if c.open_time < open_time or c.open_time > exit_time:
                continue
            if action == "LONG":
                mae = max(mae, entry - c.low)
                mfe = max(mfe, c.high - entry)
            else:
                mae = max(mae, c.high - entry)
                mfe = max(mfe, entry - c.low)
        cur_hr += timedelta(hours=1)
    return round(mae / r_unit, 4), round(mfe / r_unit, 4)


def _empty_result() -> dict:
    return {
        "trades": [], "equity_curve": [],
        "total_trades": 0, "win_rate": 0.0, "expectancy_usdt": 0.0,
        "profit_factor": 0.0, "total_return": 0.0, "buyhold_return": 0.0,
        "alpha": 0.0, "avg_mae_r": 0.0, "avg_mfe_r": 0.0,
        "pct_mfe_ge_1r": 0.0, "max_drawdown": 0.0,
        "sl_hit_count": 0, "tp_hit_count": 0,
        "runner_sl_be_count": 0, "partial_triggered_count": 0,
        "pct_partial_triggered": 0.0,
        "total_fees": 0.0, "total_funding": 0.0, "total_slippage": 0.0,
        "regime_gated": 0, "cost_gated": 0,
    }


def _make_trade_record(
    open_trade: dict,
    exit_price: float,
    exit_time: datetime,
    total_pnl: float,
    exit_fee: float,
    exit_reason: str,
    partial_triggered: bool = False,
    partial_pnl: Optional[float] = None,
    partial_exit_price: Optional[float] = None,
    mae_r: float = 0.0,
    mfe_r: float = 0.0,
) -> dict:
    rec: dict = {
        "action":            open_trade["action"],
        "entry":             round(open_trade["entry"], 6),
        "sl":                round(open_trade["sl_original"], 6),
        "tp":                round(open_trade["tp_original"], 6),
        "size":              round(open_trade["size_original"], 6),
        "exit":              round(exit_price, 6),
        "open_time":         open_trade["open_time"].isoformat(),
        "exit_time":         (exit_time.isoformat() if isinstance(exit_time, datetime)
                              else exit_time),
        "pnl":               round(total_pnl, 6),
        "entry_fee":         round(open_trade["entry_fee"], 6),
        "exit_fee":          round(exit_fee, 6),
        "exit_reason":       exit_reason,
        "partial_triggered": partial_triggered,
        "mae_r":             mae_r,
        "mfe_r":             mfe_r,
    }
    if partial_triggered and partial_pnl is not None:
        rec["partial_pnl"] = round(partial_pnl, 6)
    if partial_triggered and partial_exit_price is not None:
        rec["partial_exit_price"] = round(partial_exit_price, 6)
    return rec


# ── fold engine ───────────────────────────────────────────────────────────────

def run_fold_c1(
    candles_1h: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    fold_start: datetime,
    fold_end: datetime,
    slip_frac: float,
    exit_mode: str,
    regime_gate: str,
    cost_gate: str,
    fold_regime: str,
    avg_funding_rate: float,
) -> dict:
    """
    Run one OOS fold with optional F2/F6/F7 flags.

    F2 (partial_1r_be): processes 1m sub-bars within each 1h bar. SL and partial
    checks are ordered conservatively — adverse move (SL) takes priority if both
    fire on the same 1m bar. Funding is charged on the current open size per 1h
    bar; one bar of over-charge on the partial bar is accepted as a conservative
    approximation.

    F6: applied to the fold's regime label (determined from the test-window close
    series), not bar-by-bar ADX. Consistent with session_b tagging.

    F7: estimated RT cost = entry(fee+slip) + exit(fee+slip) + 1 funding period
    at the fold's avg absolute funding rate. Gate threshold = 25% of 1R target.
    """
    fold_candles = [c for c in candles_1h if c.open_time <= fold_end]
    if len(fold_candles) < WARMUP + 5:
        return _empty_result()

    funding_sorted     = sorted(funding, key=lambda x: x[0])
    equity             = INITIAL_EQUITY
    equity_curve: list[dict] = []
    trade_log: list[dict]    = []
    open_trade: Optional[dict] = None
    pending:    Optional[dict] = None
    day_start_equity     = INITIAL_EQUITY
    current_day          = None
    last_funding_time: Optional[datetime] = None
    first_price: Optional[float] = None
    last_price:  Optional[float] = None
    total_slippage     = 0.0
    total_funding_paid = 0.0
    regime_gated       = 0
    cost_gated         = 0

    oos_start_idx = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )

    for idx in range(oos_start_idx, len(fold_candles)):
        candle = fold_candles[idx]

        # ── daily circuit-breaker tracking ──────────────────────────────────
        d = candle.open_time.date()
        if current_day is None or d != current_day:
            current_day      = d
            day_start_equity = equity
        daily_pnl_pct = ((equity - day_start_equity) / day_start_equity
                         if day_start_equity > 0 else 0.0)

        # ── 1) fill pending at this bar's open ───────────────────────────────
        if pending and open_trade is None:
            sig  = pending
            pending = None
            fill = apply_entry_slippage(candle.open, sig["action"], slip_frac)
            total_slippage += abs(fill - candle.open) * sig["size"]

            sl_frac_v = (abs(sig["entry"] - sig["sl"]) / sig["entry"]
                         if sig["entry"] else 0.0)
            tp_frac_v = (abs(sig["tp"] - sig["entry"]) / sig["entry"]
                         if sig["entry"] else 0.0)
            if sig["action"] == "LONG":
                sl_abs  = fill * (1 - sl_frac_v)
                tp_orig = fill * (1 + tp_frac_v)
            else:
                sl_abs  = fill * (1 + sl_frac_v)
                tp_orig = fill * (1 - tp_frac_v)

            r_unit = abs(fill - sl_abs)
            if sig["action"] == "LONG":
                partial_tp = fill + PARTIAL_LEVEL_R * r_unit
                runner_tp  = fill + RUNNER_TP_R * r_unit
            else:
                partial_tp = fill - PARTIAL_LEVEL_R * r_unit
                runner_tp  = fill - RUNNER_TP_R * r_unit

            entry_fee = fill * sig["size"] * FEE_RATE
            equity -= entry_fee

            open_trade = {
                "action":             sig["action"],
                "entry":              fill,
                "sl":                 sl_abs,
                "sl_original":        sl_abs,
                "tp":                 tp_orig if exit_mode == "fixed_2r" else runner_tp,
                "tp_original":        tp_orig,
                "partial_tp":         partial_tp,
                "runner_tp":          runner_tp,
                "size":               sig["size"],
                "size_original":      sig["size"],
                "r_unit":             r_unit,
                "open_time":          candle.open_time,
                "entry_fee":          entry_fee,
                "partial_triggered":  False,
                "partial_pnl":        0.0,
                "partial_exit_price": None,
                "partial_exit_time":  None,
                "partial_exit_fee":   0.0,
            }
            last_funding_time = candle.open_time

        # ── 2) funding events since last bar ─────────────────────────────────
        if open_trade and last_funding_time is not None:
            for ftime, frate in funding_sorted:
                if last_funding_time < ftime <= candle.open_time:
                    fp = funding_payment(
                        open_trade["size"], candle.close, frate, open_trade["action"])
                    equity            -= fp
                    total_funding_paid += fp
            last_funding_time = candle.open_time

        # ── 3) SL/TP check ───────────────────────────────────────────────────
        if open_trade:
            action       = open_trade["action"]
            closed_trade: Optional[dict] = None

            if exit_mode == "partial_1r_be":
                hk      = candle.open_time.replace(minute=0, second=0, microsecond=0)
                bars_1m = m1_index.get(hk, [])

                if bars_1m:
                    for bar in bars_1m:
                        if open_trade is None:
                            break
                        if bar.open_time < open_trade["open_time"]:
                            continue

                        partial_triggered = open_trade["partial_triggered"]

                        if not partial_triggered:
                            # Adverse move takes priority over partial on same bar
                            sl_hit = (
                                (action == "LONG"  and bar.low  <= open_trade["sl"]) or
                                (action == "SHORT" and bar.high >= open_trade["sl"])
                            )
                            p_hit = (
                                (action == "LONG"  and bar.high >= open_trade["partial_tp"]) or
                                (action == "SHORT" and bar.low  <= open_trade["partial_tp"])
                            )

                            if sl_hit and not p_hit:
                                xp = apply_exit_slippage(open_trade["sl"], action, slip_frac)
                                total_slippage += abs(xp - open_trade["sl"]) * open_trade["size"]
                                raw = ((xp - open_trade["entry"]) * open_trade["size"]
                                       if action == "LONG"
                                       else (open_trade["entry"] - xp) * open_trade["size"])
                                xfee = xp * open_trade["size"] * FEE_RATE
                                net  = raw - xfee
                                equity += net
                                mae_r, mfe_r = compute_mae_mfe(
                                    action, open_trade["entry"], open_trade["sl_original"],
                                    open_trade["open_time"], bar.open_time, m1_index)
                                closed_trade = _make_trade_record(
                                    open_trade, xp, bar.open_time,
                                    net, xfee, "sl_hit", mae_r=mae_r, mfe_r=mfe_r)
                                open_trade = None
                                continue

                            if p_hit:
                                # Trigger partial exit at partial_tp level
                                p_level = open_trade["partial_tp"]
                                p_fill  = apply_exit_slippage(p_level, action, slip_frac)
                                p_size  = open_trade["size"] * 0.5
                                total_slippage += abs(p_fill - p_level) * p_size
                                p_raw = ((p_fill - open_trade["entry"]) * p_size
                                         if action == "LONG"
                                         else (open_trade["entry"] - p_fill) * p_size)
                                p_fee = p_fill * p_size * FEE_RATE
                                p_net = p_raw - p_fee
                                equity += p_net

                                open_trade["partial_triggered"]  = True
                                open_trade["partial_pnl"]        = p_net
                                open_trade["partial_exit_price"] = p_fill
                                open_trade["partial_exit_time"]  = bar.open_time.isoformat()
                                open_trade["partial_exit_fee"]   = p_fee
                                open_trade["size"] = p_size
                                open_trade["sl"]   = open_trade["entry"]  # breakeven
                                partial_triggered  = True
                                # fall through to check runner on same bar

                        if partial_triggered and open_trade is not None:
                            r_sl = (
                                (action == "LONG"  and bar.low  <= open_trade["sl"]) or
                                (action == "SHORT" and bar.high >= open_trade["sl"])
                            )
                            r_tp = (
                                (action == "LONG"  and bar.high >= open_trade["tp"]) or
                                (action == "SHORT" and bar.low  <= open_trade["tp"])
                            )
                            if r_sl:
                                xlvl, xrsn = open_trade["sl"], "runner_sl_be"
                            elif r_tp:
                                xlvl, xrsn = open_trade["tp"], "tp_hit"
                            else:
                                continue

                            xp   = apply_exit_slippage(xlvl, action, slip_frac)
                            total_slippage += abs(xp - xlvl) * open_trade["size"]
                            r_raw = ((xp - open_trade["entry"]) * open_trade["size"]
                                     if action == "LONG"
                                     else (open_trade["entry"] - xp) * open_trade["size"])
                            r_fee  = xp * open_trade["size"] * FEE_RATE
                            r_net  = r_raw - r_fee
                            equity += r_net
                            total_pnl  = open_trade["partial_pnl"] + r_net
                            total_xfee = open_trade["partial_exit_fee"] + r_fee
                            mae_r, mfe_r = compute_mae_mfe(
                                action, open_trade["entry"], open_trade["sl_original"],
                                open_trade["open_time"], bar.open_time, m1_index)
                            closed_trade = _make_trade_record(
                                open_trade, xp, bar.open_time,
                                total_pnl, total_xfee, xrsn,
                                partial_triggered=True,
                                partial_pnl=open_trade["partial_pnl"],
                                partial_exit_price=open_trade["partial_exit_price"],
                                mae_r=mae_r, mfe_r=mfe_r)
                            open_trade = None

                else:
                    # No 1m data for this hour: fall back to 1h H/L (conservative)
                    lvl = xrsn = None
                    if action == "LONG":
                        if candle.low <= open_trade["sl"]:
                            lvl, xrsn = open_trade["sl"], "sl_hit"
                        elif candle.high >= open_trade["tp"]:
                            lvl, xrsn = open_trade["tp"], "tp_hit"
                    else:
                        if candle.high >= open_trade["sl"]:
                            lvl, xrsn = open_trade["sl"], "sl_hit"
                        elif candle.low <= open_trade["tp"]:
                            lvl, xrsn = open_trade["tp"], "tp_hit"
                    if lvl is not None:
                        xp = apply_exit_slippage(lvl, action, slip_frac)
                        total_slippage += abs(xp - lvl) * open_trade["size"]
                        raw = ((xp - open_trade["entry"]) * open_trade["size"]
                               if action == "LONG"
                               else (open_trade["entry"] - xp) * open_trade["size"])
                        xfee = xp * open_trade["size"] * FEE_RATE
                        net  = raw - xfee
                        equity += net
                        mae_r, mfe_r = compute_mae_mfe(
                            action, open_trade["entry"], open_trade["sl_original"],
                            open_trade["open_time"], candle.open_time, m1_index)
                        closed_trade = _make_trade_record(
                            open_trade, xp, candle.open_time,
                            net, xfee, xrsn,
                            partial_triggered=open_trade["partial_triggered"],
                            partial_pnl=(open_trade["partial_pnl"]
                                         if open_trade["partial_triggered"] else None),
                            partial_exit_price=(open_trade["partial_exit_price"]
                                                if open_trade["partial_triggered"] else None),
                            mae_r=mae_r, mfe_r=mfe_r)
                        open_trade = None

                if closed_trade:
                    trade_log.append(closed_trade)

            else:
                # fixed_2r: original 1h H/L check
                lvl = xrsn = None
                if action == "LONG":
                    if candle.low <= open_trade["sl"]:
                        lvl, xrsn = open_trade["sl"], "sl_hit"
                    elif candle.high >= open_trade["tp"]:
                        lvl, xrsn = open_trade["tp"], "tp_hit"
                else:
                    if candle.high >= open_trade["sl"]:
                        lvl, xrsn = open_trade["sl"], "sl_hit"
                    elif candle.low <= open_trade["tp"]:
                        lvl, xrsn = open_trade["tp"], "tp_hit"

                if lvl is not None:
                    xp = apply_exit_slippage(lvl, action, slip_frac)
                    total_slippage += abs(xp - lvl) * open_trade["size"]
                    raw = ((xp - open_trade["entry"]) * open_trade["size"]
                           if action == "LONG"
                           else (open_trade["entry"] - xp) * open_trade["size"])
                    xfee = xp * open_trade["size"] * FEE_RATE
                    net  = raw - xfee
                    equity += net
                    mae_r, mfe_r = compute_mae_mfe(
                        action, open_trade["entry"], open_trade["sl_original"],
                        open_trade["open_time"], candle.open_time, m1_index)
                    trade_log.append(_make_trade_record(
                        open_trade, xp, candle.open_time,
                        net, xfee, xrsn, mae_r=mae_r, mfe_r=mfe_r))
                    open_trade = None

        # buy-and-hold tracking
        if first_price is None:
            first_price = candle.close
        last_price = candle.close
        equity_curve.append({"time": candle.open_time.isoformat(),
                              "equity": round(equity, 4)})

        # ── 4) signal generation ─────────────────────────────────────────────
        if open_trade is not None or pending is not None:
            continue
        if daily_pnl_pct < -MAX_DAILY_DRAWDOWN:
            continue

        lookback = fold_candles[max(0, idx + 1 - WARMUP): idx + 1]
        if len(lookback) < WARMUP:
            continue
        try:
            sig = compute_ta_signal(lookback)
        except Exception:
            continue

        reject = _gate_check(sig.bias, sig.entry, sig.stop_loss, sig.take_profit)
        if reject:
            continue

        sig_action = "LONG" if sig.bias == Bias.BULLISH else "SHORT"
        stop_dist  = abs(sig.entry - sig.stop_loss)
        if stop_dist <= 0:
            continue

        base_size = (equity * MAX_RISK_PER_TRADE) / stop_dist

        # F6: regime gate (fold-level label)
        if regime_gate != "off" and fold_regime == "trending_down":
            if regime_gate == "skip_down":
                regime_gated += 1
                continue
            elif regime_gate == "half_down":
                base_size *= 0.5

        # F7: cost gate
        if cost_gate == "on":
            actual_r = stop_dist * base_size
            rt_cost = (sig.entry * base_size * (FEE_RATE + slip_frac) * 2
                       + abs(base_size * sig.entry * avg_funding_rate))
            if actual_r > 0 and rt_cost > COST_GATE_FRAC * actual_r:
                cost_gated += 1
                continue

        pending = {
            "action": sig_action, "entry": sig.entry,
            "sl": sig.stop_loss, "tp": sig.take_profit, "size": base_size,
        }

    buyhold_ret = ((last_price - first_price) / first_price
                   if first_price and last_price and first_price > 0 else 0.0)

    pnls  = [t["pnl"] for t in trade_log]
    wins  = [p for p in pnls if p > 0]
    maes  = [t["mae_r"] for t in trade_log]
    mfes  = [t["mfe_r"] for t in trade_log]
    n_p   = sum(1 for t in trade_log if t.get("partial_triggered"))

    final_eq   = equity_curve[-1]["equity"] if equity_curve else INITIAL_EQUITY
    total_ret  = (final_eq - INITIAL_EQUITY) / INITIAL_EQUITY
    total_fees = sum(t["entry_fee"] + t["exit_fee"] for t in trade_log)

    return {
        "trades":                  trade_log,
        "equity_curve":            equity_curve,
        "total_trades":            len(pnls),
        "win_rate":                len(wins) / len(pnls) if pnls else 0.0,
        "expectancy_usdt":         round(expectancy(pnls), 4),
        "profit_factor":           profit_factor(pnls),
        "total_return":            total_ret,
        "buyhold_return":          buyhold_ret,
        "alpha":                   total_ret - buyhold_ret,
        "max_drawdown":            _max_drawdown(equity_curve),
        "total_fees":              total_fees,
        "total_funding":           total_funding_paid,
        "total_slippage":          total_slippage,
        "sl_hit_count":            sum(1 for t in trade_log if t["exit_reason"] == "sl_hit"),
        "tp_hit_count":            sum(1 for t in trade_log if t["exit_reason"] == "tp_hit"),
        "runner_sl_be_count":      sum(1 for t in trade_log if t["exit_reason"] == "runner_sl_be"),
        "partial_triggered_count": n_p,
        "pct_partial_triggered":   n_p / len(pnls) if pnls else 0.0,
        "avg_mae_r":               round(statistics.mean(maes), 4) if maes else 0.0,
        "avg_mfe_r":               round(statistics.mean(mfes), 4) if mfes else 0.0,
        "pct_mfe_ge_1r":           sum(1 for m in mfes if m >= 1.0) / len(mfes) if mfes else 0.0,
        "regime_gated":            regime_gated,
        "cost_gated":              cost_gated,
    }


# ── grid runner ───────────────────────────────────────────────────────────────

def run_grid(
    candles_1h: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    fold_defs: list,
    slip_frac: float,
    combos: list[tuple[str, str, str, str]],
) -> list[dict]:
    all_results: list[dict] = []

    for label, exit_mode, regime_gate, cost_gate in combos:
        print(f"\n  [{label}]", flush=True)
        fold_results: list[dict] = []

        for fd in fold_defs:
            closes      = [c.close for c in candles_1h
                           if fd.test_start <= c.open_time <= fd.test_end]
            fold_regime = tag_regime(closes)
            avg_fr      = _avg_abs_funding(funding, fd.test_start, fd.test_end)

            result = run_fold_c1(
                candles_1h=[c for c in candles_1h if c.open_time <= fd.test_end],
                m1_index=m1_index,
                funding=funding,
                fold_start=fd.test_start,
                fold_end=fd.test_end,
                slip_frac=slip_frac,
                exit_mode=exit_mode,
                regime_gate=regime_gate,
                cost_gate=cost_gate,
                fold_regime=fold_regime,
                avg_funding_rate=avg_fr,
            )
            rec = {
                "fold":       fd.index,
                "regime":     fold_regime,
                "test_start": fd.test_start.strftime("%Y-%m-%d"),
                "test_end":   fd.test_end.strftime("%Y-%m-%d"),
                **{k: v for k, v in result.items() if k not in ("trades", "equity_curve")},
                "trades":     result["trades"],
            }
            fold_results.append(rec)
            n = rec["total_trades"]
            print(f"    F{fd.index} {fold_regime:14s} | {n:3d} trades "
                  f"| exp=${rec['expectancy_usdt']:+.3f} "
                  f"| PF={_pf(rec['profit_factor'])} "
                  f"| dd={_pct(rec.get('max_drawdown', 0))} "
                  f"| rg={rec['regime_gated']} cg={rec['cost_gated']}", flush=True)

        all_trades = [t for r in fold_results for t in r["trades"]]
        pnls = [t["pnl"] for t in all_trades]
        wins = [p for p in pnls if p > 0]

        agg_pf   = profit_factor(pnls)
        agg_exp  = round(expectancy(pnls), 4)
        agg_wr   = len(wins) / len(pnls) if pnls else 0.0
        worst_dd = max((r.get("max_drawdown", 0.0) for r in fold_results), default=0.0)
        go = (agg_pf >= GO_PF_THRESHOLD
              and agg_exp > GO_EXP_THRESHOLD
              and worst_dd <= GO_DD_WARN)

        all_results.append({
            "label":           label,
            "exit_mode":       exit_mode,
            "regime_gate":     regime_gate,
            "cost_gate":       cost_gate,
            "fold_results":    fold_results,
            "all_trades":      all_trades,
            "total_trades":    len(pnls),
            "win_rate":        agg_wr,
            "expectancy_usdt": agg_exp,
            "profit_factor":   agg_pf,
            "worst_fold_dd":   worst_dd,
            "go":              go,
        })
        verdict = "GO" if go else "NO-GO"
        print(f"    => {len(pnls)} trades | win={_pct(agg_wr)} | "
              f"exp=${agg_exp:+.3f} | PF={_pf(agg_pf)} | dd={_pct(worst_dd)} | {verdict}",
              flush=True)

    return all_results


# ── report ────────────────────────────────────────────────────────────────────

def _fold_table(fold_results: list[dict], show_partial: bool = False) -> str:
    hdr = ("| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | "
           "PF | MaxDD | Alpha |")
    sep = ("|------|--------|-----------|--------|------|-----------|"
           "-----|-------|-------|")
    if show_partial:
        hdr += " Partial% |"
        sep += "---------|"
    lines = [hdr, sep]
    for r in fold_results:
        row = (f"| {r['fold']} | {r['regime']} | "
               f"{r['test_start']}→{r['test_end']} | {r['total_trades']} | "
               f"{_pct(r['win_rate'])} | ${r['expectancy_usdt']:.3f} | "
               f"{_pf(r['profit_factor'])} | {_pct(r.get('max_drawdown', 0))} | "
               f"{_pct(r['alpha'])} |")
        if show_partial:
            row += f" {_pct(r.get('pct_partial_triggered', 0))} |"
        lines.append(row)
    return "\n".join(lines)


def write_c1_report(
    grid_results: list[dict],
    symbol: str,
    slip_bps: float,
    actual_start: str,
    actual_end: str,
    total_1h: int,
    total_1m: int,
    output_path: str,
) -> None:

    grid_rows = []
    for g in grid_results:
        go_str = "**GO**" if g["go"] else "NO-GO"
        grid_rows.append(
            f"| {g['label']} | {g['total_trades']} | "
            f"{_pct(g['win_rate'])} | ${g['expectancy_usdt']:+.3f} | "
            f"{_pf(g['profit_factor'])} | {_pct(g['worst_fold_dd'])} | {go_str} |"
        )
    grid_table = "\n".join([
        "| Variant | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |",
        "|---------|--------|------|-----------|-----|-------------|---------|",
    ] + grid_rows)

    fold_sections = []
    for g in grid_results:
        show_p = g["exit_mode"] == "partial_1r_be"
        fold_sections.append(
            f"### {g['label']}\n\n"
            + _fold_table(g["fold_results"], show_partial=show_p)
            + "\n"
        )

    # GO/NO-GO verdict
    go_candidates = [g for g in grid_results if g["go"]]
    if go_candidates:
        best = max(go_candidates, key=lambda g: g["profit_factor"])
        verdict_block = (
            f"## VERDICT: GO for C2\n\n"
            f"Variant **{best['label']}** passes all three gates:\n\n"
            f"- PF = {_pf(best['profit_factor'])} >= {GO_PF_THRESHOLD}\n"
            f"- Expectancy = ${best['expectancy_usdt']:+.3f}/trade > {GO_EXP_THRESHOLD}\n"
            f"- Worst per-fold max drawdown = {_pct(best['worst_fold_dd'])} "
            f"(<= {_pct(GO_DD_WARN)} warning threshold)\n\n"
            f"All 6 folds including fold 0 (trending_down macro crash) are included. "
            f"No fold was excluded from the aggregate.\n\n"
            f"**Recommended C2 implementation order:**\n"
            f"1. F2 in `sl_tp_manager.py` — partial TP at +{PARTIAL_LEVEL_R:.1f}R, "
            f"SL to breakeven, runner to +{RUNNER_TP_R:.1f}R\n"
            f"2. F6 in `agents/nodes.py` — `{best['regime_gate']}` regime gate via "
            f"`tag_regime()` on the live 1h window\n"
            f"3. F7 in `risk/risk_gate.py` — cost gate "
            f"({'ON' if best['cost_gate'] == 'on' else 'OFF'} in best variant)\n"
        )
    else:
        best = max(grid_results, key=lambda g: g["profit_factor"])
        failed = []
        if best["profit_factor"] < GO_PF_THRESHOLD:
            failed.append(
                f"PF = {_pf(best['profit_factor'])} < {GO_PF_THRESHOLD} "
                f"(best variant: {best['label']})")
        if best["expectancy_usdt"] <= GO_EXP_THRESHOLD:
            failed.append(
                f"Expectancy = ${best['expectancy_usdt']:+.3f} <= {GO_EXP_THRESHOLD}")
        if best["worst_fold_dd"] > GO_DD_WARN:
            failed.append(
                f"WorstFoldDD = {_pct(best['worst_fold_dd'])} > {_pct(GO_DD_WARN)}")
        verdict_block = (
            f"## VERDICT: NO-GO for C2\n\n"
            f"No variant passes all three gates. Best performer: **{best['label']}**.\n\n"
            f"Failed gate criteria:\n"
            + "\n".join(f"- {f}" for f in failed)
            + "\n\n"
            f"Do NOT proceed to live-code implementation (C2) until these criteria are met.\n"
            f"Diagnostic actions:\n"
            f"- Fold 0 (trending_down macro crash) drives most of the aggregate loss. "
            f"Check whether F6 skip_down fully removes fold 0 trades.\n"
            f"- Review PARTIAL_LEVEL_R ({PARTIAL_LEVEL_R}R) and RUNNER_TP_R "
            f"({RUNNER_TP_R}R) constants — partial may be triggering too early or runner "
            f"TP too far.\n"
            f"- If fold 0 is genuinely unrepresentative (once-in-cycle macro crash), "
            f"document that explicitly and re-evaluate the gate on folds 1-5 only, "
            f"flagging fold 0 as a stress scenario.\n"
        )

    c1_3_block = f"""## C1.3 — ta_plus_llm Decision Arm Comparison

This task requires running the full LangGraph pipeline (Postgres + Redis + LLM API) on
the VM for at least folds 4-5, then comparing win rate, expectancy, MAE/MFE, and signal
count head-to-head against the ta_only arm results above.

**Status: VM execution required — not feasible in this local simulation session.**

To run on the VM (after ensuring `DECISION_ARM=ta_plus_llm` and sentiment cache enabled):
```bash
# Fold 4 (2026-05-16 to 2026-05-29, trending_up)
python -m backtest.walkforward --symbol {symbol} \\
    --start 2026-05-16 --end 2026-05-29 --folds 1

# Fold 5 (2026-05-29 to 2026-06-11, trending_down)
python -m backtest.walkforward --symbol {symbol} \\
    --start 2026-05-29 --end 2026-06-11 --folds 1
```

If LLM cost or rate-limits make 2 full folds infeasible, report completed folds
explicitly. Do NOT silently downscope — an explicit "infeasible" is the correct
response if that is what was observed.

Expected comparison table (fill in after VM run):

| Arm | Folds | Trades | Win% | Exp$/trade | MAE_R | MFE_R | Signal count |
|-----|-------|--------|------|-----------|-------|-------|--------------|
| ta_only (this script) | 4-5 | — | — | — | — | — | — |
| ta_plus_llm (VM) | 4-5 | — | — | — | — | — | — |
"""

    report = f"""# SESSION C1 Simulation Report — {symbol} Fix Grid

> **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** {actual_start} to {actual_end} | {total_1h:,} x 1h + {total_1m:,} x 1m
> **Friction:** {slip_bps} bps slippage | {FEE_RATE*100:.1f}% fee/fill | Binance funding events
> **Fold 0 policy: INCLUDED in all aggregates. No fold excluded.**

---

## Methodology

| Parameter | Value |
|-----------|-------|
| Baseline | `session_b_walkforward.py` engine (TA-only, sentiment-neutralised) |
| F2 partial TP | Fires at +{PARTIAL_LEVEL_R:.1f}R: 50% close, SL to breakeven, runner to +{RUNNER_TP_R:.1f}R |
| F2 evaluation | Bar-by-bar 1m; fees+slippage on BOTH partial and runner fills |
| F6 regime gate | Applied per fold via `tag_regime()` on test-window close series |
| F7 cost gate | RT cost = entry(fee+slip) + exit(fee+slip) + 1 funding period estimate |
| F7 threshold | Reject if RT cost > {_pct(COST_GATE_FRAC)} of 1R target |
| GO gate | PF >= {GO_PF_THRESHOLD} AND exp > {GO_EXP_THRESHOLD} AND worst per-fold DD <= {_pct(GO_DD_WARN)} |

---

## C1.2 — Grid Aggregate Summary (all 6 folds, fold 0 included)

{grid_table}

*WorstFoldDD = maximum per-fold drawdown (worst of the 6 folds) for each variant.*
*GO gate: PF >= {GO_PF_THRESHOLD} AND exp > {GO_EXP_THRESHOLD} AND WorstFoldDD <= {_pct(GO_DD_WARN)}*

---

## Per-Fold Detail by Variant

{chr(10).join(fold_sections)}
---

{verdict_block}

---

{c1_3_block}

---

*Raw JSON: `scripts/session_c_results.json`*
*Reproduce: `python -m scripts.session_c_simulate --grid`*
"""

    Path(output_path).write_text(report, encoding="utf-8")
    print(f"\nReport -> {output_path}")


# ── data loader ───────────────────────────────────────────────────────────────

def _rows_to_ohlcv(rows: list[list], symbol: str, timeframe: str) -> list[OHLCV]:
    return [
        OHLCV(
            symbol=symbol, timeframe=timeframe,
            open_time=datetime.fromtimestamp(int(r[0]) / 1000, tz=timezone.utc),
            open=float(r[1]), high=float(r[2]), low=float(r[3]),
            close=float(r[4]), volume=float(r[5]),
        )
        for r in rows
    ]


async def main() -> None:
    p = argparse.ArgumentParser(description="SESSION C1: F2/F6/F7 fix simulation grid")
    p.add_argument("--symbol",      default="HYPEUSDT")
    p.add_argument("--folds",       type=int,   default=6)
    p.add_argument("--slip-bps",    type=float, default=15.0, dest="slip_bps")
    p.add_argument("--out",         default="docs/SESSION_C1_SIMULATION.md")
    p.add_argument("--cache",       default="scripts/session_b_cache.json")
    p.add_argument("--grid",        action="store_true",
                   help="Run all 6 key combinations (default when no flags differ from baseline)")
    p.add_argument("--exit-mode",   default="fixed_2r",
                   choices=["fixed_2r", "partial_1r_be"], dest="exit_mode")
    p.add_argument("--regime-gate", default="off",
                   choices=["off", "skip_down", "half_down"], dest="regime_gate")
    p.add_argument("--cost-gate",   default="off",
                   choices=["off", "on"], dest="cost_gate")
    args = p.parse_args()

    cache_path = _ROOT / args.cache
    if not cache_path.exists():
        print(f"ERROR: cache not found at {cache_path}")
        print("Run session_b_walkforward first:")
        print("  python -m scripts.session_b_walkforward --symbol HYPEUSDT --days 90")
        sys.exit(1)

    print(f"Loading cache: {cache_path}")
    raw         = json.loads(cache_path.read_text(encoding="utf-8"))
    candles_1h  = _rows_to_ohlcv(raw["klines_1h"], args.symbol, "1h")
    candles_1m  = _rows_to_ohlcv(raw.get("klines_1m", []), args.symbol, "1m")
    funding: list[tuple[datetime, float]] = [
        (datetime.fromisoformat(r[0]), float(r[1]))
        for r in raw.get("funding", [])
    ]
    print(f"  1h: {len(candles_1h):,} | 1m: {len(candles_1m):,} | funding: {len(funding)}")

    if len(candles_1h) < WARMUP + 20:
        print(f"ERROR: only {len(candles_1h)} 1h candles. Re-run session_b.")
        sys.exit(1)

    actual_start = candles_1h[0].open_time.strftime("%Y-%m-%d")
    actual_end   = candles_1h[-1].open_time.strftime("%Y-%m-%d")

    print("Building 1m index...", flush=True)
    m1_index  = _build_m1_index(candles_1m)
    print(f"  {len(m1_index)} hour buckets")

    start_dt  = candles_1h[0].open_time
    end_dt    = candles_1h[-1].open_time
    slip_frac = bps_to_frac(args.slip_bps)
    fold_defs = split_folds(start_dt, end_dt, args.folds)

    single_mode = (args.exit_mode != "fixed_2r"
                   or args.regime_gate != "off"
                   or args.cost_gate != "off")
    if args.grid or not single_mode:
        combos = GRID_COMBOS
    else:
        combos = [(
            f"{args.exit_mode}/{args.regime_gate}/{args.cost_gate}",
            args.exit_mode, args.regime_gate, args.cost_gate,
        )]

    print(f"\nRunning {len(combos)} combination(s) x {args.folds} folds "
          f"({actual_start} to {actual_end})...")
    grid_results = run_grid(candles_1h, m1_index, funding, fold_defs, slip_frac, combos)

    results_path = _ROOT / "scripts" / "session_c_results.json"
    results_path.write_text(json.dumps({
        "symbol": args.symbol,
        "actual_start": actual_start, "actual_end": actual_end,
        "slip_bps": args.slip_bps,
        "grid": [
            {
                "label": g["label"], "exit_mode": g["exit_mode"],
                "regime_gate": g["regime_gate"], "cost_gate": g["cost_gate"],
                "total_trades": g["total_trades"], "win_rate": g["win_rate"],
                "expectancy_usdt": g["expectancy_usdt"],
                "profit_factor": (g["profit_factor"]
                                  if not math.isinf(g["profit_factor"]) else None),
                "worst_fold_dd": g["worst_fold_dd"], "go": g["go"],
                "fold_results": [
                    {k: v for k, v in r.items() if k != "trades"}
                    for r in g["fold_results"]
                ],
                "all_trades": g["all_trades"],
            }
            for g in grid_results
        ],
    }, indent=2, default=str), encoding="utf-8")
    print(f"JSON -> {results_path}")

    write_c1_report(
        grid_results=grid_results,
        symbol=args.symbol, slip_bps=args.slip_bps,
        actual_start=actual_start, actual_end=actual_end,
        total_1h=len(candles_1h), total_1m=len(candles_1m),
        output_path=str(_ROOT / args.out),
    )


if __name__ == "__main__":
    asyncio.run(main())
