#!/usr/bin/env python3
"""
SESSION C1b — Pre-registered re-simulation on 180d / 12-fold expanding-window OOS.

Variants (pre-registered; run exactly once):
  V0  baseline: fixed TA TP, no gates (control)
  V1  F2': partial 50% at +1R, SL to breakeven, runner to ORIGINAL TA signal TP
  V2  V1 + F6(half_down): halve size in trending_down folds
  V3  V2 + F7(50%): reject if RT cost > 50% of 1R; log gated count

Anti-overfitting: no re-tuning after results. If verdict is NO-GO, session ends NO-GO.

Report sections:
  1. Grid aggregate (all 12 folds)
  2. Grid aggregate (first 6 folds = unseen window, pre-session-B data)
  3. Per-fold detail per variant
  4. Runner hold rate table
  5. Bonus trade analysis
  6. C1b.2 ta_plus_llm comparison
  7. Verdict

Run from project root:
    python -m scripts.session_c1b_simulate
    python -m scripts.session_c1b_simulate --days 180 --folds 12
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

try:
    import httpx
    _HAS_HTTPX = True
except ImportError:
    _HAS_HTTPX = False

# ── constants ─────────────────────────────────────────────────────────────────
FEE_RATE           = 0.001
INITIAL_EQUITY     = 1000.0
MAX_RISK_PER_TRADE = 0.01
MIN_RR             = 2.0
MAX_DAILY_DRAWDOWN = 0.05
WARMUP             = 210
PARTIAL_LEVEL_R    = 1.0   # partial fires at +1R (unchanged from C1)

GO_PF_THRESHOLD  = 1.30
GO_EXP_THRESHOLD = 0.0
GO_DD_WARN       = 0.25

FAPI = "https://fapi.binance.com/fapi/v1"

# ── pre-registered variants ───────────────────────────────────────────────────
# (label, exit_mode, regime_gate, cost_gate_on, runner_tp_mode, cost_gate_frac)
# runner_tp_mode "orig" → runner TP = original TA signal TP (V1 fix)
# runner_tp_mode "fixed" → runner TP = entry + 2.1R (C1 legacy, not used here)
# cost_gate_frac 0.50 → reject if RT cost > 50% of 1R (V3 fix from C1's 25%)
C1B_VARIANTS: list[tuple[str, str, str, bool, str, float]] = [
    ("V0-baseline",    "fixed_2r",      "off",       False, "fixed", 0.50),
    ("V1-F2prime",     "partial_1r_be", "off",       False, "orig",  0.50),
    ("V2-V1+F6half",   "partial_1r_be", "half_down", False, "orig",  0.50),
    ("V3-V2+F7-50pct", "partial_1r_be", "half_down", True,  "orig",  0.50),
]
RUNNER_TP_R = 2.1  # legacy constant; used only by runner_tp_mode="fixed"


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
        "regime_gated": 0, "cost_gated": 0, "signals_evaluated": 0,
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
        "is_bonus_trade":    False,  # populated by tag_bonus_trades()
    }
    if partial_triggered and partial_pnl is not None:
        rec["partial_pnl"] = round(partial_pnl, 6)
    if partial_triggered and partial_exit_price is not None:
        rec["partial_exit_price"] = round(partial_exit_price, 6)
    return rec


# ── fold engine ───────────────────────────────────────────────────────────────

def run_fold_c1b(
    candles_1h: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    fold_start: datetime,
    fold_end: datetime,
    slip_frac: float,
    exit_mode: str,       # "fixed_2r" | "partial_1r_be"
    regime_gate: str,     # "off" | "skip_down" | "half_down"
    cost_gate_on: bool,
    fold_regime: str,
    avg_funding_rate: float,
    runner_tp_mode: str,  # "orig" | "fixed"
    cost_gate_frac: float,
) -> dict:
    """
    Run one OOS fold.

    V1 change from C1: runner_tp_mode="orig" sets runner TP = tp_orig (original TA TP),
    not fill + 2.1 * r_unit. This removes the C1 2.1R cap that was below most TA TPs.

    F7 change from C1: cost_gate_frac=0.50 (50%), up from 25%. Logs signals_evaluated.

    F6: applied fold-level, consistent with session_b/C1 tagging.
    """
    fold_candles = [c for c in candles_1h if c.open_time <= fold_end]
    if len(fold_candles) < WARMUP + 5:
        return _empty_result()

    funding_sorted       = sorted(funding, key=lambda x: x[0])
    equity               = INITIAL_EQUITY
    equity_curve: list[dict]  = []
    trade_log: list[dict]     = []
    open_trade: Optional[dict] = None
    pending:    Optional[dict] = None
    day_start_equity      = INITIAL_EQUITY
    current_day           = None
    last_funding_time: Optional[datetime] = None
    first_price: Optional[float] = None
    last_price:  Optional[float] = None
    total_slippage       = 0.0
    total_funding_paid   = 0.0
    regime_gated         = 0
    cost_gated           = 0
    signals_evaluated    = 0

    oos_start_idx = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )

    for idx in range(oos_start_idx, len(fold_candles)):
        candle = fold_candles[idx]

        # ── daily circuit-breaker tracking ───────────────────────────────────
        d = candle.open_time.date()
        if current_day is None or d != current_day:
            current_day      = d
            day_start_equity = equity
        daily_pnl_pct = ((equity - day_start_equity) / day_start_equity
                         if day_start_equity > 0 else 0.0)

        # ── 1) fill pending at this bar's open ──────────────────────────────
        if pending and open_trade is None:
            sig     = pending
            pending = None
            fill    = apply_entry_slippage(candle.open, sig["action"], slip_frac)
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
                partial_tp      = fill + PARTIAL_LEVEL_R * r_unit
                runner_tp_fixed = fill + RUNNER_TP_R * r_unit
            else:
                partial_tp      = fill - PARTIAL_LEVEL_R * r_unit
                runner_tp_fixed = fill - RUNNER_TP_R * r_unit

            # C1b key change: runner_tp_mode="orig" → runner goes to original TA TP
            if exit_mode == "partial_1r_be":
                effective_tp = tp_orig if runner_tp_mode == "orig" else runner_tp_fixed
            else:
                effective_tp = tp_orig  # fixed_2r always targets TA TP

            entry_fee = fill * sig["size"] * FEE_RATE
            equity -= entry_fee

            open_trade = {
                "action":             sig["action"],
                "entry":              fill,
                "sl":                 sl_abs,
                "sl_original":        sl_abs,
                "tp":                 effective_tp,
                "tp_original":        tp_orig,
                "partial_tp":         partial_tp,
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

        # ── 3) SL/TP check ────────────────────────────────────────────────────
        if open_trade:
            action = open_trade["action"]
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

                            xp = apply_exit_slippage(xlvl, action, slip_frac)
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
                    # No 1m data — fall back to 1h H/L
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
                # fixed_2r: 1h H/L check against tp_orig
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
        signals_evaluated += 1

        # F6: fold-level regime gate
        if regime_gate != "off" and fold_regime == "trending_down":
            if regime_gate == "skip_down":
                regime_gated    += 1
                signals_evaluated -= 1  # gated before F7; exclude from F7 denominator
                continue
            elif regime_gate == "half_down":
                base_size *= 0.5

        # F7: cost gate
        if cost_gate_on:
            actual_r = stop_dist * base_size
            rt_cost  = (sig.entry * base_size * (FEE_RATE + slip_frac) * 2
                        + abs(base_size * sig.entry * avg_funding_rate))
            if actual_r > 0 and rt_cost > cost_gate_frac * actual_r:
                cost_gated += 1
                continue

        pending = {
            "action": sig_action, "entry": sig.entry,
            "sl": sig.stop_loss, "tp": sig.take_profit, "size": base_size,
        }

    buyhold_ret = ((last_price - first_price) / first_price
                   if first_price and last_price and first_price > 0 else 0.0)

    pnls = [t["pnl"] for t in trade_log]
    wins = [p for p in pnls if p > 0]
    maes = [t["mae_r"] for t in trade_log]
    mfes = [t["mfe_r"] for t in trade_log]
    n_p  = sum(1 for t in trade_log if t.get("partial_triggered"))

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
        "signals_evaluated":       signals_evaluated,
    }


# ── statistics helpers ────────────────────────────────────────────────────────

def compute_runner_stats(fold_results: list[dict]) -> dict:
    """Runner hold rate: % of partial-triggered trades that reached the TA TP."""
    all_trades     = [t for f in fold_results for t in f["trades"]]
    partial_trades = [t for t in all_trades if t.get("partial_triggered")]
    if not partial_trades:
        return {
            "runner_hold_rate": 0.0, "runner_tp_count": 0,
            "runner_be_count": 0, "partial_total": 0,
        }
    runner_tp = sum(1 for t in partial_trades if t["exit_reason"] == "tp_hit")
    runner_be = sum(1 for t in partial_trades if t["exit_reason"] == "runner_sl_be")
    return {
        "runner_hold_rate": runner_tp / len(partial_trades),
        "runner_tp_count":  runner_tp,
        "runner_be_count":  runner_be,
        "partial_total":    len(partial_trades),
    }


def tag_bonus_trades(
    variant_folds: list[dict],
    v0_folds: list[dict],
) -> None:
    """
    Mark each trade in variant as a 'bonus trade' if it opens during a period
    when the V0 (baseline) run would still have had an open position.

    A trade in V1/V2/V3 is 'bonus' if it was only possible because an earlier
    partial exit freed the slot sooner than V0's full exit would have.
    """
    for vfold, v0fold in zip(variant_folds, v0_folds):
        v0_intervals: list[tuple[datetime, datetime]] = []
        for t in v0fold["trades"]:
            try:
                v0_open  = datetime.fromisoformat(t["open_time"])
                v0_close = datetime.fromisoformat(t["exit_time"])
                v0_intervals.append((v0_open, v0_close))
            except (KeyError, ValueError):
                continue

        for trade in vfold["trades"]:
            try:
                open_ts = datetime.fromisoformat(trade["open_time"])
            except (KeyError, ValueError):
                continue
            trade["is_bonus_trade"] = any(
                v0_open <= open_ts < v0_close
                for v0_open, v0_close in v0_intervals
            )


def compute_bonus_stats(fold_results: list[dict]) -> dict:
    """Separate expectancy for bonus vs sequential trades."""
    bonus_pnls = [t["pnl"] for f in fold_results for t in f["trades"]
                  if t.get("is_bonus_trade")]
    seq_pnls   = [t["pnl"] for f in fold_results for t in f["trades"]
                  if not t.get("is_bonus_trade")]
    return {
        "bonus_count":           len(bonus_pnls),
        "bonus_expectancy":      (round(statistics.mean(bonus_pnls), 4)
                                  if bonus_pnls else 0.0),
        "bonus_pf":              profit_factor(bonus_pnls) if bonus_pnls else 0.0,
        "sequential_count":      len(seq_pnls),
        "sequential_expectancy": (round(statistics.mean(seq_pnls), 4)
                                  if seq_pnls else 0.0),
        "sequential_pf":         profit_factor(seq_pnls) if seq_pnls else 0.0,
    }


def _agg_stats(fold_results: list[dict]) -> dict:
    all_trades = [t for f in fold_results for t in f["trades"]]
    pnls  = [t["pnl"] for t in all_trades]
    wins  = [p for p in pnls if p > 0]
    worst_dd = max((f.get("max_drawdown", 0.0) for f in fold_results), default=0.0)
    return {
        "total_trades":    len(pnls),
        "win_rate":        len(wins) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor":   profit_factor(pnls),
        "worst_fold_dd":   worst_dd,
    }


# ── grid runner ───────────────────────────────────────────────────────────────

def run_grid_c1b(
    candles_1h: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    fold_defs: list,
    slip_frac: float,
    first_n_folds: int = 6,
) -> list[dict]:
    """
    Run 4 pre-registered C1b variants.

    Step 1: run V0 once to obtain baseline trade intervals per fold (for bonus tagging).
    Step 2: run all 4 variants.
    Step 3: tag bonus trades in V1/V2/V3.
    Step 4: compute runner hold rate and bonus stats.
    """
    # Step 1: V0 pre-run for bonus trade interval collection
    label0, em0, rg0, cg0, rt0, cf0 = C1B_VARIANTS[0]
    v0_fold_results: list[dict] = []
    print(f"\n  [{label0}] (pre-run for bonus tagging)", flush=True)
    for fd in fold_defs:
        closes      = [c.close for c in candles_1h
                       if fd.test_start <= c.open_time <= fd.test_end]
        fold_regime = tag_regime(closes)
        avg_fr      = _avg_abs_funding(funding, fd.test_start, fd.test_end)
        result = run_fold_c1b(
            candles_1h=[c for c in candles_1h if c.open_time <= fd.test_end],
            m1_index=m1_index, funding=funding,
            fold_start=fd.test_start, fold_end=fd.test_end,
            slip_frac=slip_frac, exit_mode=em0, regime_gate=rg0,
            cost_gate_on=cg0, fold_regime=fold_regime,
            avg_funding_rate=avg_fr, runner_tp_mode=rt0, cost_gate_frac=cf0,
        )
        v0_fold_results.append({
            "fold": fd.index, "regime": fold_regime,
            "test_start": fd.test_start.strftime("%Y-%m-%d"),
            "test_end":   fd.test_end.strftime("%Y-%m-%d"),
            **{k: v for k, v in result.items() if k != "trades"},
            "trades": result["trades"],
        })

    # Step 2: run all 4 variants (V0 is re-run for its own aggregate stats)
    all_results: list[dict] = []

    for label, exit_mode, regime_gate, cost_gate_on, runner_tp_mode, cost_gate_frac \
            in C1B_VARIANTS:
        print(f"\n  [{label}]", flush=True)
        fold_results: list[dict] = []

        for fd in fold_defs:
            closes      = [c.close for c in candles_1h
                           if fd.test_start <= c.open_time <= fd.test_end]
            fold_regime = tag_regime(closes)
            avg_fr      = _avg_abs_funding(funding, fd.test_start, fd.test_end)
            result = run_fold_c1b(
                candles_1h=[c for c in candles_1h if c.open_time <= fd.test_end],
                m1_index=m1_index, funding=funding,
                fold_start=fd.test_start, fold_end=fd.test_end,
                slip_frac=slip_frac, exit_mode=exit_mode, regime_gate=regime_gate,
                cost_gate_on=cost_gate_on, fold_regime=fold_regime,
                avg_funding_rate=avg_fr, runner_tp_mode=runner_tp_mode,
                cost_gate_frac=cost_gate_frac,
            )
            rec = {
                "fold": fd.index, "regime": fold_regime,
                "test_start": fd.test_start.strftime("%Y-%m-%d"),
                "test_end":   fd.test_end.strftime("%Y-%m-%d"),
                **{k: v for k, v in result.items() if k != "trades"},
                "trades": result["trades"],
            }
            fold_results.append(rec)
            n   = rec["total_trades"]
            cg  = rec["cost_gated"]
            se  = rec["signals_evaluated"]
            cg_pct = f"{cg/se*100:.0f}%" if se > 0 else "N/A"
            print(
                f"    F{fd.index} {fold_regime:14s} | {n:3d} trades "
                f"| exp=${rec['expectancy_usdt']:+.3f} "
                f"| PF={_pf(rec['profit_factor'])} "
                f"| dd={_pct(rec.get('max_drawdown', 0))} "
                f"| rg={rec['regime_gated']} cg={cg}({cg_pct}/{se}sig)",
                flush=True,
            )

        # Step 3: tag bonus trades (V1/V2/V3 only)
        if exit_mode != "fixed_2r":
            tag_bonus_trades(fold_results, v0_fold_results)

        # Step 4: compute aggregates and statistics
        first6      = [f for f in fold_results if f["fold"] < first_n_folds]
        agg         = _agg_stats(fold_results)
        agg_first6  = _agg_stats(first6)
        runner_stats = (compute_runner_stats(fold_results)
                        if exit_mode == "partial_1r_be" else None)
        bonus_stats  = (compute_bonus_stats(fold_results)
                        if exit_mode == "partial_1r_be" else None)

        go_all    = (agg["profit_factor"]      >= GO_PF_THRESHOLD
                     and agg["expectancy_usdt"]      > GO_EXP_THRESHOLD
                     and agg["worst_fold_dd"]        <= GO_DD_WARN)
        go_first6 = (agg_first6["profit_factor"]  >= GO_PF_THRESHOLD
                     and agg_first6["expectancy_usdt"]  > GO_EXP_THRESHOLD
                     and agg_first6["worst_fold_dd"]    <= GO_DD_WARN)

        all_results.append({
            "label":          label,
            "exit_mode":      exit_mode,
            "regime_gate":    regime_gate,
            "cost_gate_on":   cost_gate_on,
            "runner_tp_mode": runner_tp_mode,
            "cost_gate_frac": cost_gate_frac,
            "fold_results":   fold_results,
            "fold_results_f6": first6,
            "all_trades":     [t for f in fold_results for t in f["trades"]],
            "agg":            agg,
            "agg_f6":         agg_first6,
            "runner_stats":   runner_stats,
            "bonus_stats":    bonus_stats,
            "go_all":         go_all,
            "go_first6":      go_first6,
        })

        v_all  = "GO" if go_all   else "NO-GO"
        v_f6   = "GO" if go_first6 else "NO-GO"
        print(
            f"    => {agg['total_trades']}T | "
            f"exp=${agg['expectancy_usdt']:+.3f} | PF={_pf(agg['profit_factor'])} | "
            f"dd={_pct(agg['worst_fold_dd'])} | {v_all} (all12) "
            f"| {agg_first6['total_trades']}T {_pf(agg_first6['profit_factor'])} "
            f"{v_f6} (first6)",
            flush=True,
        )

    return all_results


# ── report ────────────────────────────────────────────────────────────────────

def _fold_table(fold_results: list[dict], show_partial: bool = False,
                show_gate: bool = False) -> str:
    hdr = ("| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | "
           "PF | MaxDD | Alpha |")
    sep = ("|------|--------|-----------|--------|------|-----------|"
           "-----|-------|-------|")
    if show_partial:
        hdr += " Partial% |"
        sep += "---------|"
    if show_gate:
        hdr += " RgGate | CostGate/Sigs |"
        sep += "--------|---------------|"

    lines = [hdr, sep]
    for r in fold_results:
        row = (f"| {r['fold']} | {r['regime']} | "
               f"{r['test_start']}→{r['test_end']} | {r['total_trades']} | "
               f"{_pct(r['win_rate'])} | ${r['expectancy_usdt']:.3f} | "
               f"{_pf(r['profit_factor'])} | {_pct(r.get('max_drawdown', 0))} | "
               f"{_pct(r['alpha'])} |")
        if show_partial:
            row += f" {_pct(r.get('pct_partial_triggered', 0))} |"
        if show_gate:
            se  = r.get("signals_evaluated", 0)
            cg  = r.get("cost_gated", 0)
            cg_pct = f"{cg/se*100:.0f}%" if se > 0 else "N/A"
            row += f" {r.get('regime_gated', 0)} | {cg}({cg_pct}/{se}) |"
        lines.append(row)
    return "\n".join(lines)


def write_c1b_report(
    grid_results: list[dict],
    symbol: str,
    slip_bps: float,
    actual_start: str,
    actual_end: str,
    total_1h: int,
    total_1m: int,
    n_folds: int,
    first_n_folds: int,
    output_path: str,
) -> None:

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def _grid_row(g: dict, agg_key: str, go_key: str) -> str:
        agg    = g[agg_key]
        go_str = "**GO**" if g[go_key] else "NO-GO"
        return (f"| {g['label']} | {agg['total_trades']} | "
                f"{_pct(agg['win_rate'])} | ${agg['expectancy_usdt']:+.3f} | "
                f"{_pf(agg['profit_factor'])} | {_pct(agg['worst_fold_dd'])} | {go_str} |")

    hdr_row = "| Variant | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |"
    sep_row = "|---------|--------|------|-----------|-----|-------------|---------|"

    grid_all = "\n".join(
        [hdr_row, sep_row] + [_grid_row(g, "agg", "go_all") for g in grid_results])
    grid_f6  = "\n".join(
        [hdr_row, sep_row] + [_grid_row(g, "agg_f6", "go_first6") for g in grid_results])

    fold_sections = []
    for g in grid_results:
        sp  = (g["exit_mode"] == "partial_1r_be")
        sgf = g["cost_gate_on"]
        fold_sections.append(
            f"### {g['label']}\n\n"
            + _fold_table(g["fold_results"], show_partial=sp, show_gate=sgf)
            + "\n"
        )

    runner_rows = []
    for g in grid_results:
        rs = g.get("runner_stats")
        if rs is None:
            runner_rows.append(f"| {g['label']} | N/A | N/A | N/A | N/A |")
        else:
            runner_rows.append(
                f"| {g['label']} | {rs['partial_total']} | "
                f"{rs['runner_tp_count']} | {rs['runner_be_count']} | "
                f"{_pct(rs['runner_hold_rate'])} |")
    runner_table = "\n".join([
        "| Variant | Partial-triggered | Runner→TA-TP | Runner→BE-SL | Hold rate |",
        "|---------|------------------|-------------|-------------|-----------|",
    ] + runner_rows)

    bonus_rows = []
    for g in grid_results:
        bs = g.get("bonus_stats")
        if bs is None:
            bonus_rows.append(f"| {g['label']} | N/A | N/A | N/A | N/A | N/A | N/A |")
        else:
            bonus_rows.append(
                f"| {g['label']} | {bs['sequential_count']} | "
                f"${bs['sequential_expectancy']:+.3f} | {_pf(bs['sequential_pf'])} | "
                f"{bs['bonus_count']} | ${bs['bonus_expectancy']:+.3f} | "
                f"{_pf(bs['bonus_pf'])} |")
    bonus_table = "\n".join([
        ("| Variant | Seq-Trades | Seq-Exp$/T | Seq-PF | "
         "Bonus-Trades | Bonus-Exp$/T | Bonus-PF |"),
        "|---------|-----------|-----------|--------|-------------|-------------|---------|",
    ] + bonus_rows)

    def _overfit_flag(g: dict) -> str:
        if g["go_all"] and g["go_first6"]:
            return "robust — GO on both windows"
        if g["go_all"] and not g["go_first6"]:
            return "**OVERFIT FLAG** — GO on all-12 but NO-GO on first-6 (unseen)"
        if not g["go_all"] and g["go_first6"]:
            return "partial — GO unseen only; degraded on known window"
        return "NO-GO on both windows"

    overfit_table = "\n".join([
        "| Variant | Overfitting assessment |",
        "|---------|----------------------|",
    ] + [f"| {g['label']} | {_overfit_flag(g)} |" for g in grid_results])

    # Verdict
    go_candidates = [g for g in grid_results if g["go_all"] and g["go_first6"]]
    if go_candidates:
        best = max(go_candidates, key=lambda g: g["agg"]["profit_factor"])
        agg  = best["agg"]
        verdict_block = (
            f"## VERDICT: GO for C2\n\n"
            f"Variant **{best['label']}** passes all three gates on BOTH windows:\n\n"
            f"- All-{n_folds} PF = {_pf(agg['profit_factor'])} >= {GO_PF_THRESHOLD}\n"
            f"- All-{n_folds} Expectancy = ${agg['expectancy_usdt']:+.3f}/trade > "
            f"{GO_EXP_THRESHOLD}\n"
            f"- All-{n_folds} WorstFoldDD = {_pct(agg['worst_fold_dd'])} <= "
            f"{_pct(GO_DD_WARN)}\n"
            f"- First-{first_n_folds}-fold (unseen window) also passes — no overfit.\n\n"
            f"All {n_folds} folds included. No fold excluded.\n\n"
            f"**C2 implementation order:**\n"
            f"1. F2' in `sl_tp_manager.py` — partial at +{PARTIAL_LEVEL_R:.1f}R, "
            f"SL to BE, runner to ORIGINAL TA signal TP\n"
            f"2. F6 `{best['regime_gate']}` in `agents/nodes.py`\n"
            f"3. F7 cost gate at "
            f"{'50%' if best['cost_gate_on'] else 'OFF'} in `risk/risk_gate.py`\n"
        )
    else:
        best = max(grid_results, key=lambda g: g["agg"]["profit_factor"])
        agg  = best["agg"]
        failed = []
        if agg["profit_factor"] < GO_PF_THRESHOLD:
            failed.append(
                f"PF = {_pf(agg['profit_factor'])} < {GO_PF_THRESHOLD} "
                f"(best all-{n_folds}: {best['label']})")
        if agg["expectancy_usdt"] <= GO_EXP_THRESHOLD:
            failed.append(
                f"Expectancy = ${agg['expectancy_usdt']:+.3f} <= {GO_EXP_THRESHOLD}")
        if agg["worst_fold_dd"] > GO_DD_WARN:
            failed.append(
                f"WorstFoldDD = {_pct(agg['worst_fold_dd'])} > {_pct(GO_DD_WARN)}")

        diag_lines = []
        v1 = next((g for g in grid_results if "V1" in g["label"]), None)
        v0 = next((g for g in grid_results if "V0" in g["label"]), None)
        if v1 and v0 and v1.get("bonus_stats"):
            delta = v1["agg"]["total_trades"] - v0["agg"]["total_trades"]
            bs    = v1["bonus_stats"]
            if delta > 0 and bs["bonus_expectancy"] < 0:
                diag_lines.append(
                    f"- V1 generates {delta} extra (bonus) trades vs V0; "
                    f"bonus-trade exp = ${bs['bonus_expectancy']:.3f} (drag).")
        if v1 and v1.get("runner_stats"):
            rs = v1["runner_stats"]
            if rs["partial_total"] > 0 and rs["runner_hold_rate"] < 0.35:
                diag_lines.append(
                    f"- Runner hold rate = {_pct(rs['runner_hold_rate'])} "
                    f"({rs['runner_tp_count']}/{rs['partial_total']}). "
                    "Price reaches +1R then quickly reverses to breakeven.")
        if v1 and v0 and v1["agg"]["profit_factor"] <= v0["agg"]["profit_factor"]:
            diag_lines.append(
                f"- V1 PF ({_pf(v1['agg']['profit_factor'])}) <= V0 PF "
                f"({_pf(v0['agg']['profit_factor'])}). Exit engineering cannot "
                "extract edge the TA signal does not have.")

        v3 = next((g for g in grid_results if "V3" in g["label"]), None)
        if v3:
            total_cg = sum(f.get("cost_gated", 0) for f in v3["fold_results"])
            total_se = sum(f.get("signals_evaluated", 0) for f in v3["fold_results"])
            if total_se > 0 and total_cg / total_se > 0.50:
                diag_lines.append(
                    f"- F7(50%) still gates {total_cg}/{total_se} = "
                    f"{total_cg/total_se*100:.0f}% of signals — "
                    "formula too aggressive even at 50%.")

        diag_block = ("\n\n**Diagnosis:**\n" + "\n".join(diag_lines)) if diag_lines else ""

        any_partial_go = any(
            g["go_first6"] or g["go_all"]
            for g in grid_results if g["exit_mode"] == "partial_1r_be"
        )
        if any_partial_go:
            edge_stmt = (
                "Some partial-exit variants show positive PF on a subset of folds. "
                "The TA signal may have regime-conditional edge, but not consistently "
                "across all 12 folds. **Recommended:** implement F3 (pullback entry) "
                "to reduce MAE before further exit engineering."
            )
        else:
            edge_stmt = (
                "No variant achieves GO on any complete fold window. Exit engineering "
                "alone is insufficient. **Recommended:** redesign the entry signal (F3) "
                "or reconsider whether HYPEUSDT TA edge is robust enough for this "
                "strategy. Do NOT proceed to C2 (live implementation)."
            )

        verdict_block = (
            f"## VERDICT: NO-GO for C2\n\n"
            f"No variant passes all GO gates on both the full {n_folds}-fold and "
            f"first-{first_n_folds}-fold (unseen) windows. "
            f"Best all-{n_folds}: **{best['label']}**.\n\n"
            f"**Failed gate criteria:**\n"
            + "\n".join(f"- {f}" for f in failed)
            + diag_block
            + f"\n\n---\n\n### Edge Assessment\n\n{edge_stmt}\n\n"
            f"Do NOT proceed to live-code implementation (C2) based on these results.\n"
        )

    # C1b.2 block — last 2 folds of V0 for comparison
    v0_res = next((g for g in grid_results if "V0" in g["label"]), None)
    last2_rows = ""
    if v0_res:
        last2_rows = "\n".join(
            f"| {f['fold']} | {f['regime']} | {f['total_trades']} | "
            f"{_pct(f['win_rate'])} | ${f['expectancy_usdt']:.3f} | "
            f"{_pf(f['profit_factor'])} |"
            for f in v0_res["fold_results"][-2:]
        )

    c1b2_block = f"""## C1b.2 — ta_plus_llm Decision Arm Comparison

