#!/usr/bin/env python3
"""
SESSION B — Walk-forward backtest, TA-only (sentiment-neutralised) variant.

Self-contained: no Postgres, Redis, or LLM required. Pulls HYPEUSDT 1h + 1m
OHLCV and funding rates from Binance USDM public REST API (no auth), runs
expanding-window OOS folds with the same friction model as backtest/runner.py,
and computes per-trade MAE/MFE in R units from 1m intra-bar data.

LABEL: sentiment-neutralised (TA-only, decision_arm=ta_only)
The full-LangGraph variant (ta_plus_llm) requires the VM with Postgres + Redis
+ LLM API. This script IS the sentiment-neutralised variant the task specifies.

Run from project root:
    python -m scripts.session_b_walkforward [options]

Options:
    --symbol    HYPEUSDT (default)
    --days      90  (default)
    --folds     6   (default)
    --slip-bps  15  (default, matches settings.backtest_slippage_bps)
    --out       docs/SESSION_B_BACKTEST.md (default)
    --no-1m     skip 1m fetch; use 1h H/L approximation for MAE/MFE
    --cache     path to JSON cache (avoids re-fetching on re-run)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx

# Force UTF-8 on Windows consoles so arrow/emoji chars in print() don't crash.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ── project-local imports (run from project root) ─────────────────────────────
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

# ── constants (match backtest/runner.py and config.py validation profile) ─────
FEE_RATE = 0.001           # 0.1% taker — backtest/runner.py line 17
INITIAL_EQUITY = 1000.0    # backtest/results.py INITIAL_EQUITY
MAX_RISK_PER_TRADE = 0.01  # validation profile max_loss_per_trade
MIN_RR = 2.0               # validation profile min_risk_reward
MAX_DAILY_DRAWDOWN = 0.05  # validation profile max_daily_drawdown
WARMUP = 210               # ta_engine requires ≥210 candles for EMA-200

FAPI = "https://fapi.binance.com/fapi/v1"


# ── Binance USDM public REST fetch ────────────────────────────────────────────

async def _get_json(client: httpx.AsyncClient, url: str, params: dict) -> list | dict:
    for attempt in range(4):
        try:
            r = await client.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            if attempt == 3:
                raise RuntimeError(f"HTTP error {url}: {exc}") from exc
            await asyncio.sleep(1.5 * (attempt + 1))
    return []


async def fetch_klines(symbol: str, interval: str, start_ms: int, end_ms: int,
                       label: str = "") -> list[list]:
    """Fetch all raw kline rows for the given interval."""
    all_rows: list[list] = []
    since = start_ms
    async with httpx.AsyncClient() as client:
        while since < end_ms:
            rows = await _get_json(client, f"{FAPI}/klines", {
                "symbol": symbol, "interval": interval,
                "startTime": since, "endTime": end_ms, "limit": 1000,
            })
            if not isinstance(rows, list) or not rows:
                break
            all_rows.extend(rows)
            last_ts = int(rows[-1][0])
            if last_ts <= since:
                break
            since = last_ts + 1
            dt = datetime.fromtimestamp(since / 1000, tz=timezone.utc)
            print(f"  {label or interval}: up to {dt.strftime('%Y-%m-%d %H:%M')} "
                  f"({len(all_rows):,} rows)      ", end="\r", flush=True)
            await asyncio.sleep(0.25)
    print()
    return all_rows


async def fetch_funding(symbol: str, start_ms: int, end_ms: int) -> list[tuple[datetime, float]]:
    result: list[tuple[datetime, float]] = []
    since = start_ms
    async with httpx.AsyncClient() as client:
        while since < end_ms:
            rows = await _get_json(client, f"{FAPI}/fundingRate", {
                "symbol": symbol, "startTime": since, "endTime": end_ms, "limit": 1000,
            })
            if not isinstance(rows, list) or not rows:
                break
            for r in rows:
                ft = datetime.fromtimestamp(int(r["fundingTime"]) / 1000, tz=timezone.utc)
                result.append((ft, float(r["fundingRate"])))
            last_ts = int(rows[-1]["fundingTime"])
            if last_ts <= since:
                break
            since = last_ts + 1
            await asyncio.sleep(0.25)
    return result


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


# ── risk gate (TA-only, mirrors risk/risk_gate.py key checks) ─────────────────

def _gate_check(bias: Bias, entry: float, sl: float, tp: float) -> Optional[str]:
    """
    Returns None if signal passes, or a reject-reason string.

    Applies: NEUTRAL veto, A3 directional sanity, R:R floor. Does not apply
    position sizing or drawdown breaker — those are handled in run_fold().
    """
    if bias == Bias.NEUTRAL:
        return "neutral"
    action = "LONG" if bias == Bias.BULLISH else "SHORT"
    if action == "LONG" and not (sl < entry < tp):
        return "invalid_levels_long"
    if action == "SHORT" and not (tp < entry < sl):
        return "invalid_levels_short"
    stop_dist = abs(entry - sl)
    tp_dist = abs(tp - entry)
    if stop_dist <= 0 or tp_dist / stop_dist < MIN_RR:
        return "rr_insufficient"
    return None


# ── MAE / MFE ─────────────────────────────────────────────────────────────────

def compute_mae_mfe(
    action: str, entry: float, sl: float, tp: float,
    open_time: datetime, exit_time: datetime,
    candles: list[OHLCV],
) -> tuple[float, float]:
    """
    MAE_R and MFE_R from intrabar H/L. R = |entry - sl|.

    Standard H/L approximation: for each bar during the trade, the bar's full
    low-to-high range is used. Slightly over-estimates both measures but is the
    correct approach when tick data is unavailable.
    """
    r_unit = abs(entry - sl)
    if r_unit <= 0:
        return 0.0, 0.0

    mae = 0.0
    mfe = 0.0
    for c in candles:
        if c.open_time < open_time or c.open_time > exit_time:
            continue
        if action == "LONG":
            adverse = entry - c.low
            favorable = c.high - entry
        else:
            adverse = c.high - entry
            favorable = entry - c.low
        mae = max(mae, adverse)
        mfe = max(mfe, favorable)

    return round(mae / r_unit, 4), round(mfe / r_unit, 4)


# ── backtest engine (mirrors backtest/runner.py) ──────────────────────────────

def run_fold(
    candles_1h: list[OHLCV],
    candles_1m: list[OHLCV],
    funding: list[tuple[datetime, float]],
    fold_start: datetime,
    fold_end: datetime,
    slip_frac: float,
) -> dict:
    """
    Run one OOS fold. Mirrors backtest/runner.py exactly:
      - signal computed on bar N (closed)
      - fill deferred to bar N+1 open + slippage  (no look-ahead)
      - SL/TP checked on bar N+1 H/L
      - FEE_RATE applied on both entry and exit
      - Funding payments applied per event crossed while position is open
    """
    # Only candles up to fold_end (warmup prefix is included in the slice)
    fold_candles = [c for c in candles_1h if c.open_time <= fold_end]
    if len(fold_candles) < WARMUP + 5:
        return {"trades": [], "equity_curve": [], "warmup_insufficient": True,
                "total_trades": 0, "win_rate": 0.0, "expectancy_usdt": 0.0,
                "profit_factor": 0.0, "total_return": 0.0, "buyhold_return": 0.0,
                "alpha": 0.0, "avg_mae_r": 0.0, "avg_mfe_r": 0.0,
                "pct_mfe_ge_1r": 0.0, "sl_hit_count": 0, "tp_hit_count": 0,
                "total_fees": 0.0, "total_funding": 0.0, "total_slippage": 0.0}

    funding_sorted = sorted(funding, key=lambda x: x[0])

    equity = INITIAL_EQUITY
    equity_curve: list[dict] = []
    trade_log: list[dict] = []
    open_trade: Optional[dict] = None
    pending: Optional[dict] = None
    day_start_equity = INITIAL_EQUITY
    current_day: Optional[object] = None
    last_funding_time: Optional[datetime] = None
    first_price: Optional[float] = None
    last_price: Optional[float] = None
    total_slippage = 0.0
    total_funding_paid = 0.0

    oos_start_idx = next(
        (i for i, c in enumerate(fold_candles) if c.open_time >= fold_start),
        len(fold_candles),
    )

    for idx in range(oos_start_idx, len(fold_candles)):
        candle = fold_candles[idx]

        # Daily tracking
        d = candle.open_time.date()
        if current_day is None or d != current_day:
            current_day = d
            day_start_equity = equity
        daily_pnl_pct = ((equity - day_start_equity) / day_start_equity
                         if day_start_equity > 0 else 0.0)

        # 1) Fill pending entry at THIS bar's open + slippage (no look-ahead)
        if pending and open_trade is None:
            sig = pending
            pending = None
            fill = apply_entry_slippage(candle.open, sig["action"], slip_frac)
            total_slippage += abs(fill - candle.open) * sig["size"]
            sl_frac_v = abs(sig["entry"] - sig["sl"]) / sig["entry"] if sig["entry"] else 0.0
            tp_frac_v = abs(sig["tp"] - sig["entry"]) / sig["entry"] if sig["entry"] else 0.0
            if sig["action"] == "LONG":
                sl_abs = fill * (1 - sl_frac_v)
                tp_abs = fill * (1 + tp_frac_v)
            else:
                sl_abs = fill * (1 + sl_frac_v)
                tp_abs = fill * (1 - tp_frac_v)
            entry_fee = fill * sig["size"] * FEE_RATE
            equity -= entry_fee
            open_trade = {
                "action": sig["action"], "entry": fill, "sl": sl_abs, "tp": tp_abs,
                "size": sig["size"], "open_time": candle.open_time, "entry_fee": entry_fee,
            }
            last_funding_time = candle.open_time

        # 2) Funding events crossed since last bar
        if open_trade and last_funding_time is not None:
            for ftime, frate in funding_sorted:
                if last_funding_time < ftime <= candle.open_time:
                    fp = funding_payment(open_trade["size"], candle.close, frate, open_trade["action"])
                    equity -= fp
                    total_funding_paid += fp
            last_funding_time = candle.open_time

        # 3) SL/TP check on this bar's H/L
        if open_trade:
            level: Optional[float] = None
            exit_reason: Optional[str] = None
            if open_trade["action"] == "LONG":
                if candle.low <= open_trade["sl"]:
                    level, exit_reason = open_trade["sl"], "sl_hit"
                elif candle.high >= open_trade["tp"]:
                    level, exit_reason = open_trade["tp"], "tp_hit"
            else:
                if candle.high >= open_trade["sl"]:
                    level, exit_reason = open_trade["sl"], "sl_hit"
                elif candle.low <= open_trade["tp"]:
                    level, exit_reason = open_trade["tp"], "tp_hit"

            if level is not None and exit_reason:
                exit_price = apply_exit_slippage(level, open_trade["action"], slip_frac)
                total_slippage += abs(exit_price - level) * open_trade["size"]
                if open_trade["action"] == "LONG":
                    raw_pnl = (exit_price - open_trade["entry"]) * open_trade["size"]
                else:
                    raw_pnl = (open_trade["entry"] - exit_price) * open_trade["size"]
                exit_fee = exit_price * open_trade["size"] * FEE_RATE
                net_pnl = raw_pnl - exit_fee
                equity += net_pnl

                mae_r, mfe_r = compute_mae_mfe(
                    open_trade["action"], open_trade["entry"],
                    open_trade["sl"], open_trade["tp"],
                    open_trade["open_time"], candle.open_time,
                    candles_1m if candles_1m else [
                        c for c in fold_candles
                        if open_trade["open_time"] <= c.open_time <= candle.open_time
                    ],
                )
                trade_log.append({
                    "action": open_trade["action"],
                    "entry": round(open_trade["entry"], 6),
                    "sl": round(open_trade["sl"], 6),
                    "tp": round(open_trade["tp"], 6),
                    "size": round(open_trade["size"], 6),
                    "exit": round(exit_price, 6),
                    "open_time": open_trade["open_time"].isoformat(),
                    "exit_time": candle.open_time.isoformat(),
                    "pnl": round(net_pnl, 6),
                    "entry_fee": round(open_trade["entry_fee"], 6),
                    "exit_fee": round(exit_fee, 6),
                    "exit_reason": exit_reason,
                    "mae_r": mae_r,
                    "mfe_r": mfe_r,
                })
                open_trade = None

        # Track buy-and-hold
        if first_price is None and idx >= oos_start_idx:
            first_price = candle.close
        if idx >= oos_start_idx:
            last_price = candle.close
            equity_curve.append({"time": candle.open_time.isoformat(), "equity": round(equity, 4)})

        # 4) Generate TA signal on this closed bar → pend for next-bar fill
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

        action = "LONG" if sig.bias == Bias.BULLISH else "SHORT"
        stop_dist = abs(sig.entry - sig.stop_loss)
        if stop_dist <= 0:
            continue
        size = (equity * MAX_RISK_PER_TRADE) / stop_dist

        pending = {
            "action": action, "entry": sig.entry,
            "sl": sig.stop_loss, "tp": sig.take_profit, "size": size,
        }

    buyhold_ret = ((last_price - first_price) / first_price
                   if first_price and last_price and first_price > 0 else 0.0)

    pnls = [t["pnl"] for t in trade_log]
    wins = [p for p in pnls if p > 0]
    total_fees = sum(t["entry_fee"] + t["exit_fee"] for t in trade_log)
    final_equity = equity_curve[-1]["equity"] if equity_curve else INITIAL_EQUITY
    total_return = (final_equity - INITIAL_EQUITY) / INITIAL_EQUITY
    maes = [t["mae_r"] for t in trade_log]
    mfes = [t["mfe_r"] for t in trade_log]

    return {
        "trades": trade_log,
        "equity_curve": equity_curve,
        "total_trades": len(pnls),
        "win_rate": len(wins) / len(pnls) if pnls else 0.0,
        "expectancy_usdt": round(expectancy(pnls), 4),
        "profit_factor": profit_factor(pnls),
        "total_return": total_return,
        "buyhold_return": buyhold_ret,
        "alpha": total_return - buyhold_ret,
        "total_fees": total_fees,
        "total_funding": total_funding_paid,
        "total_slippage": total_slippage,
        "sl_hit_count": sum(1 for t in trade_log if t["exit_reason"] == "sl_hit"),
        "tp_hit_count": sum(1 for t in trade_log if t["exit_reason"] == "tp_hit"),
        "avg_mae_r": round(statistics.mean(maes), 4) if maes else 0.0,
        "avg_mfe_r": round(statistics.mean(mfes), 4) if mfes else 0.0,
        "pct_mfe_ge_1r": (sum(1 for m in mfes if m >= 1.0) / len(mfes) if mfes else 0.0),
    }


# ── markdown report ───────────────────────────────────────────────────────────

def _pct(v: float) -> str:
    return f"{v*100:.1f}%"


def _pf(pf: float) -> str:
    return "∞" if math.isinf(pf) else f"{pf:.3f}"


def _fold_table(fold_results: list[dict]) -> str:
    lines = [
        "| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MAE_R | MFE_R | %MFE≥1R | SL% | Alpha |",
        "|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|-----|-------|",
    ]
    for r in fold_results:
        n = r["total_trades"]
        sl_pct = r["sl_hit_count"] / n if n else 0.0
        lines.append(
            f"| {r['fold']} | {r['regime']} | "
            f"{r['test_start']}→{r['test_end']} | {n} | "
            f"{_pct(r['win_rate'])} | ${r['expectancy_usdt']:.3f} | "
            f"{_pf(r['profit_factor'])} | {r['avg_mae_r']:.3f}R | "
            f"{r['avg_mfe_r']:.3f}R | {_pct(r['pct_mfe_ge_1r'])} | "
            f"{_pct(sl_pct)} | {_pct(r['alpha'])} |"
        )
    return "\n".join(lines)


def _regime_table(fold_results: list[dict]) -> str:
    by_regime: dict[str, list] = {}
    for r in fold_results:
        by_regime.setdefault(r["regime"], []).append(r)

    lines = [
        "| Regime | Folds | Trades | Win% | Exp$/trade | PF | MAE_R | MFE_R | %MFE≥1R | SL% | MeanAlpha |",
        "|--------|-------|--------|------|-----------|-----|-------|-------|---------|-----|-----------|",
    ]
    for regime in sorted(by_regime):
        recs = by_regime[regime]
        all_t = [t for r in recs for t in r.get("trades", [])]
        n = len(all_t)
        if n == 0:
            lines.append(f"| {regime} | {len(recs)} | 0 | — | — | — | — | — | — | — | — |")
            continue
        pnls = [t["pnl"] for t in all_t]
        wins = [p for p in pnls if p > 0]
        maes = [t["mae_r"] for t in all_t]
        mfes = [t["mfe_r"] for t in all_t]
        sl_n = sum(1 for t in all_t if t["exit_reason"] == "sl_hit")
        alphas = [r["alpha"] for r in recs]
        lines.append(
            f"| {regime} | {len(recs)} | {n} | "
            f"{_pct(len(wins)/n)} | ${statistics.mean(pnls):.3f} | "
            f"{_pf(profit_factor(pnls))} | "
            f"{statistics.mean(maes):.3f}R | {statistics.mean(mfes):.3f}R | "
            f"{_pct(sum(1 for m in mfes if m >= 1.0)/n)} | "
            f"{_pct(sl_n/n)} | {_pct(statistics.mean(alphas))} |"
        )
    return "\n".join(lines)


def write_report(
    symbol: str, days: int, folds_n: int, slip_bps: float,
    fold_results: list[dict], all_trades: list[dict],
    total_1h: int, total_1m: int,
    actual_start: str, actual_end: str,
    output_path: str,
) -> None:

    pnls = [t["pnl"] for t in all_trades]
    maes = [t["mae_r"] for t in all_trades]
    mfes = [t["mfe_r"] for t in all_trades]

    if not all_trades:
        win_r = sl_pct = pct_mfe = avg_mae = avg_mfe = exp_all = pf_all = 0.0
        s2_met = 0
    else:
        wins = [p for p in pnls if p > 0]
        win_r = len(wins) / len(pnls)
        sl_total = sum(r["sl_hit_count"] for r in fold_results)
        sl_pct = sl_total / len(pnls)
        pct_mfe = sum(1 for m in mfes if m >= 1.0) / len(mfes)
        avg_mae = statistics.mean(maes)
        avg_mfe = statistics.mean(mfes)
        exp_all = statistics.mean(pnls)
        pf_all = profit_factor(pnls)
        s2_criteria = [avg_mfe < 0.70, sl_pct > 0.70, exp_all < 0.0, avg_mae > avg_mfe]
        s2_met = sum(s2_criteria)

    s2_confirmed = s2_met >= 3

    by_regime: dict[str, list] = {}
    for r in fold_results:
        by_regime.setdefault(r["regime"], []).append(r)
    regime_exp: dict[str, float] = {
        regime: (statistics.mean([t["pnl"] for r in recs for t in r.get("trades", [])])
                 if any(r.get("trades") for r in recs) else 0.0)
        for regime, recs in by_regime.items()
    }
    best_regime = max(regime_exp, key=lambda k: regime_exp[k]) if regime_exp else "none"
    best_exp = regime_exp.get(best_regime, 0.0)

    verdict = (
        "🔴 **S2 CONFIRMED** — The backtest OOS data reproduces the live diagnosis. "
        "Average MFE is well below 1R, stop-loss exits dominate, and expectancy is "
        "negative after costs. Late-entry-at-exhaustion is the primary structural flaw.\n\n"
        "**Session C scope: implement F3 (pullback/limit entry). Do not touch F1, F4, or the "
        "reasoning prompt until F3 is in place and re-tested.**"
    ) if s2_confirmed else (
        "⚠️ **S2 NOT CONFIRMED** by OOS backtest — pattern differs from live trades. "
        "Check the per-regime table for any positive-expectancy regime. "
        "Review S1/S5 and S4 hypotheses before deciding Session C scope."
    )

    report = f"""# SESSION B Backtest Report — {symbol} Walk-Forward

