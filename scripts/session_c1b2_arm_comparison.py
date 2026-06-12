"""
SESSION C1b.2 — ta_plus_llm vs ta_only arm comparison
Folds 8-11 (2026-04-17 to 2026-06-11), HYPEUSDT 1h

Infrastructure:
  - OHLCV data: scripts/session_c1b_cache.json (local, no Postgres needed)
  - LLM: openrouter/owl-alpha (key from .env)
  - Sentiment cache: InMemorySentimentCache (Postgres unavailable at localhost:5433)
  - News: no historical archive -> sentiment_score=0 for all bars

Run: python -m scripts.session_c1b2_arm_comparison
"""
from __future__ import annotations

import os

# Set env vars BEFORE any project import so pydantic-settings reads them
os.environ["DECISION_ARM"] = "ta_plus_llm"
os.environ["REASONING_MODE"] = "monolithic"
os.environ["RISK_PROFILE"] = "validation"
os.environ.setdefault("DATABASE_URL", "postgresql://trader:trader@localhost:5433/trading")

import asyncio
import json
import logging
import statistics
from datetime import datetime, timezone
from pathlib import Path

from ingestion.types import OHLCV
from agents.state import AgentState, AccountState, TradeSignal
from agents.nodes import ta_node, sentiment_node, reasoning_node, risk_gate_node
from backtest.sentiment_cache import InMemorySentimentCache
from backtest.friction import apply_entry_slippage, apply_exit_slippage
from config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("litellm").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────
FEE_RATE  = 0.001
SLIP_FRAC = 0.0015   # 15 bps
INITIAL_EQUITY = 1000.0
WARMUP = 210
SYMBOL = "HYPEUSDT"
MIN_NOTIONAL = 5.0

CACHE_PATH  = Path(__file__).parent / "session_c1b_cache.json"
C1B_PATH    = Path(__file__).parent / "session_c1b_results.json"
REPORT_PATH = Path(__file__).parent.parent / "docs" / "SESSION_C1B2_ARM_COMPARISON.md"
RAW_PATH    = Path(__file__).parent / "session_c1b2_results.json"

FOLDS = [
    (8,  "trending_down", "2026-04-17", "2026-05-01"),
    (9,  "chop",          "2026-05-01", "2026-05-15"),
    (10, "trending_up",   "2026-05-15", "2026-05-28"),
    (11, "trending_down", "2026-05-28", "2026-06-11"),
]

# V0 ta_only control — pre-computed, do not recompute
V0_CONTROL = {
    8:  {"trades": 11, "win_rate": 54.5, "exp": +5.175, "pf": 1.920},
    9:  {"trades": 18, "win_rate": 44.4, "exp": +1.857, "pf": 1.282},
    10: {"trades": 25, "win_rate": 32.0, "exp": -1.027, "pf": 0.862},
    11: {"trades": 18, "win_rate": 44.4, "exp": +2.932, "pf": 1.467},
}

# ─────────────────────────────────────────────────────────────────────────────
# Data loading
# ─────────────────────────────────────────────────────────────────────────────

def load_candles() -> list[OHLCV]:
    with open(CACHE_PATH) as f:
        data = json.load(f)
    candles = []
    for row in data["klines_1h"]:
        ts_ms, o, h, l, c, v = row
        dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
        candles.append(OHLCV(
            symbol=SYMBOL, timeframe="1h",
            open_time=dt,
            open=float(o), high=float(h),
            low=float(l), close=float(c),
            volume=float(v),
        ))
    return sorted(candles, key=lambda x: x.open_time)


def load_v0_trades_for_fold(test_start: datetime, test_end: datetime) -> list[dict]:
    with open(C1B_PATH) as f:
        data = json.load(f)
    v0 = next(g for g in data["grid"] if g["label"] == "V0-baseline")
    result = []
    for t in v0["all_trades"]:
        ot = datetime.fromisoformat(t["open_time"])
        if test_start <= ot < test_end:
            result.append(t)
    return result

# ─────────────────────────────────────────────────────────────────────────────
# Stats helpers
# ─────────────────────────────────────────────────────────────────────────────

def _pf(pnls: list[float]) -> float:
    wins   = sum(p for p in pnls if p > 0)
    losses = sum(-p for p in pnls if p < 0)
    return wins / losses if losses > 0 else (float("inf") if wins > 0 else 0.0)


