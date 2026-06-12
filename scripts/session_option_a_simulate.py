#!/usr/bin/env python3
"""
SESSION OPTION A — Pre-registered maker-fill strategy simulation.

Three pre-registered strategies (run once, no tuning after results):
  S-A  Donchian breakout with structure stop (all-taker fills)
  S-B  Bollinger fade in range (maker entry/TP, taker SL, ADX<20 regime filter)
  S-C  Funding-extreme fade (maker entry/TP, taker SL/time-stop)

Honest maker fill model: resting limit order fills only when a 1m candle trades
THROUGH the limit level (low < bid_limit for buys; high > ask_limit for sells).
Touch-alone does not count.

Anti-overfitting: 3 strategies, all parameters below are pre-registered.
Run once on the same 180d / 12-fold window as C1b. No re-runs after results.

Run from project root:
    python -m scripts.session_option_a_simulate
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from backtest.friction import bps_to_frac, profit_factor, expectancy
from backtest.walkforward import split_folds, tag_regime
from ingestion.types import OHLCV

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ── constants ──────────────────────────────────────────────────────────────────
INITIAL_EQUITY     = 1000.0
MAX_RISK_PER_TRADE = 0.01
MAX_DAILY_DRAWDOWN = 0.05
WARMUP             = 500      # >= SA_ENTRY_PERIOD=480 + buffer

GO_PF  = 1.30
GO_EXP = 0.0
GO_DD  = 0.25

MAKER_FEE  = bps_to_frac(2.0)    # 2 bps/fill, maker
TAKER_FEE  = bps_to_frac(10.0)   # 10 bps/fill, taker
TAKER_SLIP = bps_to_frac(15.0)   # 15 bps slippage, taker

# S-A  Donchian breakout
SA_ENTRY_PERIOD = 480    # 20d x 24h
SA_EXIT_PERIOD  = 240    # 10d x 24h

# S-B  Bollinger fade
SB_BB_PERIOD        = 20
SB_ADX_PERIOD       = 14
SB_ATR_PERIOD       = 14
SB_STOP_ATR_MULT    = 1.5
SB_ORDER_VALID_BARS = 6

# S-C  Funding-extreme fade
SC_TRAILING_PERIODS  = 90   # 30d x 3 events/day
SC_ATR_PERIOD        = 14
SC_STOP_ATR_MULT     = 2.0
SC_TP_R_MULT         = 2.0
SC_ORDER_VALID_BARS  = 3
SC_MAX_HOLD_BARS     = 48   # time-stop: 48h

CACHE_PATH   = _ROOT / "scripts" / "session_c1b_cache.json"
RESULTS_PATH = _ROOT / "scripts" / "session_option_a_results.json"
REPORT_PATH  = _ROOT / "docs" / "SESSION_OPTION_A_FINAL.md"


# ── data helpers ───────────────────────────────────────────────────────────────

def _rows_to_ohlcv(rows: list, symbol: str, tf: str) -> list[OHLCV]:
    return [
        OHLCV(
            symbol=symbol, timeframe=tf,
            open_time=datetime.fromtimestamp(int(r[0]) / 1000, tz=timezone.utc),
            open=float(r[1]), high=float(r[2]), low=float(r[3]),
            close=float(r[4]), volume=float(r[5]),
        )
        for r in rows
    ]


def _build_m1_index(candles_1m: list[OHLCV]) -> dict[datetime, list[OHLCV]]:
    idx: dict[datetime, list[OHLCV]] = defaultdict(list)
    for c in candles_1m:
        hk = c.open_time.replace(minute=0, second=0, microsecond=0)
        idx[hk].append(c)
    for hk in idx:
        idx[hk].sort(key=lambda c: c.open_time)
    return dict(idx)


# ── indicator precomputation ───────────────────────────────────────────────────

def precompute_indicators(candles: list[OHLCV]) -> pd.DataFrame:
    """One-pass indicator build over all candles, indexed by open_time."""
    df = pd.DataFrame({
        "ts":    [c.open_time for c in candles],
        "high":  [c.high      for c in candles],
        "low":   [c.low       for c in candles],
        "close": [c.close     for c in candles],
    })

    # S-A: Donchian channels
    df["dc_h20d"] = df["high"].rolling(SA_ENTRY_PERIOD).max()
    df["dc_l20d"] = df["low"].rolling(SA_ENTRY_PERIOD).min()
    df["dc_h10d"] = df["high"].rolling(SA_EXIT_PERIOD).max()
    df["dc_l10d"] = df["low"].rolling(SA_EXIT_PERIOD).min()

    # S-B/S-C: Bollinger Bands (20, 2-sigma)
    df["bb_mid"]   = df["close"].rolling(SB_BB_PERIOD).mean()
    df["bb_std"]   = df["close"].rolling(SB_BB_PERIOD).std()
    df["bb_upper"] = df["bb_mid"] + 2.0 * df["bb_std"]
    df["bb_lower"] = df["bb_mid"] - 2.0 * df["bb_std"]

    # ATR(14) and ADX(14) — Wilder's smoothed, pure pandas (no pandas_ta/numba)
    n = len(df)
    tr_vals = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift(1)).abs(),
        (df["low"]  - df["close"].shift(1)).abs(),
    ], axis=1).max(axis=1).fillna(0.0)

    # +DM and -DM
    h_diff = df["high"].diff()
    l_diff = -df["low"].diff()
    plus_dm  = h_diff.where((h_diff > l_diff) & (h_diff > 0), 0.0).fillna(0.0)
    minus_dm = l_diff.where((l_diff > h_diff) & (l_diff > 0), 0.0).fillna(0.0)

    # Wilder smooth (period=14): first value = sum(first 14), then EWM approximation
    period = 14
    atr_w    = [float("nan")] * n
    pdm_w    = [float("nan")] * n
    mdm_w    = [float("nan")] * n
    tr_list  = tr_vals.tolist()
    pdm_list = plus_dm.tolist()
    mdm_list = minus_dm.tolist()

    # Seed at index (period): sum of first `period` values
    if n > period:
        atr_w[period]  = sum(tr_list[1:period + 1])
        pdm_w[period]  = sum(pdm_list[1:period + 1])
        mdm_w[period]  = sum(mdm_list[1:period + 1])
        for i in range(period + 1, n):
            atr_w[i]  = atr_w[i-1]  - atr_w[i-1]  / period + tr_list[i]
            pdm_w[i]  = pdm_w[i-1]  - pdm_w[i-1]  / period + pdm_list[i]
            mdm_w[i]  = mdm_w[i-1]  - mdm_w[i-1]  / period + mdm_list[i]

    df["atr14"] = atr_w

    # +DI14, -DI14, DX
    adx_vals = [float("nan")] * n
    dx_list  = [float("nan")] * n
    for i in range(period, n):
        a = atr_w[i]
        if a is None or a != a or a <= 0:
            continue
        pdi = 100.0 * pdm_w[i] / a
        mdi = 100.0 * mdm_w[i] / a
        s   = pdi + mdi
        dx_list[i] = 100.0 * abs(pdi - mdi) / s if s > 0 else 0.0

    # Wilder smooth DX -> ADX; seed at bar (2*period - 1), mean of preceding `period` DX values
    first_adx_idx = 2 * period - 1   # index 27 for period=14
    if n > first_adx_idx:
        seed_window = [v for v in dx_list[period:first_adx_idx + 1] if v == v]
        if len(seed_window) == period:
            adx_vals[first_adx_idx] = sum(seed_window) / period
            for i in range(first_adx_idx + 1, n):
                prev = adx_vals[i - 1]
                cur  = dx_list[i]
                if prev == prev and cur == cur:
                    adx_vals[i] = (prev * (period - 1) + cur) / period
    df["adx14"] = adx_vals

    df.set_index("ts", inplace=True)
    return df


# ── fill-model primitives ──────────────────────────────────────────────────────

def _maker_fill_long(m1: list[OHLCV], limit: float) -> bool:
    return any(b.low < limit for b in m1)


def _maker_fill_short(m1: list[OHLCV], limit: float) -> bool:
    return any(b.high > limit for b in m1)


def _taker_entry(price: float, action: str) -> float:
    return price * (1 + TAKER_SLIP) if action == "LONG" else price * (1 - TAKER_SLIP)


def _taker_exit(price: float, action: str) -> float:
    return price * (1 - TAKER_SLIP) if action == "LONG" else price * (1 + TAKER_SLIP)


# ── shared fold utilities ──────────────────────────────────────────────────────

def _max_dd(curve: list[float]) -> float:
    if not curve:
        return 0.0
    peak, worst = curve[0], 0.0
    for v in curve:
        if v > peak:
            peak = v
        if peak > 0:
            worst = max(worst, (peak - v) / peak)
    return round(worst, 6)


def _fund_pay(size: float, price: float, rate: float, action: str) -> float:
    sign = 1.0 if action == "LONG" else -1.0
    return abs(size) * price * rate * sign


def _empty() -> dict:
    return {
        "trades": [], "total_trades": 0, "win_rate": 0.0,
        "expectancy_usdt": 0.0, "profit_factor": 0.0,
        "max_drawdown": 0.0, "alpha": 0.0,
        "fill_rate": 0.0, "orders_placed": 0, "orders_filled": 0,
        "maker_fills": 0, "taker_fills": 0,
        "total_fees": 0.0, "gross_profit": 0.0, "gross_loss": 0.0,
    }


def _close_trade(
    open_trade: dict, exit_price: float, exit_time: datetime,
    exit_reason: str, exit_is_maker: bool,
    equity: float, total_fees: float, gross_profit: float, gross_loss: float,
    maker_fills: int, taker_fills: int,
) -> tuple[dict, float, float, float, float, int, int]:
    action = open_trade["action"]
    size   = open_trade["size"]
    fee_r  = MAKER_FEE if exit_is_maker else TAKER_FEE
    raw    = (
        (exit_price - open_trade["entry"]) * size if action == "LONG"
        else (open_trade["entry"] - exit_price) * size
    )
    xfee = exit_price * size * fee_r
    pnl  = raw - xfee
    equity    += pnl
    total_fees += xfee
    if pnl > 0:
        gross_profit += pnl
    else:
        gross_loss   += abs(pnl)
    if exit_is_maker:
        maker_fills += 1
    else:
        taker_fills += 1
    trade_rec = {
        "action":         action,
        "entry":          round(open_trade["entry"], 6),
        "exit":           round(exit_price, 6),
        "pnl":            round(pnl, 6),
        "entry_fee":      round(open_trade["entry_fee"], 6),
        "exit_fee":       round(xfee, 6),
        "open_time":      open_trade["open_time"].isoformat(),
        "exit_time":      exit_time.isoformat(),
        "exit_reason":    exit_reason,
        "entry_is_maker": open_trade["entry_is_maker"],
        "exit_is_maker":  exit_is_maker,
    }
    return trade_rec, equity, total_fees, gross_profit, gross_loss, maker_fills, taker_fills


# ── S-A fold runner ────────────────────────────────────────────────────────────

def run_sa_fold(
    candles: list[OHLCV],
    funding: list[tuple[datetime, float]],
    ind: pd.DataFrame,
    fold_start: datetime,
    fold_end: datetime,
) -> dict:
    """
    S-A: Donchian breakout (all taker).
    Entry: close > prev-bar 20d Donchian high -> LONG; < prev low -> SHORT.
    Exit: bar.low/high pierces prev-bar 10d trailing structure stop (taker).
    No TP -- purely trailing.
    """
    fold_candles = [c for c in candles if c.open_time <= fold_end]
    oos_start = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )
    if oos_start >= len(fold_candles):
        return _empty()

    equity = INITIAL_EQUITY
    eq_curve: list[float] = []
    trades: list[dict]    = []
    open_trade: Optional[dict] = None
    pending:    Optional[dict] = None
    day_eq = INITIAL_EQUITY
    cur_day = None
    orders_placed = 0
    orders_filled = 0
    taker_fills   = 0
    total_fees    = 0.0
    gross_profit  = 0.0
    gross_loss    = 0.0
    last_fund_ts: Optional[datetime] = None
    fund_sorted = sorted(funding, key=lambda x: x[0])
    first_oos_price: Optional[float] = None
    last_price: Optional[float]      = None

    for idx in range(oos_start, len(fold_candles)):
        bar = fold_candles[idx]

        d = bar.open_time.date()
        if cur_day is None or d != cur_day:
            cur_day = d
            day_eq  = equity
        daily_pnl_pct = (equity - day_eq) / day_eq if day_eq > 0 else 0.0

        # Fill pending (taker at next-bar open)
        if pending is not None and open_trade is None:
            sig     = pending
            pending = None
            orders_filled += 1
            taker_fills   += 1
            fill = _taker_entry(bar.open, sig["action"])
            fee  = fill * sig["size"] * TAKER_FEE
            equity    -= fee
            total_fees += fee
            open_trade = {
                "action":         sig["action"],
                "entry":          fill,
                "entry_fee":      fee,
                "size":           sig["size"],
                "open_time":      bar.open_time,
                "entry_is_maker": False,
            }
            last_fund_ts = bar.open_time

        # Funding
        if open_trade is not None and last_fund_ts is not None:
            for ft, fr in fund_sorted:
                if last_fund_ts < ft <= bar.open_time:
                    equity -= _fund_pay(open_trade["size"], bar.close, fr, open_trade["action"])
            last_fund_ts = bar.open_time

        # Trailing stop check (use prev-bar indicator to avoid look-ahead)
        if open_trade is not None and idx > 0:
            prev_ts = fold_candles[idx - 1].open_time
            action  = open_trade["action"]
            try:
                prev_row   = ind.loc[prev_ts]
                trail_stop = (
                    float(prev_row["dc_l10d"]) if action == "LONG"
                    else float(prev_row["dc_h10d"])
                )
                if math.isnan(trail_stop):
                    trail_stop = None
            except (KeyError, TypeError):
                trail_stop = None

            if trail_stop is not None:
                hit = (
                    (action == "LONG"  and bar.low  <= trail_stop) or
                    (action == "SHORT" and bar.high >= trail_stop)
                )
                if hit:
                    xp = _taker_exit(trail_stop, action)
                    rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                        open_trade, xp, bar.open_time, "trail_stop", False,
                        equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                    )
                    trades.append(rec)
                    open_trade = None

        if first_oos_price is None:
            first_oos_price = bar.close
        last_price = bar.close
        eq_curve.append(equity)

        if open_trade is not None or pending is not None:
            continue
        if daily_pnl_pct < -MAX_DAILY_DRAWDOWN:
            continue
        if idx < SA_ENTRY_PERIOD:
            continue

        try:
            cur_row  = ind.loc[bar.open_time]
            prev_row = ind.loc[fold_candles[idx - 1].open_time]
            prev_h20 = float(prev_row["dc_h20d"])
            prev_l20 = float(prev_row["dc_l20d"])
            cur_l10  = float(cur_row["dc_l10d"])
            cur_h10  = float(cur_row["dc_h10d"])
            if any(math.isnan(v) for v in [prev_h20, prev_l20, cur_l10, cur_h10]):
                continue
        except (KeyError, TypeError):
            continue

        action = stop_level = None
        if bar.close > prev_h20:
            action, stop_level = "LONG",  cur_l10
        elif bar.close < prev_l20:
            action, stop_level = "SHORT", cur_h10
        if action is None:
            continue

        stop_dist = abs(bar.close - stop_level)
        if stop_dist <= 0:
            continue

        orders_placed += 1
        pending = {"action": action, "size": (equity * MAX_RISK_PER_TRADE) / stop_dist}

    bh = (
        (last_price - first_oos_price) / first_oos_price
        if first_oos_price and last_price and first_oos_price > 0 else 0.0
    )
    pnls = [t["pnl"] for t in trades]
    total_eq  = eq_curve[-1] if eq_curve else INITIAL_EQUITY
    strat_ret = (total_eq - INITIAL_EQUITY) / INITIAL_EQUITY
    return {
        "trades":          trades,
        "total_trades":    len(pnls),
        "win_rate":        sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor":   profit_factor(pnls),
        "max_drawdown":    _max_dd(eq_curve),
        "alpha":           strat_ret - bh,
        "fill_rate":       orders_filled / orders_placed if orders_placed > 0 else 0.0,
        "orders_placed":   orders_placed,
        "orders_filled":   orders_filled,
        "maker_fills":     0,
        "taker_fills":     taker_fills,
        "total_fees":      total_fees,
        "gross_profit":    gross_profit,
        "gross_loss":      gross_loss,
    }


# ── S-B fold runner ────────────────────────────────────────────────────────────

def run_sb_fold(
    candles: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    ind: pd.DataFrame,
    fold_start: datetime,
    fold_end: datetime,
) -> dict:
    """
    S-B: Bollinger fade in ranging market.
    Regime filter: ADX(14) < 20.
    Entry: maker limit at lower BB (LONG) / upper BB (SHORT). Valid 6 bars.
    Stop: 1.5 x ATR taker. TP: middle band (SMA20) maker.
    """
    fold_candles = [c for c in candles if c.open_time <= fold_end]
    oos_start = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )
    if oos_start >= len(fold_candles):
        return _empty()

    equity = INITIAL_EQUITY
    eq_curve: list[float] = []
    trades: list[dict]    = []
    open_trade: Optional[dict] = None
    pending:    Optional[dict] = None
    day_eq = INITIAL_EQUITY
    cur_day = None
    orders_placed = 0
    orders_filled = 0
    maker_fills   = 0
    taker_fills   = 0
    total_fees    = 0.0
    gross_profit  = 0.0
    gross_loss    = 0.0
    first_oos_price: Optional[float] = None
    last_price: Optional[float]      = None

    for idx in range(oos_start, len(fold_candles)):
        bar = fold_candles[idx]
        hk  = bar.open_time.replace(minute=0, second=0, microsecond=0)
        m1  = m1_index.get(hk, [])

        d = bar.open_time.date()
        if cur_day is None or d != cur_day:
            cur_day = d
            day_eq  = equity
        daily_pnl_pct = (equity - day_eq) / day_eq if day_eq > 0 else 0.0

        # Pending maker fill check
        if pending is not None and open_trade is None:
            sig    = pending
            action = sig["action"]
            limit  = sig["limit"]
            filled = (
                _maker_fill_long(m1, limit)  if action == "LONG"
                else _maker_fill_short(m1, limit)
            )
            if filled:
                orders_filled += 1
                maker_fills   += 1
                fee = limit * sig["size"] * MAKER_FEE
                equity    -= fee
                total_fees += fee
                open_trade = {
                    "action":         action,
                    "entry":          limit,
                    "entry_fee":      fee,
                    "size":           sig["size"],
                    "sl":             sig["sl"],
                    "tp":             sig["tp"],
                    "open_time":      bar.open_time,
                    "entry_is_maker": True,
                }
                pending = None
            else:
                sig["bars_left"] -= 1
                if sig["bars_left"] <= 0:
                    pending = None

        # Open trade exit check
        if open_trade is not None:
            action = open_trade["action"]
            sl = open_trade["sl"]
            tp = open_trade["tp"]

            def _try_exit_m1() -> bool:
                nonlocal open_trade, equity, total_fees, gross_profit, gross_loss, maker_fills, taker_fills
                for b1 in m1:
                    if b1.open_time < open_trade["open_time"]:
                        continue
                    sl_hit = (action == "LONG" and b1.low <= sl) or (action == "SHORT" and b1.high >= sl)
                    tp_hit = (action == "LONG" and b1.high > tp) or (action == "SHORT" and b1.low < tp)
                    if sl_hit:
                        xp = _taker_exit(sl, action)
                        rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                            open_trade, xp, b1.open_time, "sl_hit", False,
                            equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                        )
                        trades.append(rec)
                        open_trade = None
                        return True
                    if tp_hit:
                        rec, equity, total_fees, gross_profit, gross_loss, maker_fills, _ = _close_trade(
                            open_trade, tp, b1.open_time, "tp_hit", True,
                            equity, total_fees, gross_profit, gross_loss, maker_fills, 0,
                        )
                        trades.append(rec)
                        open_trade = None
                        return True
                return False

            if m1:
                _try_exit_m1()
            else:
                # 1h fallback
                sl_hit = (action == "LONG" and bar.low <= sl) or (action == "SHORT" and bar.high >= sl)
                tp_hit = (action == "LONG" and bar.high > tp) or (action == "SHORT" and bar.low < tp)
                if sl_hit or tp_hit:
                    if sl_hit:
                        xp = _taker_exit(sl, action)
                        rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                            open_trade, xp, bar.open_time, "sl_hit", False,
                            equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                        )
                    else:
                        rec, equity, total_fees, gross_profit, gross_loss, maker_fills, _ = _close_trade(
                            open_trade, tp, bar.open_time, "tp_hit", True,
                            equity, total_fees, gross_profit, gross_loss, maker_fills, 0,
                        )
                    trades.append(rec)
                    open_trade = None

        if first_oos_price is None:
            first_oos_price = bar.close
        last_price = bar.close
        eq_curve.append(equity)

        if open_trade is not None or pending is not None:
            continue
        if daily_pnl_pct < -MAX_DAILY_DRAWDOWN:
            continue

        try:
            row    = ind.loc[bar.open_time]
            bb_up  = float(row["bb_upper"])
            bb_dn  = float(row["bb_lower"])
            bb_mid = float(row["bb_mid"])
            adx    = float(row["adx14"])
            atr    = float(row["atr14"])
            if any(math.isnan(v) for v in [bb_up, bb_dn, bb_mid, adx, atr]) or atr <= 0:
                continue
        except (KeyError, TypeError):
            continue

        if adx >= 20.0:
            continue

        stop_dist = SB_STOP_ATR_MULT * atr
        action = limit = sl = tp = None

        if bar.close < bb_mid:
            limit = bb_dn
            sl    = bb_dn - stop_dist
            tp    = bb_mid
            if tp > limit > sl:
                action = "LONG"
        elif bar.close > bb_mid:
            limit = bb_up
            sl    = bb_up + stop_dist
            tp    = bb_mid
            if tp < limit < sl:
                action = "SHORT"

        if action is None:
            continue
        if abs(limit - sl) <= 0:
            continue
        if abs(tp - limit) / abs(limit - sl) < 0.3:
            continue

        size = (equity * MAX_RISK_PER_TRADE) / stop_dist
        orders_placed += 1
        pending = {
            "action":    action,
            "limit":     limit,
            "sl":        sl,
            "tp":        tp,
            "size":      size,
            "bars_left": SB_ORDER_VALID_BARS,
        }

    bh = (
        (last_price - first_oos_price) / first_oos_price
        if first_oos_price and last_price and first_oos_price > 0 else 0.0
    )
    pnls = [t["pnl"] for t in trades]
    total_eq  = eq_curve[-1] if eq_curve else INITIAL_EQUITY
    strat_ret = (total_eq - INITIAL_EQUITY) / INITIAL_EQUITY
    return {
        "trades":          trades,
        "total_trades":    len(pnls),
        "win_rate":        sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor":   profit_factor(pnls),
        "max_drawdown":    _max_dd(eq_curve),
        "alpha":           strat_ret - bh,
        "fill_rate":       orders_filled / orders_placed if orders_placed > 0 else 0.0,
        "orders_placed":   orders_placed,
        "orders_filled":   orders_filled,
        "maker_fills":     maker_fills,
        "taker_fills":     taker_fills,
        "total_fees":      total_fees,
        "gross_profit":    gross_profit,
        "gross_loss":      gross_loss,
    }


# ── S-C fold runner ────────────────────────────────────────────────────────────

def run_sc_fold(
    candles: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    ind: pd.DataFrame,
    fold_start: datetime,
    fold_end: datetime,
) -> dict:
    """
    S-C: Funding-extreme fade.
    Trigger: 8h funding > p95 of trailing 90 events -> SHORT; < p5 -> LONG.
    Entry: maker limit at bar.close. Valid 3 bars.
    Stop: 2 x ATR (taker). TP: 2R (maker). Time-stop: 48h (taker).
    """
    fold_candles = [c for c in candles if c.open_time <= fold_end]
    oos_start = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )
    if oos_start >= len(fold_candles):
        return _empty()

    # Map funding events by their 1h-bar-aligned timestamp
    fund_sorted  = sorted(funding, key=lambda x: x[0])
    bar_fund: dict[datetime, float] = {}
    for ft, fr in fund_sorted:
        bar_fund[ft.replace(minute=0, second=0, microsecond=0)] = fr

    # Precompute p5/p95 for each funding event
    all_rates = [fr for _, fr in fund_sorted]
    fund_percentiles: dict[datetime, tuple[float, float]] = {}
    for i, (ft, _) in enumerate(fund_sorted):
        window = all_rates[max(0, i - SC_TRAILING_PERIODS):i]
        if len(window) >= 10:
            sw  = sorted(window)
            n   = len(sw)
            p5  = sw[max(0, int(0.05 * n))]
            p95 = sw[min(n - 1, int(0.95 * n))]
            bar_ts = ft.replace(minute=0, second=0, microsecond=0)
            fund_percentiles[bar_ts] = (p5, p95)

    equity = INITIAL_EQUITY
    eq_curve: list[float] = []
    trades: list[dict]    = []
    open_trade: Optional[dict] = None
    pending:    Optional[dict] = None
    day_eq = INITIAL_EQUITY
    cur_day = None
    orders_placed = 0
    orders_filled = 0
    maker_fills   = 0
    taker_fills   = 0
    total_fees    = 0.0
    gross_profit  = 0.0
    gross_loss    = 0.0
    last_fund_ts: Optional[datetime] = None
    first_oos_price: Optional[float] = None
    last_price: Optional[float]      = None

    for idx in range(oos_start, len(fold_candles)):
        bar = fold_candles[idx]
        hk  = bar.open_time.replace(minute=0, second=0, microsecond=0)
        m1  = m1_index.get(hk, [])

        d = bar.open_time.date()
        if cur_day is None or d != cur_day:
            cur_day = d
            day_eq  = equity
        daily_pnl_pct = (equity - day_eq) / day_eq if day_eq > 0 else 0.0

        # Pending maker fill
        if pending is not None and open_trade is None:
            sig    = pending
            action = sig["action"]
            limit  = sig["limit"]
            filled = (
                _maker_fill_long(m1, limit)  if action == "LONG"
                else _maker_fill_short(m1, limit)
            )
            if filled:
                orders_filled += 1
                maker_fills   += 1
                fee = limit * sig["size"] * MAKER_FEE
                equity    -= fee
                total_fees += fee
                open_trade = {
                    "action":         action,
                    "entry":          limit,
                    "entry_fee":      fee,
                    "size":           sig["size"],
                    "sl":             sig["sl"],
                    "tp":             sig["tp"],
                    "open_time":      bar.open_time,
                    "entry_is_maker": True,
                    "bars_held":      0,
                }
                pending = None
                last_fund_ts = bar.open_time
            else:
                sig["bars_left"] -= 1
                if sig["bars_left"] <= 0:
                    pending = None

        # Funding debit/credit
        if open_trade is not None and last_fund_ts is not None:
            for ft, fr in fund_sorted:
                if last_fund_ts < ft <= bar.open_time:
                    equity -= _fund_pay(open_trade["size"], bar.close, fr, open_trade["action"])
            last_fund_ts = bar.open_time

        # Open trade exit
        if open_trade is not None:
            action = open_trade["action"]
            open_trade["bars_held"] += 1
            sl = open_trade["sl"]
            tp = open_trade["tp"]

            # Time-stop (taker at bar close)
            if open_trade["bars_held"] >= SC_MAX_HOLD_BARS:
                xp = _taker_exit(bar.close, action)
                rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                    open_trade, xp, bar.open_time, "time_stop", False,
                    equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                )
                trades.append(rec)
                open_trade = None
            else:
                closed = False
                if m1:
                    for b1 in m1:
                        if b1.open_time < open_trade["open_time"]:
                            continue
                        sl_hit = (action == "LONG" and b1.low <= sl) or (action == "SHORT" and b1.high >= sl)
                        tp_hit = (action == "LONG" and b1.high > tp) or (action == "SHORT" and b1.low < tp)
                        if sl_hit:
                            xp = _taker_exit(sl, action)
                            rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                                open_trade, xp, b1.open_time, "sl_hit", False,
                                equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                            )
                            trades.append(rec)
                            open_trade = None
                            closed = True
                            break
                        if tp_hit:
                            rec, equity, total_fees, gross_profit, gross_loss, maker_fills, _ = _close_trade(
                                open_trade, tp, b1.open_time, "tp_hit", True,
                                equity, total_fees, gross_profit, gross_loss, maker_fills, 0,
                            )
                            trades.append(rec)
                            open_trade = None
                            closed = True
                            break
                else:
                    sl_hit = (action == "LONG" and bar.low <= sl) or (action == "SHORT" and bar.high >= sl)
                    tp_hit = (action == "LONG" and bar.high > tp) or (action == "SHORT" and bar.low < tp)
                    if sl_hit:
                        xp = _taker_exit(sl, action)
                        rec, equity, total_fees, gross_profit, gross_loss, _, taker_fills = _close_trade(
                            open_trade, xp, bar.open_time, "sl_hit", False,
                            equity, total_fees, gross_profit, gross_loss, 0, taker_fills,
                        )
                        trades.append(rec)
                        open_trade = None
                    elif tp_hit:
                        rec, equity, total_fees, gross_profit, gross_loss, maker_fills, _ = _close_trade(
                            open_trade, tp, bar.open_time, "tp_hit", True,
                            equity, total_fees, gross_profit, gross_loss, maker_fills, 0,
                        )
                        trades.append(rec)
                        open_trade = None

        if first_oos_price is None:
            first_oos_price = bar.close
        last_price = bar.close
        eq_curve.append(equity)

        if open_trade is not None or pending is not None:
            continue
        if daily_pnl_pct < -MAX_DAILY_DRAWDOWN:
            continue

        # Signal: is there a funding event at this bar?
        frate = bar_fund.get(hk)
        if frate is None:
            continue
        stats = fund_percentiles.get(hk)
        if stats is None:
            continue

        p5_val, p95_val = stats
        action = None
        if frate > p95_val:
            action = "SHORT"
        elif frate < p5_val:
            action = "LONG"
        if action is None:
            continue

        try:
            row = ind.loc[bar.open_time]
            atr = float(row["atr14"])
            if math.isnan(atr) or atr <= 0:
                continue
        except (KeyError, TypeError):
            continue

        stop_dist = SC_STOP_ATR_MULT * atr
        tp_dist   = SC_TP_R_MULT * stop_dist
        limit     = bar.close
        sl        = limit - stop_dist if action == "LONG" else limit + stop_dist
        tp        = limit + tp_dist   if action == "LONG" else limit - tp_dist

        if action == "LONG" and not (sl < limit < tp):
            continue
        if action == "SHORT" and not (tp < limit < sl):
            continue

        size = (equity * MAX_RISK_PER_TRADE) / stop_dist
        orders_placed += 1
        pending = {
            "action":    action,
            "limit":     limit,
            "sl":        sl,
            "tp":        tp,
            "size":      size,
            "bars_left": SC_ORDER_VALID_BARS,
        }

    bh = (
        (last_price - first_oos_price) / first_oos_price
        if first_oos_price and last_price and first_oos_price > 0 else 0.0
    )
    pnls = [t["pnl"] for t in trades]
    total_eq  = eq_curve[-1] if eq_curve else INITIAL_EQUITY
    strat_ret = (total_eq - INITIAL_EQUITY) / INITIAL_EQUITY
    return {
        "trades":          trades,
        "total_trades":    len(pnls),
        "win_rate":        sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor":   profit_factor(pnls),
        "max_drawdown":    _max_dd(eq_curve),
        "alpha":           strat_ret - bh,
        "fill_rate":       orders_filled / orders_placed if orders_placed > 0 else 0.0,
        "orders_placed":   orders_placed,
        "orders_filled":   orders_filled,
        "maker_fills":     maker_fills,
        "taker_fills":     taker_fills,
        "total_fees":      total_fees,
        "gross_profit":    gross_profit,
        "gross_loss":      gross_loss,
    }


# ── aggregate + grid ───────────────────────────────────────────────────────────

def _agg(fold_results: list[dict]) -> dict:
    all_trades = [t for f in fold_results for t in f["trades"]]
    pnls = [t["pnl"] for t in all_trades]
    wins = [p for p in pnls if p > 0]
    worst_dd = max((f["max_drawdown"] for f in fold_results), default=0.0)
    return {
        "total_trades":    len(pnls),
        "win_rate":        len(wins) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor":   profit_factor(pnls),
        "worst_fold_dd":   worst_dd,
        "orders_placed":   sum(f["orders_placed"]  for f in fold_results),
        "orders_filled":   sum(f["orders_filled"]  for f in fold_results),
        "maker_fills":     sum(f["maker_fills"]    for f in fold_results),
        "taker_fills":     sum(f["taker_fills"]    for f in fold_results),
        "total_fees":      sum(f["total_fees"]     for f in fold_results),
        "gross_profit":    sum(f["gross_profit"]   for f in fold_results),
        "gross_loss":      sum(f["gross_loss"]     for f in fold_results),
    }


def run_grid(
    candles_1h: list[OHLCV],
    m1_index: dict[datetime, list[OHLCV]],
    funding: list[tuple[datetime, float]],
    ind: pd.DataFrame,
    fold_defs: list,
    n_folds: int = 12,
    first_n: int = 6,
) -> list[dict]:
    strategies = [
        ("S-A", "S-A Donchian breakout"),
        ("S-B", "S-B Bollinger fade"),
        ("S-C", "S-C Funding-extreme fade"),
    ]
    results = []

    for name, label in strategies:
        print(f"\n  [{label}]", flush=True)
        fold_results: list[dict] = []

        for fd in fold_defs:
            closes = [c.close for c in candles_1h
                      if fd.test_start <= c.open_time <= fd.test_end]
            regime = tag_regime(closes)

            if name == "S-A":
                r = run_sa_fold(candles_1h, funding, ind, fd.test_start, fd.test_end)
            elif name == "S-B":
                r = run_sb_fold(candles_1h, m1_index, ind, fd.test_start, fd.test_end)
            else:
                r = run_sc_fold(candles_1h, m1_index, funding, ind, fd.test_start, fd.test_end)

            rec = {
                "fold":       fd.index,
                "regime":     regime,
                "test_start": fd.test_start.strftime("%Y-%m-%d"),
                "test_end":   fd.test_end.strftime("%Y-%m-%d"),
                **r,
            }
            fold_results.append(rec)
            fr_str = f"{r['fill_rate']*100:.0f}%" if r["orders_placed"] > 0 else "N/A"
            print(
                f"    F{fd.index} {regime:14s} | {r['total_trades']:2d}T"
                f" | exp=${r['expectancy_usdt']:+.3f}"
                f" | PF={_pf_str(r['profit_factor'])}"
                f" | dd={_pct(r['max_drawdown'])}"
                f" | fill={fr_str}({r['orders_filled']}/{r['orders_placed']})",
                flush=True,
            )

        first6  = [f for f in fold_results if f["fold"] < first_n]
        agg_all = _agg(fold_results)
        agg_f6  = _agg(first6)
        go_all  = (
            agg_all["profit_factor"]   >= GO_PF and
            agg_all["expectancy_usdt"] >  GO_EXP and
            agg_all["worst_fold_dd"]   <= GO_DD
        )
        go_f6 = (
            agg_f6["profit_factor"]   >= GO_PF and
            agg_f6["expectancy_usdt"] >  GO_EXP and
            agg_f6["worst_fold_dd"]   <= GO_DD
        )
        print(
            f"    => {agg_all['total_trades']}T"
            f" | exp=${agg_all['expectancy_usdt']:+.3f}"
            f" | PF={_pf_str(agg_all['profit_factor'])}"
            f" | dd={_pct(agg_all['worst_fold_dd'])}"
            f" | {'GO' if go_all else 'NO-GO'}",
            flush=True,
        )
        results.append({
            "name":         name,
            "label":        label,
            "fold_results": fold_results,
            "agg":          agg_all,
            "agg_f6":       agg_f6,
            "go_all":       go_all,
            "go_f6":        go_f6,
        })

    return results


# ── report ─────────────────────────────────────────────────────────────────────

def _pct(v: float) -> str:
    return f"{v*100:.1f}%"


def _pf_str(v: float) -> str:
    return "inf" if math.isinf(v) else f"{v:.3f}"


def _fold_table(folds: list[dict]) -> str:
    rows = [
        "| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | FillRate |",
        "|------|--------|-----------|--------|------|-----------|-----|-------|----------|",
    ]
    for r in folds:
        placed = r["orders_placed"]
        filled = r["orders_filled"]
        fr     = f"{filled/placed*100:.0f}% ({filled}/{placed})" if placed > 0 else "N/A"
        thin   = " ⚠️" if r["total_trades"] < 5 else ""
        rows.append(
            f"| {r['fold']} | {r['regime']} | {r['test_start']}→{r['test_end']}"
            f" | {r['total_trades']}{thin} | {_pct(r['win_rate'])}"
            f" | ${r['expectancy_usdt']:.3f} | {_pf_str(r['profit_factor'])}"
            f" | {_pct(r['max_drawdown'])} | {fr} |"
        )
    return "\n".join(rows)


def write_report(
    results: list[dict],
    actual_start: str, actual_end: str,
    total_1h: int, total_1m: int,
    n_folds: int, first_n: int,
) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    hdr = "| Strategy | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |"
    sep = "|----------|--------|------|-----------|-----|-------------|---------|"

    def _grid_row(g: dict, agg_key: str, go_key: str) -> str:
        a = g[agg_key]
        v = "**GO**" if g[go_key] else "NO-GO"
        return (
            f"| {g['label']} | {a['total_trades']} | {_pct(a['win_rate'])}"
            f" | ${a['expectancy_usdt']:+.3f} | {_pf_str(a['profit_factor'])}"
            f" | {_pct(a['worst_fold_dd'])} | {v} |"
        )

    grid_all = "\n".join([hdr, sep] + [_grid_row(g, "agg",    "go_all") for g in results])
    grid_f6  = "\n".join([hdr, sep] + [_grid_row(g, "agg_f6", "go_f6")  for g in results])

    fold_sections = "".join(
        f"### {g['label']}\n\n{_fold_table(g['fold_results'])}\n\n"
        for g in results
    )

    # Fill / cost tables
    fill_rows = [
        "| Strategy | Placed | Filled | Fill Rate | Maker | Taker | Maker% |",
        "|----------|--------|--------|-----------|-------|-------|--------|",
    ]
    cost_rows = [
        "| Strategy | Fees ($) | Gross PnL ($) | Fees % Gross |",
        "|----------|---------|--------------|-------------|",
    ]
    for g in results:
        a = g["agg"]
        placed = a["orders_placed"]
        filled = a["orders_filled"]
        total_f = a["maker_fills"] + a["taker_fills"]
        fr = f"{filled/placed*100:.0f}%" if placed > 0 else "N/A"
        mp = f"{a['maker_fills']/total_f*100:.0f}%" if total_f > 0 else "N/A"
        fill_rows.append(
            f"| {g['label']} | {placed} | {filled} | {fr}"
            f" | {a['maker_fills']} | {a['taker_fills']} | {mp} |"
        )
        gross = a["gross_profit"] + a["gross_loss"]
        fp = f"{a['total_fees']/gross*100:.1f}%" if gross > 0 else "N/A"
        cost_rows.append(
            f"| {g['label']} | ${a['total_fees']:.2f} | ${gross:.2f} | {fp} |"
        )

    fill_table = "\n".join(fill_rows)
    cost_table = "\n".join(cost_rows)

    # Verdict
    go_strats = [g for g in results if g["go_all"] and g["go_f6"]]
    all_nogo  = not any(g["go_all"] for g in results)

    if go_strats:
        best = max(go_strats, key=lambda g: g["agg"]["profit_factor"])
        a    = best["agg"]
        verdict_block = (
            f"## Verdict: GO — {best['label']}\n\n"
            f"**{best['label']}** passes all gates on both windows.\n\n"
            f"- All-{n_folds} PF = {_pf_str(a['profit_factor'])} >= {GO_PF}\n"
            f"- All-{n_folds} Expectancy = ${a['expectancy_usdt']:+.3f} > 0\n"
            f"- All-{n_folds} WorstFoldDD = {_pct(a['worst_fold_dd'])} <= {_pct(GO_DD)}\n\n"
            f"Proceed to implementation per PROJECT_STATUS.md §4.\n"
        )
    else:
        per_strat = ""
        for g in results:
            a = g["agg"]
            failed = []
            if a["profit_factor"] < GO_PF:
                failed.append(f"PF = {_pf_str(a['profit_factor'])} < {GO_PF}")
            if a["expectancy_usdt"] <= GO_EXP:
                failed.append(f"Exp = ${a['expectancy_usdt']:+.3f} <= 0")
            if a["worst_fold_dd"] > GO_DD:
                failed.append(f"WorstDD = {_pct(a['worst_fold_dd'])} > {_pct(GO_DD)}")
            if g["go_all"] and not g["go_f6"]:
                failed.append(f"OVERFIT: passes all-{n_folds} but fails first-{first_n}")
            per_strat += f"**{g['label']}** — {'; '.join(failed) if failed else 'NO-GO'}.\n\n"

        chapter_close = (
            f"### Chapter Conclusion\n\n"
            f"This document is the final entry in the research chain for this project chapter.\n\n"
            f"Five measurement sessions (Diagnosis → A → B → C1 → C1b → C1b.2) and this "
            f"Option A test converge on the same finding: **HYPEUSDT does not exhibit a "
            f"consistently exploitable edge on the tested timeframes and strategy classes "
            f"under realistic friction assumptions.**\n\n"
            f"- **Lagging-TA stack:** tested exhaustively across exit variants (C1, C1b). NO-GO.\n"
            f"- **LLM reasoning layer:** arm-tested (C1b.2), found to destroy value. NO-GO.\n"
            f"- **Funding carry:** structurally positive (+4.52%/yr) but cost-dominated at $500 "
            f"account size (docs/FUNDING_FEASIBILITY.md). NO-GO.\n"
            f"- **Maker-fill strategies (this document):** Donchian, Bollinger, Funding-extreme "
            f"fade — all NO-GO under honest maker-fill economics.\n\n"
            f"**Next step:** [docs/RUNBOOK_PAUSE_RESUME.md](RUNBOOK_PAUSE_RESUME.md). "
            f"Development does not resume until a candidate signal meets the reopening conditions "
            f"in [PROJECT_STATUS.md §4](../PROJECT_STATUS.md): "
            f"PF >= 1.3 AND expectancy > 0 AND worst-fold DD <= 25%, "
            f"evaluated pre-registered and run once.\n\n"
            f"No parameter revisions. No additional variants. No re-runs on this dataset. "
            f"Pre-registration is closed.\n"
        )

        verdict_block = (
            f"## Verdict: NO-GO — All Three Strategies\n\n"
            f"No strategy passes the GO gate (PF >= {GO_PF} AND exp > 0 AND "
            f"worst-fold DD <= {_pct(GO_DD)}) on the full {n_folds}-fold window.\n\n"
            f"{per_strat}"
            f"---\n\n{chapter_close}"
        )

    report = f"""# SESSION OPTION A — Final Pre-Registered Strategy Test