This task requires the full LangGraph pipeline (Postgres + Redis + LLM API) on the VM.

**Status: VM execution required — not feasible in this local simulation session.**

V0 ta_only results for the last 2 fold windows (comparison baseline):

| Fold | Regime | Trades | Win% | Exp$/trade | PF |
|------|--------|--------|------|-----------|-----|
{last2_rows}

To run on VM:
```bash
# Requires DECISION_ARM=ta_plus_llm, Postgres + Redis active, sentiment cache populated
python -m backtest.walkforward --symbol {symbol} --folds 2 --days 28
```

Expected comparison table (fill in after VM run):

| Arm | Folds | Trades | Win% | Exp$/trade | MAE_R | MFE_R |
|-----|-------|--------|------|-----------|-------|-------|
| ta_only (C1b V0 last-2) | {n_folds - 2}–{n_folds - 1} | — | — | — | — | — |
| ta_plus_llm (VM) | last-2 | — | — | — | — | — |

If infeasible, state explicitly: "infeasible — [reason]". Do NOT silently omit.
"""

    report = f"""# SESSION C1b Simulation Report — {symbol}

> **Generated:** {ts}
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** {actual_start} to {actual_end} | {total_1h:,} x 1h + {total_1m:,} x 1m
> **Folds:** {n_folds} expanding-window OOS | first {first_n_folds} = unseen (~pre-session-B data)
> **Friction:** {slip_bps} bps slippage | {FEE_RATE*100:.1f}% fee/fill | Binance funding events
> **Anti-overfitting:** 4 pre-registered variants, run once, no re-tuning after results.
> **Fold 0 policy: INCLUDED in all aggregates. No fold excluded.**