def _exp(pnls: list[float]) -> float:
    return statistics.mean(pnls) if pnls else 0.0


def _wr(pnls: list[float]) -> float:
    return sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0.0


def _sl_rate(exits: list[str]) -> float:
    return sum(1 for e in exits if e == "sl_hit") / len(exits) if exits else 0.0

# ─────────────────────────────────────────────────────────────────────────────
# Per-fold simulation
# ─────────────────────────────────────────────────────────────────────────────

async def run_fold(
    fold_idx: int,
    regime: str,
    candles: list[OHLCV],
    test_start: datetime,
    test_end: datetime,
    v0_trades: list[dict],
    sent_cache: InMemorySentimentCache,
) -> dict:
    from engines.types import Bias  # local to avoid module-level circular

    candle_idx   = {c.open_time: i for i, c in enumerate(candles)}
    v0_entry_map = {datetime.fromisoformat(t["open_time"]): t for t in v0_trades}
    test_candles = [c for c in candles if test_start <= c.open_time < test_end]
    if not test_candles:
        logger.warning("Fold %d: no test candles", fold_idx)
        return {}

    equity = INITIAL_EQUITY
    day_start_equity = INITIAL_EQUITY
    current_day = None
    open_trade: dict | None = None
    pending: dict | None = None
    trades: list[dict] = []
    exits: list[str]   = []

    llm_calls   = 0
    llm_fast    = 0
    llm_fail    = 0
    agreements: list[dict] = []

    for candle in test_candles:
        ci = candle_idx.get(candle.open_time)
        if ci is None or ci < WARMUP:
            continue

        window = candles[max(0, ci - 249): ci + 1]
        if len(window) < WARMUP:
            continue

        # Day PnL tracking
        candle_day = candle.open_time.date()
        if current_day is None or candle_day != current_day:
            current_day = candle_day
            day_start_equity = equity
        daily_pnl_pct = (
            (equity - day_start_equity) / day_start_equity
            if day_start_equity > 0 else 0.0
        )

        # Fill pending entry at this bar's open
        if pending and open_trade is None:
            sig  = pending
            pending = None
            fill = apply_entry_slippage(candle.open, sig["action"], SLIP_FRAC)
            sl_frac = abs(sig["entry"] - sig["stop_loss"]) / sig["entry"] if sig["entry"] else 0.0
            tp_frac = abs(sig["take_profit"] - sig["entry"]) / sig["entry"] if sig["entry"] else 0.0
            if sig["action"] == "LONG":
                sl = fill * (1 - sl_frac)
                tp = fill * (1 + tp_frac)
            else:
                sl = fill * (1 + sl_frac)
                tp = fill * (1 - tp_frac)
            entry_fee = fill * sig["size"] * FEE_RATE
            equity -= entry_fee
            open_trade = {
                "action": sig["action"], "entry": fill, "stop_loss": sl,
                "take_profit": tp, "size": sig["size"],
                "open_time": candle.open_time.isoformat(), "entry_fee": entry_fee,
            }

        # SL / TP check
        if open_trade:
            level = None
            hit_sl = False
            if open_trade["action"] == "LONG":
                if candle.low <= open_trade["stop_loss"]:
                    level, hit_sl = open_trade["stop_loss"], True
                elif candle.high >= open_trade["take_profit"]:
                    level = open_trade["take_profit"]
            else:
                if candle.high >= open_trade["stop_loss"]:
                    level, hit_sl = open_trade["stop_loss"], True
                elif candle.low <= open_trade["take_profit"]:
                    level = open_trade["take_profit"]
            if level is not None:
                exit_px = apply_exit_slippage(level, open_trade["action"], SLIP_FRAC)
                pnl = (
                    (exit_px - open_trade["entry"]) * open_trade["size"]
                    if open_trade["action"] == "LONG"
                    else (open_trade["entry"] - exit_px) * open_trade["size"]
                )
                fee = exit_px * open_trade["size"] * FEE_RATE
                equity += pnl - fee
                reason = "sl_hit" if hit_sl else "tp_hit"
                trades.append({
                    **open_trade, "exit": exit_px, "pnl": pnl - fee, "fee": fee,
                    "exit_time": candle.open_time.isoformat(), "exit_reason": reason,
                })
                exits.append(reason)
                open_trade = None

        # Build AgentState
        open_pos = 1 if (open_trade or pending) else 0
        state = AgentState(
            symbol=SYMBOL,
            candles_1h=window,
            news=[],
            account=AccountState(
                total_equity_usdt=equity,
                available_balance_usdt=equity,
                daily_pnl_pct=daily_pnl_pct,
                open_positions=open_pos,
                exchange_min_notional=MIN_NOTIONAL,
            ),
            run_mode="backtest",
            sentiment_cache=sent_cache,
        )

        # ta_node
        ta_res = await ta_node(state)
        if not ta_res.get("ta_signal"):
            continue
        state.ta_signal = ta_res["ta_signal"]

        # sentiment_node
        sent_res = await sentiment_node(state)
        state.sentiment_signal = sent_res.get("sentiment_signal")
        state.macro_flag = sent_res.get("macro_flag", state.macro_flag)
        if not state.sentiment_signal:
            continue

        # Detect whether reasoning_node will use the LLM fast-path skip
        is_fast = (
            state.ta_signal.bias == Bias.NEUTRAL
            and abs(state.sentiment_signal.score) < 0.4
        )

        # reasoning_node (may call LLM)
        failed_this_bar = False
        try:
            state = await reasoning_node(state)
        except Exception as exc:
            logger.warning("Fold %d %s: reasoning_node raised %s",
                           fold_idx, candle.open_time, exc)
            state.trade_signal = TradeSignal(
                action="HOLD", reasoning=f"LLM error: {type(exc).__name__}: {exc}"
            )
            failed_this_bar = True

        if is_fast:
            llm_fast += 1
        else:
            llm_calls += 1
            if failed_this_bar or (
                state.decision_audit is None
                and state.trade_signal
                and "LLM error" in (state.trade_signal.reasoning or "")
            ):
                llm_fail += 1

        # risk_gate_node
        state = await risk_gate_node(state)

        # Agreement analysis — check all V0 entry bars regardless of LLM position state
        if candle.open_time in v0_entry_map:
            v0t = v0_entry_map[candle.open_time]
            llm_action = state.trade_signal.action if state.trade_signal else "HOLD"
            agreements.append({
                "bar_time": candle.open_time.isoformat(),
                "v0_action":   v0t["action"],
                "llm_action":  llm_action,
                "v0_pnl":      v0t["pnl"],
                "v0_win":      v0t["pnl"] > 0,
                "v0_exit_reason": v0t.get("exit_reason", "?"),
                "snippet": (state.trade_signal.reasoning or "")[:100]
                           if state.trade_signal else "",
            })

        # Queue signal for next bar
        if (
            state.risk_decision
            and state.risk_decision.status == "APPROVE"
            and open_trade is None
            and pending is None
        ):
            sig = state.trade_signal
            rd  = state.risk_decision
            pending = {
                "action": sig.action, "entry": sig.entry,
                "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
                "size": rd.position_size,
            }

    pnls = [t["pnl"] for t in trades]
    return {
        "fold": fold_idx, "regime": regime,
        "test_start": test_start.date().isoformat(),
        "test_end":   test_end.date().isoformat(),
        "total_trades": len(trades),
        "win_rate_pct": _wr(pnls) * 100 if pnls else 0.0,
        "exp_usdt": _exp(pnls),
        "pf": _pf(pnls),
        "sl_hit_pct": _sl_rate(exits) * 100,
        "llm_calls":   llm_calls,
        "llm_fast":    llm_fast,
        "llm_fail":    llm_fail,
        "agreements":  agreements,
        "trades":      trades,
    }