> **Generated:** {ts}
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** {actual_start} to {actual_end} | {total_1h:,} x 1h + {total_1m:,} x 1m
> **Folds:** {n_folds} expanding-window OOS | first {first_n} = unseen (pre-session-B data)
> **Friction — maker fills:** 2 bps fee, 0 slippage; requires 1m trade-through
> **Friction — taker fills:** 10 bps fee + 15 bps slippage (SL, time-stop, S-A all)
> **Funding:** Binance 8h events applied on open positions
> **Anti-overfitting:** 3 pre-registered strategies; run once; no re-tuning after results.
> **Fold 0 policy: INCLUDED. No fold excluded.**

---

## Maker Fill Model

A resting limit order fills **only if** a 1m candle trades THROUGH the limit:
- Buy limit at `L`: requires 1m `bar.low < L` (strictly — touch alone does not fill)
- Sell limit at `L`: requires 1m `bar.high > L` (strictly)

Fill price = limit price, fee = 2 bps x notional. Unfilled orders expire per
each strategy's validity window (S-B: 6 bars; S-C: 3 bars).

---

## Pre-Registered Strategies

| ID | Entry signal | Entry fill | Stop | TP / Exit |
|----|-------------|-----------|------|----------|
| S-A | Close > prev 20d Donchian high (LONG) or < prev low (SHORT) | Taker at next-bar open | 10d trailing structure band (prev-bar) | Taker when bar.low/high pierces trailing stop. No TP. |
| S-B | ADX<20, price in lower/upper BB half | Maker limit at BB band, 6-bar window | 1.5x ATR taker | Middle band (SMA20) maker |
| S-C | 8h funding > p95 trailing 90 events -> SHORT; < p5 -> LONG | Maker limit at close, 3-bar window | 2x ATR taker | 2R maker; time-stop 48h taker |