> **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}
> **Label:** `sentiment-neutralised` (TA-only, `decision_arm=ta_only`)
> **Note on the full LangGraph variant:** Requires the VM (Postgres + Redis + LLM API).
> Trigger it on the VM with:
> `python -m backtest.walkforward --symbol {symbol} --start {actual_start} --end {actual_end} --folds {folds_n}`
> This TA-only run already answers the S2 confirmation question because the LLM layer's
> role in live trading was to convert the TA bias into the final action — the core
> S2 hypothesis (late confirmation entry) lives entirely in the TA signal logic.

---

## Methodology

| Parameter | Value |
|-----------|-------|
| Symbol | `{symbol}` (Binance USDM perpetual) |
| Data window | `{actual_start}` → `{actual_end}` ({days}d requested) |
| 1h candles | {total_1h:,} |
| 1m candles | {total_1m:,} |
| Folds | {folds_n} expanding-window OOS |
| Slippage | {slip_bps} bps/fill (`backtest/friction.py bps_to_frac`) |
| Fees | {FEE_RATE*100:.1f}% taker per fill (`backtest/runner.py FEE_RATE`) |
| Funding | applied per Binance 8h event |
| No look-ahead | signal on bar N → fill at bar N+1 open (mirrors `runner.py pending` mechanism) |
| Risk profile | `validation`: 1%/trade, R:R≥2.0, 5% daily breaker |
| MAE/MFE source | {'1m intra-bar H/L' if total_1m > 0 else '1h intra-bar H/L (approximation — use --no-1m=false for precision)'} |
| Signal logic | exact `engines/ta_engine.py compute_ta_signal()` |
| Risk gate | directional sanity (A3), R:R floor — mirrors `risk/risk_gate.py` |