---

## Methodology

| Parameter | C1b value | C1 change |
|-----------|-----------|-----------|
| F2 runner TP | ORIGINAL TA signal TP | was hardcoded 2.1R (root cause of C1 failure) |
| F7 threshold | 50% of 1R | was 25% (was over-filtering ~95% of signals) |
| F2 partial level | +{PARTIAL_LEVEL_R:.1f}R | unchanged |
| Folds | {n_folds} | was 6 |
| Data window | {actual_start}–{actual_end} | was 90d |
| GO gate | PF>={GO_PF_THRESHOLD} AND exp>{GO_EXP_THRESHOLD} AND worst-fold DD<={_pct(GO_DD_WARN)} | unchanged |

---

## Grid Aggregate — All {n_folds} Folds

{grid_all}

*WorstFoldDD = maximum per-fold drawdown across all {n_folds} folds.*
*GO gate: PF >= {GO_PF_THRESHOLD} AND exp > {GO_EXP_THRESHOLD} AND WorstFoldDD <= {_pct(GO_DD_WARN)}*

---

## Grid Aggregate — First {first_n_folds} Folds (Unseen Window)

{grid_f6}

*Folds 0–{first_n_folds - 1} cover data before the original session-B window (~{actual_start} to ~Mar 2026).*
*A variant that passes all-{n_folds} but fails first-{first_n_folds} is potentially overfit to the 90d session-B data.*