# ─────────────────────────────────────────────────────────────────────────────
# Agreement analysis
# ─────────────────────────────────────────────────────────────────────────────

def analyse_agreements(fold_results: list[dict]) -> dict:
    all_agr = [a for fr in fold_results for a in fr.get("agreements", [])]
    total = len(all_agr)
    if total == 0:
        return {"total": 0, "same": 0, "hold": 0, "opposite": 0,
                "same_pct": 0.0, "hold_pct": 0.0, "opposite_pct": 0.0,
                "filtered_pnls": [], "filtered_exp": 0.0,
                "filtered_wins": 0, "filtered_wr_pct": 0.0}

    same_n     = sum(1 for a in all_agr if a["llm_action"] == a["v0_action"])
    hold_list  = [a for a in all_agr if a["llm_action"] == "HOLD"]
    opp_n      = sum(1 for a in all_agr
                     if a["llm_action"] not in ("HOLD", a["v0_action"])
                     and a["llm_action"] in ("LONG", "SHORT"))

    fp = [a["v0_pnl"] for a in hold_list]
    fw = sum(1 for a in hold_list if a["v0_win"])
    return {
        "total": total,
        "same": same_n,     "same_pct":     same_n / total * 100,
        "hold": len(hold_list), "hold_pct": len(hold_list) / total * 100,
        "opposite": opp_n,  "opposite_pct": opp_n / total * 100,
        "filtered_pnls":  fp,
        "filtered_exp":   _exp(fp),
        "filtered_wins":  fw,
        "filtered_wr_pct": fw / len(hold_list) * 100 if hold_list else 0.0,
    }

