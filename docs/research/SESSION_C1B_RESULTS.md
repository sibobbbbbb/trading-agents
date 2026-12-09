# SESSION C1b Simulation Report — HYPEUSDT

> **Generated:** 2026-06-11 18:46 UTC
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** 2025-12-13 to 2026-06-11 | 4,321 x 1h + 259,201 x 1m
> **Folds:** 12 expanding-window OOS | first 6 = unseen (~pre-session-B data)
> **Friction:** 15.0 bps slippage | 0.1% fee/fill | Binance funding events
> **Anti-overfitting:** 4 pre-registered variants, run once, no re-tuning after results.
> **Fold 0 policy: INCLUDED in all aggregates. No fold excluded.**

---

## Methodology

| Parameter | C1b value | C1 change |
|-----------|-----------|-----------|
| F2 runner TP | ORIGINAL TA signal TP | was hardcoded 2.1R (root cause of C1 failure) |
| F7 threshold | 50% of 1R | was 25% (was over-filtering ~95% of signals) |
| F2 partial level | +1.0R | unchanged |
| Folds | 12 | was 6 |
| Data window | 2025-12-13–2026-06-11 | was 90d |
| GO gate | PF>=1.3 AND exp>0.0 AND worst-fold DD<=25.0% | unchanged |

---

## Grid Aggregate — All 12 Folds

| Variant | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |
|---------|--------|------|-----------|-----|-------------|---------|
| V0-baseline | 215 | 33.0% | $-0.965 | 0.870 | 10.5% | NO-GO |
| V1-F2prime | 273 | 53.5% | $-0.699 | 0.865 | 11.5% | NO-GO |
| V2-V1+F6half | 273 | 53.5% | $-0.664 | 0.847 | 11.5% | NO-GO |
| V3-V2+F7-50pct | 273 | 53.1% | $-0.722 | 0.835 | 11.5% | NO-GO |

*WorstFoldDD = maximum per-fold drawdown across all 12 folds.*
*GO gate: PF >= 1.3 AND exp > 0.0 AND WorstFoldDD <= 25.0%*

---

## Grid Aggregate — First 6 Folds (Unseen Window)

| Variant | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |
|---------|--------|------|-----------|-----|-------------|---------|
| V0-baseline | 110 | 29.1% | $-2.067 | 0.732 | 10.5% | NO-GO |
| V1-F2prime | 143 | 52.4% | $-0.999 | 0.808 | 11.5% | NO-GO |
| V2-V1+F6half | 143 | 52.4% | $-1.056 | 0.773 | 11.5% | NO-GO |
| V3-V2+F7-50pct | 143 | 52.4% | $-1.056 | 0.773 | 11.5% | NO-GO |

*Folds 0–5 cover data before the original session-B window (~2025-12-13 to ~Mar 2026).*
*A variant that passes all-12 but fails first-6 is potentially overfit to the 90d session-B data.*

---

## Key C1b Findings

| Finding | Detail |
|---------|--------|
| 180d baseline worse than 90d | V0 PF=0.870 across 180d vs PF=0.987 in session-B 90d. The 90d window was a favourable stretch, not the representative norm. |
| Unseen window is worse | First-6-fold V0 PF=0.732 — substantially below the known window and below GO threshold. No overfit concern (nothing to overfit to). |
| V1 (orig TP runner) marginal improvement | V1 PF=0.865 vs C1's F2 PF=0.841. Fixing the 2.1R cap helps slightly, not enough. |
| Runner hold rate = 43.8% | Price that reaches +1R continues to original TA TP 44% of the time. Partial logic is mechanically sound; the problem is entry quality, not runner length. |
| F7(50%) effectively OFF | Only 1 signal gated across all 12 folds (0.4% of 273). RT cost is far below 50% of 1R for HYPEUSDT signals. F7 is not a useful lever. |
| Extra trades do not add edge | V1 extra vs V0: +58 trades (+27%). V1 PF (0.865) ≤ V0 PF (0.870). Faster turnover creates neutral-to-negative value. |

---

## Overfitting Assessment

| Variant | Overfitting assessment |
|---------|----------------------|
| V0-baseline | NO-GO on both windows |
| V1-F2prime | NO-GO on both windows |
| V2-V1+F6half | NO-GO on both windows |
| V3-V2+F7-50pct | NO-GO on both windows |

