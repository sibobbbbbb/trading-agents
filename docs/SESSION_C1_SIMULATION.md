# SESSION C1 Simulation Report — HYPEUSDT Fix Grid

> **Generated:** 2026-06-11 18:05 UTC
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** 2026-03-13 to 2026-06-11 | 2,161 x 1h + 129,601 x 1m
> **Friction:** 15.0 bps slippage | 0.1% fee/fill | Binance funding events
> **Fold 0 policy: INCLUDED in all aggregates. No fold excluded.**

---

## Methodology

| Parameter | Value |
|-----------|-------|
| Baseline | `session_b_walkforward.py` engine (TA-only, sentiment-neutralised) |
| F2 partial TP | Fires at +1.0R: 50% close, SL to breakeven, runner to +2.1R |
| F2 evaluation | Bar-by-bar 1m; fees+slippage on BOTH partial and runner fills |
| F6 regime gate | Applied per fold via `tag_regime()` on test-window close series |
| F7 cost gate | RT cost = entry(fee+slip) + exit(fee+slip) + 1 funding period estimate |
| F7 threshold | Reject if RT cost > 25.0% of 1R target |
| GO gate | PF >= 1.3 AND exp > 0.0 AND worst per-fold DD <= 25.0% |

---

## C1.2 — Grid Aggregate Summary (all 6 folds, fold 0 included)

| Variant | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |
|---------|--------|------|-----------|-----|-------------|---------|
| baseline | 102 | 36.3% | $-0.094 | 0.987 | 10.4% | NO-GO |
| F2 | 124 | 51.6% | $-0.866 | 0.841 | 9.2% | NO-GO |
| F2+F6(skip_down) | 87 | 50.6% | $-0.899 | 0.839 | 9.2% | NO-GO |
| F2+F6(half_down) | 124 | 51.6% | $-0.748 | 0.840 | 9.2% | NO-GO |
| F2+F6(skip)+F7 | 33 | 51.5% | $+0.925 | 1.170 | 7.2% | NO-GO |
| F2+F6(half)+F7 | 56 | 50.0% | $+0.351 | 1.080 | 7.2% | NO-GO |

*WorstFoldDD = maximum per-fold drawdown (worst of the 6 folds) for each variant.*
*GO gate: PF >= 1.3 AND exp > 0.0 AND WorstFoldDD <= 25.0%*

---

## Per-Fold Detail by Variant

### baseline

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 15 | 20.0% | $-5.180 | 0.414 | 10.4% | -7.8% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 15 | 33.3% | $-1.171 | 0.844 | 4.8% | -6.9% |
| 2 | chop | 2026-04-21→2026-05-04 | 14 | 42.9% | $1.298 | 1.186 | 3.9% | -2.5% |
| 3 | chop | 2026-05-04→2026-05-16 | 16 | 37.5% | $-0.028 | 0.996 | 7.3% | 0.6% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 25 | 40.0% | $1.437 | 1.211 | 8.0% | -54.0% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 17 | 41.2% | $1.885 | 1.289 | 4.6% | 15.6% |

### F2

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 18 | 50.0% | $-2.848 | 0.484 | 8.1% | -5.0% | 50.0% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 20 | 40.0% | $-3.264 | 0.507 | 9.2% | -11.6% | 40.0% |
| 2 | chop | 2026-04-21→2026-05-04 | 19 | 47.4% | $-2.444 | 0.597 | 6.0% | -9.2% | 47.4% |
| 3 | chop | 2026-05-04→2026-05-16 | 21 | 61.9% | $0.645 | 1.146 | 4.9% | 2.0% | 61.9% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 27 | 51.9% | $0.739 | 1.137 | 7.2% | -55.7% | 51.9% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 19 | 57.9% | $1.165 | 1.251 | 3.3% | 14.5% | 57.9% |

### F2+F6(skip_down)

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | 0.9% | 0.0% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 20 | 40.0% | $-3.264 | 0.507 | 9.2% | -11.6% | 40.0% |
| 2 | chop | 2026-04-21→2026-05-04 | 19 | 47.4% | $-2.444 | 0.597 | 6.0% | -9.2% | 47.4% |
| 3 | chop | 2026-05-04→2026-05-16 | 21 | 61.9% | $0.645 | 1.146 | 4.9% | 2.0% | 61.9% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 27 | 51.9% | $0.739 | 1.137 | 7.2% | -55.7% | 51.9% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | 13.0% | 0.0% |

### F2+F6(half_down)

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 18 | 50.0% | $-1.434 | 0.489 | 4.1% | -2.0% | 50.0% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 20 | 40.0% | $-3.264 | 0.507 | 9.2% | -11.6% | 40.0% |
| 2 | chop | 2026-04-21→2026-05-04 | 19 | 47.4% | $-2.444 | 0.597 | 6.0% | -9.2% | 47.4% |
| 3 | chop | 2026-05-04→2026-05-16 | 21 | 61.9% | $0.645 | 1.146 | 4.9% | 2.0% | 61.9% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 27 | 51.9% | $0.739 | 1.137 | 7.2% | -55.7% | 51.9% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 19 | 57.9% | $0.595 | 1.259 | 1.7% | 13.8% | 57.9% |