---

## Grid Aggregate — All {n_folds} Folds

{grid_all}

*GO gate: PF >= {GO_PF} AND Exp > $0 AND WorstFoldDD <= {_pct(GO_DD)}*

---

## Grid Aggregate — First {first_n} Folds (Unseen Window)

{grid_f6}

*Folds 0-{first_n-1} predate the session-B window. Passes here without all-{n_folds} = overfit flag.*

---

## Per-Fold Detail

{fold_sections}---

## Fill Rate Summary

{fill_table}

*S-A fill rate = 100% by construction (taker fills at next-bar open, never cancelled).*
*S-B/S-C: limit orders can expire unfilled. Fill rate measures selection pressure of maker model.*
*Rows marked ⚠️ have < 5 trades; metrics unreliable.*

---

## Cost vs Gross PnL

{cost_table}

---

{verdict_block}

---

*Raw JSON: `scripts/session_option_a_results.json` (gitignored)*
*Reproduce: `python -m scripts.session_option_a_simulate`*
"""

    REPORT_PATH.write_text(report, encoding="utf-8")
    print(f"\nReport -> {REPORT_PATH}")


# ── main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    print("SESSION OPTION A — Pre-registered maker-fill strategy simulation")
    if not CACHE_PATH.exists():
        print(f"ERROR: cache not found: {CACHE_PATH}")
        sys.exit(1)

    print("Loading cache...", flush=True)
    raw = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    symbol = raw.get("symbol", "HYPEUSDT")

    candles_1h = _rows_to_ohlcv(raw["klines_1h"], symbol, "1h")
    candles_1m = _rows_to_ohlcv(raw.get("klines_1m", []), symbol, "1m")
    funding: list[tuple[datetime, float]] = [
        (datetime.fromisoformat(r[0]), float(r[1]))
        for r in raw.get("funding", [])
    ]
    print(f"  1h: {len(candles_1h):,} | 1m: {len(candles_1m):,} | funding: {len(funding)}")

    if len(candles_1h) < WARMUP + 20:
        print(f"ERROR: need >= {WARMUP + 20} 1h candles, got {len(candles_1h)}")
        sys.exit(1)

    actual_start = candles_1h[0].open_time.strftime("%Y-%m-%d")
    actual_end   = candles_1h[-1].open_time.strftime("%Y-%m-%d")

    print("Building 1m index...", flush=True)
    m1_index = _build_m1_index(candles_1m)

    print("Precomputing indicators...", flush=True)
    ind = precompute_indicators(candles_1h)
    print("  Done")

    n_folds  = 12
    first_n  = 6
    fold_defs = split_folds(candles_1h[0].open_time, candles_1h[-1].open_time, n_folds)

    print(f"\n{n_folds}-fold expanding OOS | {actual_start} -> {actual_end}")
    print(f"Unseen: folds 0-{first_n-1} | Known: folds {first_n}-{n_folds-1}\n")

    results = run_grid(candles_1h, m1_index, funding, ind, fold_defs, n_folds, first_n)

    # Save results JSON (no large trade arrays in summary)
    out = {
        "actual_start": actual_start, "actual_end": actual_end,
        "n_folds": n_folds, "first_n": first_n,
        "strategies": [
            {
                "name":   g["name"],
                "label":  g["label"],
                "go_all": g["go_all"],
                "go_f6":  g["go_f6"],
                "agg": {
                    k: (None if isinstance(v, float) and math.isinf(v) else v)
                    for k, v in g["agg"].items()
                },
                "agg_f6": {
                    k: (None if isinstance(v, float) and math.isinf(v) else v)
                    for k, v in g["agg_f6"].items()
                },
                "fold_results": [
                    {k: v for k, v in f.items() if k != "trades"}
                    for f in g["fold_results"]
                ],
            }
            for g in results
        ],
    }
    RESULTS_PATH.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"JSON -> {RESULTS_PATH}")

    write_report(results, actual_start, actual_end,
                 len(candles_1h), len(candles_1m), n_folds, first_n)


if __name__ == "__main__":
    main()