---

## Per-Fold Detail by Variant

### V0-baseline

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|
| 0 | chop | 2025-12-27→2026-01-10 | 15 | 26.7% | $-3.042 | 0.615 | 8.6% | -0.5% |
| 1 | trending_down | 2026-01-10→2026-01-24 | 15 | 33.3% | $-1.051 | 0.858 | 5.8% | 4.5% |
| 2 | trending_up | 2026-01-24→2026-02-07 | 23 | 30.4% | $-1.296 | 0.828 | 10.5% | -48.8% |
| 3 | trending_down | 2026-02-07→2026-02-20 | 15 | 20.0% | $-4.793 | 0.428 | 9.8% | -1.2% |
| 4 | trending_up | 2026-02-20→2026-03-06 | 22 | 27.3% | $-2.571 | 0.678 | 10.0% | -7.2% |
| 5 | trending_up | 2026-03-06→2026-03-20 | 20 | 35.0% | $-0.386 | 0.946 | 5.1% | -28.6% |
| 6 | trending_down | 2026-03-20→2026-04-03 | 16 | 25.0% | $-3.539 | 0.574 | 8.3% | 2.6% |
| 7 | trending_up | 2026-04-03→2026-04-17 | 17 | 29.4% | $-2.412 | 0.695 | 6.4% | -29.1% |
| 8 | trending_down | 2026-04-17→2026-05-01 | 11 | 54.5% | $5.175 | 1.920 | 2.6% | 14.0% |
| 9 | chop | 2026-05-01→2026-05-15 | 18 | 44.4% | $1.857 | 1.282 | 9.3% | -13.6% |
| 10 | trending_up | 2026-05-15→2026-05-28 | 25 | 32.0% | $-1.027 | 0.862 | 8.0% | -36.6% |
| 11 | trending_down | 2026-05-28→2026-06-11 | 18 | 44.4% | $2.932 | 1.467 | 4.6% | 9.8% |

### V1-F2prime

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | chop | 2025-12-27→2026-01-10 | 18 | 50.0% | $-2.050 | 0.627 | 7.1% | 0.2% | 50.0% |
| 1 | trending_down | 2026-01-10→2026-01-24 | 23 | 69.6% | $1.831 | 1.529 | 2.4% | 9.8% | 69.6% |
| 2 | trending_up | 2026-01-24→2026-02-07 | 29 | 44.8% | $-1.100 | 0.816 | 11.5% | -49.2% | 44.8% |
| 3 | trending_down | 2026-02-07→2026-02-20 | 15 | 53.3% | $-1.685 | 0.667 | 4.9% | 3.4% | 53.3% |
| 4 | trending_up | 2026-02-20→2026-03-06 | 32 | 53.1% | $-1.409 | 0.724 | 8.2% | -6.4% | 53.1% |
| 5 | trending_up | 2026-03-06→2026-03-20 | 26 | 46.2% | $-1.759 | 0.700 | 5.8% | -32.6% | 46.2% |
| 6 | trending_down | 2026-03-20→2026-04-03 | 18 | 38.9% | $-3.625 | 0.460 | 8.8% | 1.6% | 38.9% |
| 7 | trending_up | 2026-04-03→2026-04-17 | 24 | 50.0% | $-2.220 | 0.606 | 7.5% | -30.9% | 50.0% |
| 8 | trending_down | 2026-04-17→2026-05-01 | 17 | 58.8% | $-0.413 | 0.915 | 5.0% | 7.3% | 58.8% |
| 9 | chop | 2026-05-01→2026-05-15 | 23 | 69.6% | $2.268 | 1.618 | 4.9% | -12.1% | 69.6% |
| 10 | trending_up | 2026-05-15→2026-05-28 | 28 | 50.0% | $-0.414 | 0.925 | 7.2% | -34.9% | 50.0% |
| 11 | trending_down | 2026-05-28→2026-06-11 | 20 | 60.0% | $1.853 | 1.414 | 3.3% | 8.6% | 60.0% |