---

## Overfitting Assessment

{overfit_table}

---

## Per-Fold Detail by Variant

{chr(10).join(fold_sections)}
---

## Runner Hold Rate

*Runner hold rate = fraction of partial-triggered trades where the runner reached the original TA TP.*
*A low rate (< 30%) means: price reaches +1R, partial fires, then price reverses to breakeven SL.*
*In V1/V2/V3, runner TP = original TA signal TP (not 2.1R cap). A low rate here means*
*the TA signal's own TP is rarely reached after a partial — directional quality is insufficient.*

{runner_table}

---

## Bonus Trade Analysis

*Bonus trades are identified by comparing each V1/V2/V3 trade open_time against V0 occupied intervals.*
*A trade is 'bonus' if it opened while V0 would still have been in an earlier position.*
*Bonus trade expectancy isolates the quality of the additional trades generated by faster turnover.*

{bonus_table}

---

{c1b2_block}

---

{verdict_block}

---

*Raw JSON: `scripts/session_c1b_results.json`*
*Reproduce: `python -m scripts.session_c1b_simulate`*
"""

    Path(output_path).write_text(report, encoding="utf-8")
    print(f"\nReport -> {output_path}")


# ── data fetch ────────────────────────────────────────────────────────────────

def _rows_to_ohlcv(rows: list, symbol: str, timeframe: str) -> list[OHLCV]:
    return [
        OHLCV(
            symbol=symbol, timeframe=timeframe,
            open_time=datetime.fromtimestamp(int(r[0]) / 1000, tz=timezone.utc),
            open=float(r[1]), high=float(r[2]), low=float(r[3]),
            close=float(r[4]), volume=float(r[5]),
        )
        for r in rows
    ]


async def _fetch_klines_raw(
    client,
    symbol: str, interval: str, start_ms: int, end_ms: int,
) -> list:
    rows: list = []
    cur = start_ms
    while cur < end_ms:
        resp = await client.get(
            f"{FAPI}/klines",
            params={"symbol": symbol, "interval": interval,
                    "startTime": cur, "endTime": end_ms, "limit": 1000},
        )
        data = resp.json()
        if not data or not isinstance(data, list):
            break
        rows.extend([[d[0], d[1], d[2], d[3], d[4], d[5]] for d in data])
        if len(data) < 1000:
            break
        cur = int(data[-1][0]) + 1
        await asyncio.sleep(0.25)
    return rows


async def _fetch_funding_raw(
    client,
    symbol: str, start_ms: int, end_ms: int,
) -> list:
    rows: list = []
    cur = start_ms
    while cur < end_ms:
        resp = await client.get(
            f"{FAPI}/fundingRate",
            params={"symbol": symbol, "startTime": cur, "endTime": end_ms, "limit": 1000},
        )
        data = resp.json()
        if not data or not isinstance(data, list):
            break
        for r in data:
            ft = int(r["fundingTime"])
            dt = datetime.fromtimestamp(ft / 1000, tz=timezone.utc)
            rows.append([dt.isoformat(), float(r["fundingRate"])])
        if len(data) < 1000:
            break
        cur = int(data[-1]["fundingTime"]) + 1
        await asyncio.sleep(0.1)
    return rows


async def fetch_and_cache(symbol: str, days: int, cache_path: Path) -> dict:
    if cache_path.exists():
        print(f"Cache hit: {cache_path}")
        return json.loads(cache_path.read_text(encoding="utf-8"))
    if not _HAS_HTTPX:
        print("ERROR: httpx not installed. Run: pip install httpx")
        sys.exit(1)

    end_dt   = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start_dt = end_dt - timedelta(days=days)
    end_ms   = int(end_dt.timestamp() * 1000)
    start_ms = int(start_dt.timestamp() * 1000)

    print(f"Fetching {days}d of {symbol}: {start_dt.date()} to {end_dt.date()}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        print("  Fetching 1h candles...", flush=True)
        kl_1h = await _fetch_klines_raw(client, symbol, "1h", start_ms, end_ms)
        print(f"  1h: {len(kl_1h):,} bars", flush=True)

        print("  Fetching 1m candles (may take 1-2 min)...", flush=True)
        kl_1m = await _fetch_klines_raw(client, symbol, "1m", start_ms, end_ms)
        print(f"  1m: {len(kl_1m):,} bars", flush=True)

        print("  Fetching funding rates...", flush=True)
        funding = await _fetch_funding_raw(client, symbol, start_ms, end_ms)
        print(f"  funding: {len(funding)} events", flush=True)

    cache = {"symbol": symbol, "days": days,
             "klines_1h": kl_1h, "klines_1m": kl_1m, "funding": funding}
    cache_path.write_text(json.dumps(cache), encoding="utf-8")
    print(f"Cache saved: {cache_path} ({cache_path.stat().st_size // 1024} KB)")
    return cache


# ── main ──────────────────────────────────────────────────────────────────────

async def main() -> None:
    p = argparse.ArgumentParser(
        description="SESSION C1b: pre-registered 180d/12-fold re-simulation")
    p.add_argument("--symbol",   default="HYPEUSDT")
    p.add_argument("--days",     type=int,   default=180)
    p.add_argument("--folds",    type=int,   default=12)
    p.add_argument("--first-n",  type=int,   default=6,  dest="first_n",
                   help="Folds 0..N-1 reported as unseen window")
    p.add_argument("--slip-bps", type=float, default=15.0, dest="slip_bps")
    p.add_argument("--cache",    default="scripts/session_c1b_cache.json")
    p.add_argument("--out",      default="docs/SESSION_C1B_RESULTS.md")
    args = p.parse_args()

    cache_path = _ROOT / args.cache
    raw = await fetch_and_cache(args.symbol, args.days, cache_path)

    candles_1h = _rows_to_ohlcv(raw["klines_1h"], args.symbol, "1h")
    candles_1m = _rows_to_ohlcv(raw.get("klines_1m", []), args.symbol, "1m")
    funding: list[tuple[datetime, float]] = [
        (datetime.fromisoformat(r[0]), float(r[1]))
        for r in raw.get("funding", [])
    ]
    print(f"  1h: {len(candles_1h):,} | 1m: {len(candles_1m):,} | funding: {len(funding)}")

    if len(candles_1h) < WARMUP + 20:
        print(f"ERROR: only {len(candles_1h)} 1h candles.")
        sys.exit(1)

    actual_start = candles_1h[0].open_time.strftime("%Y-%m-%d")
    actual_end   = candles_1h[-1].open_time.strftime("%Y-%m-%d")

    print("Building 1m index...", flush=True)
    m1_index = _build_m1_index(candles_1m)
    print(f"  {len(m1_index)} hour buckets")

    start_dt  = candles_1h[0].open_time
    end_dt    = candles_1h[-1].open_time
    slip_frac = bps_to_frac(args.slip_bps)
    fold_defs = split_folds(start_dt, end_dt, args.folds)

    print(f"\nPRE-REGISTERED VARIANTS ({len(C1B_VARIANTS)}):")
    for v in C1B_VARIANTS:
        print(f"  {v[0]}: exit={v[1]}, rg={v[2]}, cg={'on' if v[3] else 'off'}, "
              f"runner_tp={v[4]}, cost_frac={v[5]}")

    print(f"\nRunning {len(C1B_VARIANTS)} variants x {args.folds} folds "
          f"({actual_start} to {actual_end})")
    print(f"Unseen: folds 0–{args.first_n - 1} | "
          f"Known: folds {args.first_n}–{args.folds - 1}")

    grid_results = run_grid_c1b(
        candles_1h, m1_index, funding, fold_defs, slip_frac,
        first_n_folds=args.first_n,
    )

    results_path = _ROOT / "scripts" / "session_c1b_results.json"
    results_path.write_text(json.dumps({
        "symbol":       args.symbol,
        "actual_start": actual_start, "actual_end": actual_end,
        "slip_bps":     args.slip_bps,
        "folds":        args.folds,
        "grid": [
            {
                "label":          g["label"],
                "exit_mode":      g["exit_mode"],
                "regime_gate":    g["regime_gate"],
                "cost_gate_on":   g["cost_gate_on"],
                "runner_tp_mode": g["runner_tp_mode"],
                "agg":            g["agg"],
                "agg_f6":         g["agg_f6"],
                "go_all":         g["go_all"],
                "go_first6":      g["go_first6"],
                "runner_stats":   g["runner_stats"],
                "bonus_stats": {
                    k: (None if isinstance(v, float) and math.isinf(v) else v)
                    for k, v in (g["bonus_stats"] or {}).items()
                } if g["bonus_stats"] else None,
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

    write_c1b_report(
        grid_results=grid_results,
        symbol=args.symbol, slip_bps=args.slip_bps,
        actual_start=actual_start, actual_end=actual_end,
        total_1h=len(candles_1h), total_1m=len(candles_1m),
        n_folds=args.folds, first_n_folds=args.first_n,
        output_path=str(_ROOT / args.out),
    )


if __name__ == "__main__":
    asyncio.run(main())