### F2+F6(skip)+F7

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | 0.9% | 0.0% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 3 | 66.7% | $5.788 | 2.558 | 1.2% | -2.7% | 66.7% |
| 2 | chop | 2026-04-21→2026-05-04 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | -3.2% | 0.0% |
| 3 | chop | 2026-05-04→2026-05-16 | 4 | 25.0% | $-4.611 | 0.437 | 3.4% | 0.0% | 25.0% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 26 | 53.8% | $1.215 | 1.232 | 7.2% | -54.5% | 53.8% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | 13.0% | 0.0% |

### F2+F6(half)+F7

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | Alpha | Partial% |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|
| 0 | trending_down | 2026-03-26→2026-04-08 | 4 | 0.0% | $-5.541 | 0.000 | 2.3% | -1.4% | 0.0% |
| 1 | trending_up | 2026-04-08→2026-04-21 | 3 | 66.7% | $5.788 | 2.558 | 1.2% | -2.7% | 66.7% |
| 2 | chop | 2026-04-21→2026-05-04 | 0 | 0.0% | $0.000 | 0.000 | 0.0% | -3.2% | 0.0% |
| 3 | chop | 2026-05-04→2026-05-16 | 4 | 25.0% | $-4.611 | 0.437 | 3.4% | 0.0% | 25.0% |
| 4 | trending_up | 2026-05-16→2026-05-29 | 26 | 53.8% | $1.215 | 1.232 | 7.2% | -54.5% | 53.8% |
| 5 | trending_down | 2026-05-29→2026-06-11 | 19 | 57.9% | $0.595 | 1.259 | 1.7% | 13.8% | 57.9% |

---

## VERDICT: NO-GO for C2

No variant passes all three gates. Best performer: **F2+F6(skip)+F7**.

Failed gate criteria:
- PF = 1.170 < 1.3 (best variant: F2+F6(skip)+F7)

Do NOT proceed to live-code implementation (C2) until these criteria are met.

---

## Root-Cause Analysis

### Why F2 made performance WORSE (counterintuitive given 52% MFE>=1R)

Session B found MFE>=1R in 52% of 102 OOS trades, which should benefit from a partial
exit at +1R. Yet every F2 variant in this simulation is WORSE than the baseline.
Two mechanisms explain this:

**1. Runner TP capped at 2.1R is below the original TA signal TPs.**
`runner_tp = entry + 2.1 * r_unit`. But the TA engine's `take_profit` comes from price
structure (S/R levels) and is often significantly above 2.1R. Trades that would have run
to 3R or 4R in the baseline are capped at 2.1R on the runner (50% of the position).
Example — a trade hitting 3R baseline: full PnL = 3R. With F2 + 2.1R runner:
effective PnL = 1R x 50% + 2.1R x 50% = 1.55R. **For every baseline TP winner, F2
delivers 52% of the profit.** This reduction is not compensated by saves on SL-hit trades.

**2. 22 extra trades generated by earlier closures have negative expectancy.**
Partial exits free the position sooner, so the TA engine generates new pending signals
earlier. These bonus 22 trades (102 to 124, +22%) have aggregate negative expectancy
and drag the per-trade average down.

### Why F7 over-filtered (136-173 signals gated per non-trending_down fold)

F7 gate condition simplifies to: `entry_price / stop_dist > 25`.

For HYPEUSDT at ~$50, this fires when `stop_dist < $2` (stop < 4% of price).
If the TA engine generates tight-stop signals (stops < 4% of entry), nearly ALL
signals are gated. The 136-173 per-fold counts confirm this is the common case.

With 0-3 surviving trades per fold (e.g., PF=2.558 from 3 trades in fold 1), the
metrics are pure noise -- not statistically meaningful.

### Session B's 52% MFE>=1R vs. F2 reality

The 52% stat means 52% of trades *eventually* reached +1R as max excursion. The avg
MFE was 1.121R -- barely above 1R -- meaning most trades that reached 1R reversed
almost immediately. In F2: partial fires at 1R (0.5R captured), then the runner SL at
breakeven is hit quickly. Net ~0.5R per triggered trade -- less than a baseline TP win.
The *runner hold rate* (% of partial-triggered trades reaching 2.1R) is the missing
statistic; the simulation shows it is low.

### Parameter revisions to test before re-running the grid

| Parameter | Current | Suggested | Rationale |
|-----------|---------|-----------|-----------|
| F2 runner TP | hardcoded 2.1R | use original TA signal TP | stops cutting profitable runs |
| F7 threshold | 25% of 1R | 50% of 1R (or off) | current gates ~95% of signals |
| F2 partial level | 1.0R | 0.75R | fires earlier before reversal |


---

## C1.3 — ta_plus_llm Decision Arm Comparison

This task requires running the full LangGraph pipeline (Postgres + Redis + LLM API) on
the VM for at least folds 4-5, then comparing win rate, expectancy, MAE/MFE, and signal
count head-to-head against the ta_only arm results above.

**Status: VM execution required — not feasible in this local simulation session.**

To run on the VM (after ensuring `DECISION_ARM=ta_plus_llm` and sentiment cache enabled):
```bash
# Fold 4 (2026-05-16 to 2026-05-29, trending_up)
python -m backtest.walkforward --symbol HYPEUSDT \
    --start 2026-05-16 --end 2026-05-29 --folds 1

# Fold 5 (2026-05-29 to 2026-06-11, trending_down)
python -m backtest.walkforward --symbol HYPEUSDT \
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


---

*Raw JSON: `scripts/session_c_results.json`*
*Reproduce: `python -m scripts.session_c_simulate --grid`*