### V2-V1+F6half

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | chop | 2025-12-27→2026-01-10 | 18 | 50.0% | $-2.050 | 0.627 | 7.1% | 0.2% | 50.0% |
| 1 | trending_down | 2026-01-10→2026-01-24 | 23 | 69.6% | $0.923 | 1.534 | 1.2% | 8.3% | 69.6% |
| 2 | trending_up | 2026-01-24→2026-02-07 | 29 | 44.8% | $-1.100 | 0.816 | 11.5% | -49.2% | 44.8% |
| 3 | trending_down | 2026-02-07→2026-02-20 | 15 | 53.3% | $-0.837 | 0.672 | 2.5% | 5.1% | 53.3% |
| 4 | trending_up | 2026-02-20→2026-03-06 | 32 | 53.1% | $-1.409 | 0.724 | 8.2% | -6.4% | 53.1% |
| 5 | trending_up | 2026-03-06→2026-03-20 | 26 | 46.2% | $-1.759 | 0.700 | 5.8% | -32.6% | 46.2% |
| 6 | trending_down | 2026-03-20→2026-04-03 | 18 | 38.9% | $-1.835 | 0.460 | 4.5% | 5.3% | 38.9% |
| 7 | trending_up | 2026-04-03→2026-04-17 | 24 | 50.0% | $-2.220 | 0.606 | 7.5% | -30.9% | 50.0% |
| 8 | trending_down | 2026-04-17→2026-05-01 | 17 | 58.8% | $-0.197 | 0.918 | 2.5% | 8.3% | 58.8% |
| 9 | chop | 2026-05-01→2026-05-15 | 23 | 69.6% | $2.268 | 1.618 | 4.9% | -12.1% | 69.6% |
| 10 | trending_up | 2026-05-15→2026-05-28 | 28 | 50.0% | $-0.414 | 0.925 | 7.2% | -34.9% | 50.0% |
| 11 | trending_down | 2026-05-28→2026-06-11 | 20 | 60.0% | $0.934 | 1.425 | 1.7% | 6.9% | 60.0% |

### V3-V2+F7-50pct

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% | RgGate | CostGate/Sigs |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|--------|---------------|
| 0 | chop | 2025-12-27→2026-01-10 | 18 | 50.0% | $-2.050 | 0.627 | 7.1% | 0.2% | 50.0% | 0 | 0(0%/19) |
| 1 | trending_down | 2026-01-10→2026-01-24 | 23 | 69.6% | $0.923 | 1.534 | 1.2% | 8.3% | 69.6% | 0 | 0(0%/24) |
| 2 | trending_up | 2026-01-24→2026-02-07 | 29 | 44.8% | $-1.100 | 0.816 | 11.5% | -49.2% | 44.8% | 0 | 0(0%/29) |
| 3 | trending_down | 2026-02-07→2026-02-20 | 15 | 53.3% | $-0.837 | 0.672 | 2.5% | 5.1% | 53.3% | 0 | 0(0%/16) |
| 4 | trending_up | 2026-02-20→2026-03-06 | 32 | 53.1% | $-1.409 | 0.724 | 8.2% | -6.4% | 53.1% | 0 | 0(0%/33) |
| 5 | trending_up | 2026-03-06→2026-03-20 | 26 | 46.2% | $-1.759 | 0.700 | 5.8% | -32.6% | 46.2% | 0 | 0(0%/26) |
| 6 | trending_down | 2026-03-20→2026-04-03 | 18 | 38.9% | $-1.835 | 0.460 | 4.5% | 5.3% | 38.9% | 0 | 0(0%/19) |
| 7 | trending_up | 2026-04-03→2026-04-17 | 24 | 50.0% | $-2.220 | 0.606 | 7.5% | -30.9% | 50.0% | 0 | 0(0%/25) |
| 8 | trending_down | 2026-04-17→2026-05-01 | 17 | 58.8% | $-0.197 | 0.918 | 2.5% | 8.3% | 58.8% | 0 | 0(0%/18) |
| 9 | chop | 2026-05-01→2026-05-15 | 23 | 65.2% | $1.586 | 1.380 | 6.3% | -13.6% | 65.2% | 0 | 1(4%/25) |
| 10 | trending_up | 2026-05-15→2026-05-28 | 28 | 50.0% | $-0.414 | 0.925 | 7.2% | -34.9% | 50.0% | 0 | 0(0%/29) |
| 11 | trending_down | 2026-05-28→2026-06-11 | 20 | 60.0% | $0.934 | 1.425 | 1.7% | 6.9% | 60.0% | 0 | 0(0%/21) |

---

## Runner Hold Rate