---

## Per-Fold Results (OOS Only)

{_fold_table(fold_results)}

---

## Per-Regime Results

{_regime_table(fold_results)}

---

## Aggregate Summary (all OOS folds)

| Metric | Value | Live diagnosis value |
|--------|-------|---------------------|
| Total OOS trades | **{len(pnls)}** | 7 |
| Win rate | **{_pct(win_r)}** | 0.0% |
| Avg expectancy after costs | **${exp_all:.3f}/trade** | −$0.91/trade |
| Profit factor | **{_pf(pf_all)}** | 0.0 |
| Avg MAE_R | **{avg_mae:.3f}R** | 1.171R |
| Avg MFE_R | **{avg_mfe:.3f}R** | 0.628R |
| % trades with MFE ≥ 1R | **{_pct(pct_mfe)}** | 14.3% (1/7) |
| SL-hit exit rate | **{_pct(sl_pct)}** | 100% |
| S2 criteria satisfied | **{s2_met}/4** | 4/4 |

---

## S2 Confirmation Table

| Criterion | Threshold | Backtest result | S2 signal? |
|-----------|-----------|----------------|-----------|
| Avg MFE < 0.70R | < 0.70R | {avg_mfe:.3f}R | {'✓' if avg_mfe < 0.70 else '✗'} |
| SL-hit exit rate > 70% | > 70% | {_pct(sl_pct)} | {'✓' if sl_pct > 0.70 else '✗'} |
| Negative expectancy after costs | < $0 | ${exp_all:.3f} | {'✓' if exp_all < 0 else '✗'} |
| Avg MAE > Avg MFE (adverse > favorable) | MAE > MFE | {avg_mae:.3f}R vs {avg_mfe:.3f}R | {'✓' if avg_mae > avg_mfe else '✗'} |