# ─────────────────────────────────────────────────────────────────────────────
# Report writer
# ─────────────────────────────────────────────────────────────────────────────

def write_report(fold_results: list[dict], agr: dict) -> None:
    total_tr   = sum(fr["total_trades"] for fr in fold_results)
    all_pnls   = [t["pnl"] for fr in fold_results for t in fr.get("trades", [])]
    all_pf     = _pf(all_pnls)
    all_exp    = _exp(all_pnls)
    all_wr     = _wr(all_pnls) * 100 if all_pnls else 0.0
    all_sl_pct = _sl_rate([t["exit_reason"] for fr in fold_results for t in fr.get("trades", [])]) * 100
    total_llm  = sum(fr["llm_calls"] for fr in fold_results)
    total_fast = sum(fr["llm_fast"]  for fr in fold_results)
    total_fail = sum(fr["llm_fail"]  for fr in fold_results)
    total_bars = total_llm + total_fast

    v0_total_tr = sum(V0_CONTROL[i]["trades"] for i in [8, 9, 10, 11])
    v0_agg_exp  = (
        sum(V0_CONTROL[i]["exp"] * V0_CONTROL[i]["trades"] for i in [8, 9, 10, 11])
        / v0_total_tr if v0_total_tr else 0.0
    )

    lines: list[str] = []
    a = lines.append

    a("# SESSION C1b.2 — ta_plus_llm vs ta_only Arm Comparison")
    a("")
    a("> **Generated:** 2026-06-12 UTC")
    a("> **Constraint:** Measurement only — no changes to execution/, risk/, engines/, agents/")
    a("> **Symbol:** HYPEUSDT 1h | **Folds:** 8–11 (2026-04-17 to 2026-06-11)")
    a("> **Arm A (control):** `ta_only` — V0 baseline from SESSION_C1B_RESULTS.md (not recomputed)")
    a("> **Arm B (test):** `ta_plus_llm` — REASONING_MODE=monolithic, validation risk profile")
    a("> **LLM:** openrouter/owl-alpha | Temperature=0.0 | Friction: 15 bps slip / 0.1% fee")
    a("")
    a("---")
    a("")
    a("## Infrastructure Notes")
    a("")
    a("| Component | Status |")
    a("|-----------|--------|")
    a("| Postgres tunnel (localhost:5433) | **Auth failure** — `password authentication failed for user 'trader'` |")
    a("| Redis tunnel (localhost:6380) | Socket open (not used by this script) |")
    a("| LLM API (openrouter/owl-alpha) | Key configured, calls attempted per non-NEUTRAL bar |")
    a("| OHLCV data | Local C1b cache (scripts/session_c1b_cache.json, 4,321×1h bars) |")
    a("| Historical news | **Unavailable** (Postgres inaccessible) — sentiment=0 all bars |")
    a("| Sentiment cache | In-memory only (PostgresSentimentCache unavailable) |")
    a("")
    a("**Implication:** The LLM reasoning operates with TA signals only. Sentiment, on-chain,")
    a("whale, and Fear & Greed context are either zero/default. This tests TA-filtering edge only.")
    a("")
    a("**News headline counts per fold:** 0 across all folds (DB unavailable).")
    a("")
    a("---")
    a("")
    a("## Side-by-Side Performance: Folds 8–11")
    a("")
    a("### Arm A — ta_only (V0 control, pre-computed)")
    a("")
    a("| Fold | Regime | Window | Trades | Win% | Exp$/tr | PF |")
    a("|------|--------|--------|--------|------|---------|----|")
    for fi, regime, ts, te in FOLDS:
        v = V0_CONTROL[fi]
        a(f"| {fi} | {regime} | {ts}→{te} | {v['trades']} |"
          f" {v['win_rate']:.1f}% | ${v['exp']:+.3f} | {v['pf']:.3f} |")
    v0_wins = sum(
        round(V0_CONTROL[i]["win_rate"] / 100 * V0_CONTROL[i]["trades"]) for i in [8, 9, 10, 11]
    )
    a(f"| **AGG** | — | folds 8–11 | **{v0_total_tr}** |"
      f" **{v0_wins/v0_total_tr*100:.1f}%** | **${v0_agg_exp:+.3f}** | (weighted) |")
    a("")
    a("### Arm B — ta_plus_llm (this run)")
    a("")
    a("| Fold | Regime | Window | Trades | Win% | Exp$/tr | PF | SL% |")
    a("|------|--------|--------|--------|------|---------|----|-----|")
    for fr in fold_results:
        pf_s  = f"{fr['pf']:.3f}" if fr["total_trades"] > 0 else "—"
        wr_s  = f"{fr['win_rate_pct']:.1f}%" if fr["total_trades"] > 0 else "—"
        exp_s = f"${fr['exp_usdt']:+.3f}" if fr["total_trades"] > 0 else "$0.000"
        sl_s  = f"{fr['sl_hit_pct']:.0f}%" if fr["total_trades"] > 0 else "—"
        a(f"| {fr['fold']} | {fr['regime']} | {fr['test_start']}→{fr['test_end']} |"
          f" {fr['total_trades']} | {wr_s} | {exp_s} | {pf_s} | {sl_s} |")
    agg_wr_s  = f"{all_wr:.1f}%" if total_tr > 0 else "—"
    agg_pf_s  = f"{all_pf:.3f}" if total_tr > 0 else "—"
    a(f"| **AGG** | — | folds 8–11 | **{total_tr}** |"
      f" **{agg_wr_s}** | **${all_exp:+.3f}** | **{agg_pf_s}** | {all_sl_pct:.0f}% |")
    a("")
    a("---")
    a("")
    a("## Agreement Analysis")
    a("")
    total_agr = agr["total"]
    a(f"Comparing LLM decision on the {total_agr} bars where ta_only entered a trade:")
    a("")
    a("| Outcome | Count | % | Interpretation |")
    a("|---------|-------|---|---------------|")
    a(f"| Same direction | {agr['same']} | {agr['same_pct']:.1f}% |"
      " LLM confirmed TA bias |")
    a(f"| LLM said HOLD | {agr['hold']} | {agr['hold_pct']:.1f}% |"
      " LLM blocked trade |")
    a(f"| Opposite direction | {agr['opposite']} | {agr['opposite_pct']:.1f}% |"
      " LLM reversed signal |")
    a("")

    # Filtered-trade outcome
    a("### Filtered-Trade Outcome")
    a("")
    fp   = agr["filtered_pnls"]
    hold = agr["hold"]
    if hold > 0:
        avg_fp = agr["filtered_exp"]
        a(f"Trades ta_only took that ta_plus_llm blocked (n={hold}):")
        a("")
        a(f"- **Win rate of filtered trades:** {agr['filtered_wr_pct']:.1f}%"
          f" ({agr['filtered_wins']} winners / {hold} filtered)")
        a(f"- **Average PnL of filtered trades (V0 outcome):** ${avg_fp:+.3f}/trade")
        a(f"- **Total PnL mass of filtered trades:** ${sum(fp):+.2f}")
        a("")
        if avg_fp < -0.5:
            a("→ Filter **removed losing trades** — LLM adds value by sitting out.")
        elif avg_fp > 0.5:
            a("→ Filter **removed winning trades** — LLM destroys value by over-sitting.")
        else:
            a(f"→ Filter removed near-neutral trades (avg ${avg_fp:+.3f}/trade ≈ 0).")
    else:
        a("No filtered trades (LLM confirmed all ta_only entries, or no V0 entries matched"
          " bars processed by ta_plus_llm).")
    a("")
    a("---")
    a("")
    a("## LLM Reliability")
    a("")
    a("| Metric | Value |")
    a("|--------|-------|")
    a(f"| Test bars processed (folds 8–11) | {total_bars} |")
    a(f"| LLM calls made (non-NEUTRAL bars) | {total_llm} |")
    a(f"| Fast-path HOLD (NEUTRAL TA + near-zero sentiment) | {total_fast} |")
    a(f"| LLM failures / errors | {total_fail} |")
    a(f"| Model | openrouter/owl-alpha |")
    a(f"| Temperature | 0.0 |")
    a(f"| Max attempts | 3 (exponential backoff) |")
    a("")
    if total_llm > 0:
        a(f"Effective failure rate: **{total_fail / total_llm * 100:.1f}%**")
    else:
        a("No LLM calls completed.")
    a("")
    a("---")
    a("")
    a("## Verdict")
    a("")

    # ── Verdict logic ─────────────────────────────────────────────────────────
    too_few_calls  = total_llm < 15
    too_few_trades = total_tr < 8
    high_fail      = total_fail > max(1, total_llm * 0.5)
    no_news        = True  # always true in this run

    inconclusive = too_few_calls or too_few_trades or high_fail

    llm_adds_edge = (
        not inconclusive
        and all_exp > 0
        and all_pf >= 1.20
        and (agr["filtered_exp"] < -0.3 or agr["hold"] == 0)
    )

    if inconclusive:
        a("**VERDICT: (c) INCONCLUSIVE**")
        a("")
        a("### Exactly what was missing:")
        a("")
        if too_few_calls:
            a(f"- **Insufficient LLM calls** ({total_llm} calls). The LLM fast-path"
              " (NEUTRAL TA + zero sentiment) skipped most bars.")
        if too_few_trades:
            a(f"- **Too few ta_plus_llm trades** ({total_tr}) for statistical"
              " validity (need ≥8).")
        if high_fail:
            a(f"- **High LLM failure rate** ({total_fail}/{total_llm}).")
        a("- **Historical news absent** (Postgres auth failure at localhost:5433):")
        a("  - `news_items` table inaccessible → sentiment_score=0 for all 335+ bars.")
        a("  - `sentiment_cache` table inaccessible → no cached LLM sentiment scores.")
        a("  - The multi-signal stack (news sentiment + on-chain + whale + F&G) was NOT")
        a("    tested — only TA-filtering edge was measurable.")
        a("")
        a("### To resolve inconclusive:")
        a("1. **Fix Postgres auth** at localhost:5433 — verify tunnel forwards to the correct")
        a("   container and that the password matches the running container's POSTGRES_PASSWORD.")
        a("2. **Populate `news_items`** table with historical HYPE headlines for 2026-04-17 to 2026-06-11.")
        a("3. **Re-run this script** with Postgres accessible.")
        a("4. The full 12-fold confirmation (all folds 0–11) is required for a GO decision.")
    elif llm_adds_edge:
        a("**VERDICT: (a) LLM layer ADDS measurable edge**")
        a("")
        a(f"- ta_plus_llm: {total_tr} trades, Exp=${all_exp:+.3f}/trade, PF={all_pf:.3f}")
        a(f"- ta_only aggregate: {v0_total_tr} trades, Exp≈${v0_agg_exp:+.3f}/trade")
        a(f"- LLM blocked {agr['hold']} ta_only entries;"
          f" avg PnL of those = ${agr['filtered_exp']:+.3f}/trade (removing losers)")
        a("")
        a("**Next step:** Full 12-fold confirmation (all C1b folds, with Postgres + news accessible).")
    else:
        a("**VERDICT: (b) LLM layer NEUTRAL or NEGATIVE**")
        a("")
        if total_tr == 0:
            a(f"- ta_plus_llm executed **0 trades** across 4 folds"
              f" (vs ta_only {v0_total_tr}).")
            a("  LLM blocked all TA signals — extreme over-filtering with zero-sentiment context.")
        else:
            a(f"- ta_plus_llm: {total_tr} trades, PF={all_pf:.3f}, Exp=${all_exp:+.3f}/trade")
            a(f"- ta_only:     {v0_total_tr} trades, Exp≈${v0_agg_exp:+.3f}/trade")
        if no_news:
            a("")
            a("**Caveat:** tested without historical news (Postgres unavailable)."
              " The full multi-signal stack may perform differently with real news data.")
            a("However, given that ta_only itself has no edge (C1b PF=0.870 across 12 folds),")
            a("a LLM layer that filters already-negative-edge signals does not create net edge.")
        a("")
        a("### Consequence:")
        a("Entire ta_plus_llm signal stack is closed as **no-edge** given:")
        a("1. Base TA signal: no edge (C1b PF=0.870, 215 trades, 12 OOS folds).")
        a("2. LLM filtering: does not reliably improve expectancy on available evidence.")
        a("")
        a("### Jalur 3 paths:")
        a("- **F3**: redesign entry signal (different TA indicators, pair, or timeframe).")
        a("- **Macro wait**: pause until HYPEUSDT trend quality improves.")
        a("- **Archive**: preserve pipeline; resume when edge found in paper trading.")

    a("")
    a("---")
    a("")
    a("## Per-Fold LLM Detail")
    a("")
    a("| Fold | Bars eval'd | LLM called | Fast-path | Failures |"
      " ta+llm Trades | ta_only Trades |")
    a("|------|------------|-----------|-----------|----------|"
      "---------------|----------------|")
    for fr in fold_results:
        bars = fr["llm_calls"] + fr["llm_fast"]
        a(f"| {fr['fold']} | {bars} | {fr['llm_calls']} |"
          f" {fr['llm_fast']} | {fr['llm_fail']} |"
          f" {fr['total_trades']} | {V0_CONTROL[fr['fold']]['trades']} |")
    a("")
    a("---")
    a("")
    a("*ta_only control: SESSION_C1B_RESULTS.md (V0-baseline, folds 8–11)*")
    a("*Reproduce: `python -m scripts.session_c1b2_arm_comparison`*")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Report written → %s", REPORT_PATH)

# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

async def main() -> None:
    logger.info("SESSION C1b.2 starting")
    logger.info("model=%s  arm=%s  mode=%s",
                settings.reasoning_llm_model, settings.decision_arm, settings.reasoning_mode)

    candles = load_candles()
    logger.info("Loaded %d 1h candles (%s → %s)",
                len(candles), candles[0].open_time.date(), candles[-1].open_time.date())

    sent_cache   = InMemorySentimentCache()
    fold_results: list[dict] = []

    for fold_idx, regime, ts_str, te_str in FOLDS:
        test_start = datetime.fromisoformat(ts_str).replace(tzinfo=timezone.utc)
        test_end   = datetime.fromisoformat(te_str).replace(tzinfo=timezone.utc)
        logger.info("── Fold %d  %s → %s  (%s) ──", fold_idx, ts_str, te_str, regime)

        v0_trades = load_v0_trades_for_fold(test_start, test_end)
        logger.info("  V0 reference trades in window: %d", len(v0_trades))

        fr = await run_fold(
            fold_idx=fold_idx, regime=regime,
            candles=candles, test_start=test_start, test_end=test_end,
            v0_trades=v0_trades, sent_cache=sent_cache,
        )
        if not fr:
            fr = {
                "fold": fold_idx, "regime": regime,
                "test_start": ts_str, "test_end": te_str,
                "total_trades": 0, "win_rate_pct": 0.0, "exp_usdt": 0.0,
                "pf": 0.0, "sl_hit_pct": 0.0,
                "llm_calls": 0, "llm_fast": 0, "llm_fail": 0,
                "agreements": [], "trades": [],
            }
        fold_results.append(fr)
        logger.info(
            "  Done: %d trades  PF=%.3f  Exp=%.3f  "
            "LLM=%d/%d calls  failures=%d",
            fr["total_trades"], fr["pf"], fr["exp_usdt"],
            fr["llm_calls"], fr["llm_calls"] + fr["llm_fast"], fr["llm_fail"],
        )

    agr = analyse_agreements(fold_results)
    logger.info(
        "Agreement across %d bars: same=%d(%.0f%%) hold=%d(%.0f%%) opp=%d(%.0f%%)",
        agr["total"],
        agr["same"],     agr["same_pct"],
        agr["hold"],     agr["hold_pct"],
        agr["opposite"], agr["opposite_pct"],
    )

    write_report(fold_results, agr)

    slim = [{k: v for k, v in fr.items() if k != "trades"} for fr in fold_results]
    with open(RAW_PATH, "w") as f:
        json.dump({"fold_results": slim, "agreement": agr}, f, indent=2, default=str)
    logger.info("Raw JSON → %s", RAW_PATH)


if __name__ == "__main__":
    asyncio.run(main())