*Runner hold rate = fraction of partial-triggered trades where the runner reached the original TA TP.*
*A low rate (< 30%) means: price reaches +1R, partial fires, then price reverses to breakeven SL.*
*In V1/V2/V3, runner TP = original TA signal TP (not 2.1R cap). A low rate here means*
*the TA signal's own TP is rarely reached after a partial — directional quality is insufficient.*

| Variant | Partial-triggered | Runner→TA-TP | Runner→BE-SL | Hold rate |
|---------|------------------|-------------|-------------|-----------|
| V0-baseline | N/A | N/A | N/A | N/A |
| V1-F2prime | 146 | 64 | 82 | 43.8% |
| V2-V1+F6half | 146 | 64 | 82 | 43.8% |
| V3-V2+F7-50pct | 145 | 64 | 81 | 44.1% |

---

## Bonus Trade Analysis

*Bonus trades: V1/V2/V3 trade open_time falls within a V0 occupied interval [v0_open, v0_close).*
*Definition includes concurrent entries (both V0 and V1 enter at the same bar, so "Bonus" is a*
*superset). True extra-trade count = V1 total − V0 total = 273 − 215 = 58 trades.*
*"Sequential" = opens strictly outside all V0 intervals (V0 completely vacant at that bar = 21 trades).*

| Variant | Seq-Trades | Seq-Exp$/T | Seq-PF | Bonus-Trades | Bonus-Exp$/T | Bonus-PF |
|---------|-----------|-----------|--------|-------------|-------------|---------|
| V0-baseline | N/A | N/A | N/A | N/A | N/A | N/A |
| V1-F2prime | 21 | $-5.147 | 0.300 | 252 | $-0.328 | 0.934 |
| V2-V1+F6half | 21 | $-4.848 | 0.262 | 252 | $-0.316 | 0.924 |
| V3-V2+F7-50pct | 21 | $-4.840 | 0.263 | 252 | $-0.379 | 0.910 |

*Net: 58 true-extra trades in V1. V1 overall PF (0.865) ≤ V0 PF (0.870) — extra trades do not add edge.*

---

## C1b.2 — ta_plus_llm Decision Arm Comparison

This task requires the full LangGraph pipeline (Postgres + Redis + LLM API) on the VM.

**Status: VM execution required — not feasible in this local simulation session.**

V0 ta_only results for the last 2 fold windows (comparison baseline):

| Fold | Regime | Trades | Win% | Exp$/trade | PF |
|------|--------|--------|------|-----------|-----|
| 10 | trending_up | 25 | 32.0% | $-1.027 | 0.862 |
| 11 | trending_down | 18 | 44.4% | $2.932 | 1.467 |

To run on VM:
```bash
# Requires DECISION_ARM=ta_plus_llm, Postgres + Redis active, sentiment cache populated
python -m backtest.walkforward --symbol HYPEUSDT --folds 2 --days 28
```

Expected comparison table (fill in after VM run):

| Arm | Folds | Trades | Win% | Exp$/trade | MAE_R | MFE_R |
|-----|-------|--------|------|-----------|-------|-------|
| ta_only (C1b V0 last-2) | 10–11 | — | — | — | — | — |
| ta_plus_llm (VM) | last-2 | — | — | — | — | — |

If infeasible, state explicitly: "infeasible — [reason]". Do NOT silently omit.


---

## VERDICT: NO-GO for C2

No variant passes all GO gates on both the full 12-fold and first-6-fold (unseen) windows. Best all-12: **V0-baseline**.

**Failed gate criteria:**
- PF = 0.870 < 1.3 (best all-12: V0-baseline)
- Expectancy = $-0.965 <= 0.0

**Diagnosis:**
- V1 generates 58 extra (bonus) trades vs V0; bonus-trade exp = $-0.328 (drag).
- V1 PF (0.865) <= V0 PF (0.870). Exit engineering cannot extract edge the TA signal does not have.

---

### Edge Assessment

No variant achieves GO on any complete fold window. Exit engineering alone is insufficient. **Recommended:** redesign the entry signal (F3) or reconsider whether HYPEUSDT TA edge is robust enough for this strategy. Do NOT proceed to C2 (live implementation).

Do NOT proceed to live-code implementation (C2) based on these results.


---

*Raw JSON: `scripts/session_c1b_results.json`*
*Reproduce: `python -m scripts.session_c1b_simulate`*