### {verdict}

---

## Regime-Specific Edge

| Regime | OOS Exp$/trade | Positive? |
|--------|---------------|-----------|
{''.join(f"| {r} | ${v:.3f} | {'✅' if v > 0 else '❌'} |" + chr(10) for r, v in sorted(regime_exp.items(), key=lambda x: -x[1]))}
Best regime: **{best_regime}** (${best_exp:.3f}/trade)

{"✅ **" + best_regime + "** has positive expectancy — seeds the F6 regime gate in Session C." if best_exp > 0 else "⚠️ No regime shows positive expectancy with the current signal. F3 must improve entries before F6 will find a profitable regime."}

---

## Session C Recommended Scope

{"Based on S2 confirmation, the Session C work order is:" if s2_confirmed else "Reassess before Session C — S2 not confirmed."}

{"1. **F3 — Pullback entry**: when the TA bias crosses the NET threshold, arm a `limit_postonly` order at EMA9/EMA21 or nearest S/R level (already in `entry_order_type` config). Cancel if unfilled after 3 bars." if s2_confirmed else ""}
{"2. Re-run this walk-forward script after F3 is merged. Expectancy should turn positive." if s2_confirmed else ""}
{"3. **F8 — Auto MAE/MFE logging**: add `trade_excursions` table populated at close in `sl_tp_manager.py`. Can be done in parallel with F3." if s2_confirmed else ""}
{"4. **F6 — Regime gate**: if post-F3 walk-forward shows `" + best_regime + "` dominates positive expectancy, gate trades to that regime." if s2_confirmed else ""}
{"5. **F7 — Cost-aware threshold**: estimated round-trip cost < 25% of 1R target." if s2_confirmed else ""}
{"6. **Validation Gate** (Section 5 of `LOSS_DIAGNOSIS_AND_FIX_PLAN.md`): ≥30 paper trades, expectancy > 0 after costs, PF ≥ 1.3 OOS." if s2_confirmed else ""}

---

*Raw trade-level data (per-trade MAE_R, MFE_R, entry/exit prices, equity curves)
in `scripts/session_b_results.json`.*
"""

    Path(output_path).write_text(report, encoding="utf-8")
    print(f"Report written → {output_path}")


# ── main ──────────────────────────────────────────────────────────────────────

async def main() -> None:
    p = argparse.ArgumentParser(description="SESSION B: TA-only walk-forward backtest for HYPEUSDT")
    p.add_argument("--symbol", default="HYPEUSDT")
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--folds", type=int, default=6)
    p.add_argument("--slip-bps", type=float, default=15.0, dest="slip_bps")
    p.add_argument("--out", default="docs/SESSION_B_BACKTEST.md")
    p.add_argument("--no-1m", action="store_true", dest="no_1m",
                   help="Skip 1m fetch; use 1h H/L for MAE/MFE (faster)")
    p.add_argument("--cache", default="scripts/session_b_cache.json")
    args = p.parse_args()

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    end_dt = now
    start_dt = end_dt - timedelta(days=args.days)
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)

    cache_path = _ROOT / args.cache

    # ── load or fetch ─────────────────────────────────────────────────────────
    candles_1h: list[OHLCV] = []
    candles_1m: list[OHLCV] = []
    funding: list[tuple[datetime, float]] = []

    if cache_path.exists():
        print(f"Loading from cache: {cache_path}")
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        candles_1h = _rows_to_ohlcv(raw["klines_1h"], args.symbol, "1h")
        if raw.get("klines_1m") and not args.no_1m:
            candles_1m = _rows_to_ohlcv(raw["klines_1m"], args.symbol, "1m")
        funding = [
            (datetime.fromisoformat(r[0]), float(r[1]))
            for r in raw.get("funding", [])
        ]
        print(f"  1h: {len(candles_1h):,} | 1m: {len(candles_1m):,} | funding: {len(funding)}")
    else:
        print(f"Fetching {args.symbol} from Binance USDM ({args.days}d)…")
        rows_1h = await fetch_klines(args.symbol, "1h", start_ms, end_ms, "1h OHLCV")
        candles_1h = _rows_to_ohlcv(rows_1h, args.symbol, "1h")
        print(f"  → {len(candles_1h):,} 1h candles")

        rows_1m: list[list] = []
        if not args.no_1m:
            print("  Fetching 1m OHLCV (~60s)…")
            rows_1m = await fetch_klines(args.symbol, "1m", start_ms, end_ms, "1m OHLCV")
            candles_1m = _rows_to_ohlcv(rows_1m, args.symbol, "1m")
            print(f"  → {len(candles_1m):,} 1m candles")

        print("  Fetching funding rates…")
        funding = await fetch_funding(args.symbol, start_ms, end_ms)
        print(f"  → {len(funding)} funding events")

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({
            "klines_1h": rows_1h,
            "klines_1m": rows_1m,
            "funding": [(ft.isoformat(), fr) for ft, fr in funding],
        }, default=str), encoding="utf-8")
        print(f"  Cached → {cache_path}")

    if len(candles_1h) < WARMUP + 20:
        print(f"ERROR: only {len(candles_1h)} 1h candles, need ≥{WARMUP+20}. "
              f"Extend --days or check {args.symbol} availability on Binance USDM.")
        sys.exit(1)

    actual_start = candles_1h[0].open_time.strftime("%Y-%m-%d")
    actual_end = candles_1h[-1].open_time.strftime("%Y-%m-%d")
    print(f"Window: {actual_start} → {actual_end} ({len(candles_1h):,} bars, "
          f"{len(candles_1m):,} 1m bars)")

    # ── run folds ─────────────────────────────────────────────────────────────
    slip_frac = bps_to_frac(args.slip_bps)
    fold_defs = split_folds(start_dt, end_dt, args.folds)
    fold_results: list[dict] = []

    print(f"\nRunning {args.folds} OOS folds (TA-only, sentiment-neutralised)…")
    for fd in fold_defs:
        closes_window = [
            c.close for c in candles_1h
            if fd.test_start <= c.open_time <= fd.test_end
        ]
        regime = tag_regime(closes_window)

        result = run_fold(
            candles_1h=[c for c in candles_1h if c.open_time <= fd.test_end],
            candles_1m=candles_1m,
            funding=funding,
            fold_start=fd.test_start,
            fold_end=fd.test_end,
            slip_frac=slip_frac,
        )

        rec = {
            "fold": fd.index,
            "regime": regime,
            "test_start": fd.test_start.strftime("%Y-%m-%d"),
            "test_end": fd.test_end.strftime("%Y-%m-%d"),
            **{k: v for k, v in result.items() if k not in ("trades", "equity_curve")},
            "trades": result["trades"],
        }
        fold_results.append(rec)

        n = rec["total_trades"]
        print(f"  [{fd.index}] {regime:14s} {rec['test_start']}→{rec['test_end']} | "
              f"{n:3d} trades | win={_pct(rec['win_rate'])} | "
              f"exp=${rec['expectancy_usdt']:+.3f} | "
              f"MAE={rec['avg_mae_r']:.3f}R MFE={rec['avg_mfe_r']:.3f}R | "
              f"alpha={_pct(rec['alpha'])}")

    all_trades = [t for r in fold_results for t in r["trades"]]
    print(f"\nTotal OOS trades: {len(all_trades)}")

    # ── save JSON ─────────────────────────────────────────────────────────────
    results_path = _ROOT / "scripts" / "session_b_results.json"
    results_path.write_text(json.dumps({
        "symbol": args.symbol, "days": args.days,
        "actual_start": actual_start, "actual_end": actual_end,
        "folds": args.folds, "slip_bps": args.slip_bps,
        "fold_results": [{k: v for k, v in r.items() if k != "trades"} for r in fold_results],
        "all_trades": all_trades,
    }, indent=2, default=str), encoding="utf-8")
    print(f"JSON results → {results_path}")

    # ── write report ──────────────────────────────────────────────────────────
    write_report(
        symbol=args.symbol, days=args.days, folds_n=args.folds, slip_bps=args.slip_bps,
        fold_results=fold_results, all_trades=all_trades,
        total_1h=len(candles_1h), total_1m=len(candles_1m),
        actual_start=actual_start, actual_end=actual_end,
        output_path=str(_ROOT / args.out),
    )


if __name__ == "__main__":
    asyncio.run(main())
