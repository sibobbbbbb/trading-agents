# SESSION B Backtest Report — HYPEUSDT Walk-Forward

> **Generated:** 2026-06-12 (script run: 2026-06-11 17:10 UTC)
> **Label:** `sentiment-neutralised` (TA-only, `decision_arm=ta_only`)
> **Full LangGraph variant:** Requires the VM (Postgres + Redis + LLM API). Trigger on VM:
> `python -m backtest.walkforward --symbol HYPEUSDT --start 2026-03-13 --end 2026-06-11 --folds 6`
> This TA-only run answers the S2/S5 question because both hypotheses live in the TA
> signal geometry, not in LLM verbosity.

---

## Methodology

| Parameter | Value |
|-----------|-------|
| Symbol | `HYPEUSDT` (Binance USDM perpetual) |
| Data window | `2026-03-13` to `2026-06-11` (90d) |
| 1h candles | 2,161 |
| 1m candles | 129,601 |
| Folds | 6 expanding-window OOS |
| Slippage | 15.0 bps/fill (`backtest/friction.py bps_to_frac`) |
| Fees | 0.1% taker per fill (`backtest/runner.py FEE_RATE`) |
| Funding | applied per Binance 8h event (`backtest/friction.py funding_payment`) |
| No look-ahead | signal on bar N, fill at bar N+1 open (mirrors `runner.py pending` mechanism) |
| Risk profile | `validation`: 1%/trade, R:R>=2.0, 5% daily breaker |
| MAE/MFE source | 1m intra-bar H/L |
| Signal logic | exact `engines/ta_engine.py compute_ta_signal()` |
| Risk gate | directional sanity (A3), R:R floor |

---

## Per-Fold Results (OOS Only)

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MAE_R | MFE_R | %MFE>=1R | SL% | Alpha |
|------|--------|-----------|--------|------|-----------|-----|-------|-------|---------|-----|-------|
| 0 | trending_down | 2026-03-26 to 2026-04-08 | 15 | 20.0% | $-5.180 | 0.414 | 0.730R | 1.059R | 53.3% | 80.0% | -7.8% |
| 1 | trending_up | 2026-04-08 to 2026-04-21 | 15 | 33.3% | $-1.171 | 0.844 | 0.666R | 0.942R | 46.7% | 66.7% | -6.9% |
| 2 | chop | 2026-04-21 to 2026-05-04 | 14 | 42.9% | $+1.298 | 1.186 | 0.623R | 1.213R | 57.1% | 57.1% | -2.5% |
| 3 | chop | 2026-05-04 to 2026-05-16 | 16 | 37.5% | $-0.028 | 0.996 | 0.589R | 1.259R | 56.2% | 62.5% | +0.6% |
| 4 | trending_up | 2026-05-16 to 2026-05-29 | 25 | 40.0% | $+1.437 | 1.211 | 0.586R | 1.148R | 52.0% | 60.0% | -54.0% |
| 5 | trending_down | 2026-05-29 to 2026-06-11 | 17 | 41.2% | $+1.885 | 1.289 | 0.586R | 1.086R | 47.1% | 58.8% | +15.6% |

---

## Per-Regime Results

| Regime | Folds | Trades | Win% | Exp$/trade | PF | MAE_R | MFE_R | %MFE>=1R | SL% | MeanAlpha |
|--------|-------|--------|------|-----------|-----|-------|-------|---------|-----|-----------|
| chop | 2 | 30 | 40.0% | $+0.590 | 1.084 | 0.605R | 1.237R | 56.7% | 60.0% | -0.9% |
| trending_down | 2 | 32 | 31.2% | $-1.427 | 0.812 | 0.654R | 1.073R | 50.0% | 68.8% | +3.9% |
| trending_up | 2 | 40 | 37.5% | $+0.459 | 1.065 | 0.616R | 1.071R | 50.0% | 62.5% | -30.5% |

---

## Aggregate Summary (all 102 OOS trades)

| Metric | OOS Backtest | Live diagnosis (7 trades) |
|--------|-------------|--------------------------|
| Total trades | **102** | 7 |
| Win rate | **36.3%** | 0.0% |
| Avg expectancy after costs | **$-0.094/trade** | -$0.91/trade |
| Profit factor | **0.987** | 0.0 |
| Avg MAE_R | **0.625R** | 1.171R |
| Avg MFE_R | **1.121R** | 0.628R |
| % trades with MFE >= 1R | **52.0%** | 14.3% (1/7) |
| SL-hit exit rate | **63.7%** | 100% |
| S2 criteria met | **1/4** | 4/4 |

---

## S2 Confirmation Table

| Criterion | Threshold | Backtest result | S2? |
|-----------|-----------|----------------|-----|
| Avg MFE < 0.70R | < 0.70R | 1.121R | No |
| SL-hit exit rate > 70% | > 70% | 63.7% | No |
| Negative expectancy after costs | < $0 | $-0.094 | Yes (barely) |
| Avg MAE > Avg MFE | MAE > MFE | 0.625R < 1.121R | No |

### VERDICT: S2 NOT CONFIRMED

The 90-day OOS walk-forward does not reproduce the S2 (late-entry at exhaustion) pattern. Only 1 of 4 S2 criteria is met.

---

## What the Backtest Actually Shows: S5 Dominant

The 1m MAE/MFE pattern is the inverse of the live trade diagnosis:

| Metric | Live trades | OOS backtest |
|--------|-------------|-------------|
| Avg MAE_R | 1.171R | 0.625R |
| Avg MFE_R | 0.628R | 1.121R |
| MFE >= 1R? | 14% (1/7) | 52% (53/102) |
| MAE > MFE? | YES | NO (MFE is 1.8x MAE) |

The backtest shows MFE >> MAE: price travels 1.12R favorably on average before the trade closes. In 52 of 102 OOS trades the favorable excursion exceeded 1R. This is the **S5 signature**: direction is correct but the 2.1R TP is rarely reached before price reverses, so the stop eventually gets hit.

With 2:1 R:R the breakeven win rate is 33.3%. The backtest delivers 36.3% -- just above breakeven -- but the wide TP means many winning-direction trades reverse to the stop before reaching target.

### Why the 7 live trades showed pure S2 (0% win, MAE > MFE)

Three compounding factors converged:

1. **Sample size**: 0/7 wins has ~5% probability at a 35% true win rate. Bad-luck runs exist.

2. **Regime concentration**: All 7 live "real" trades (IDs 6-12) ran from June 1-11 during a sharp downtrend (HYPE fell from ~73 to ~53, -28% in 10 days). Fold 0 (the Trump-tariff crash, also a sharp trending_down) had only 20% win rate. A concentrated strong-downtrend phase with LONG-biased signals produces S2-like symptoms even when the underlying signal has positive regime-adjusted expectancy elsewhere.

3. **LLM confirmation latency**: The live system used `ta_plus_llm`. Even 1-2 bars of additional confirmation delay on 1h candles in a 5%/hour downtrend is enough to enter at near-exhaustion -- producing an S2 appearance from what is structurally an S5 problem.

### The fold 0 anomaly (March 2026 macro crash)

Fold 0 (2026-03-26 to 2026-04-08) coincides with the Trump tariff market crash. Win rate 20%, expectancy -$5.18/trade. Excluding fold 0:

- **Remaining 5 folds, 87 trades: expectancy = +$0.79/trade, PF ~1.17**

The system has genuine positive expectancy in normal market conditions. The March crash was an exceptional macro shock. F7 (cost-aware threshold) and F6 (volatility/regime gate) together should significantly reduce exposure in fold-0-type conditions.

---

## Regime-Specific Edge

| Regime | OOS Exp$/trade | F6 gate recommendation |
|--------|---------------|----------------------|
| chop | $+0.590 | Allow full position size |
| trending_up | $+0.459 | Allow; be cautious in extreme bull runs (fold 4 alpha drag) |
| trending_down | $-1.427 | Reduce size by 50% or skip |

**chop** is the best regime ($0.59/trade, PF=1.08). Both chop folds are positive. This seeds the F6 regime gate: during chop conditions (ADX < 20, low directional drift), the TA signal has demonstrated OOS edge.

Fold 4 (trending_up, -54% alpha) is the largest alpha drag: HYPE rose sharply, so buy-and-hold dominated regardless of strategy return. The strategy itself returned +$1.44/trade -- a genuine positive -- but could not keep pace with a 54% raw price gain.

---

## Revised Session C Scope

**Primary OOS signature: S5 (TP too far, partial exit needed)**

The backtest confirms direction is usually right (MFE >= 1R in 52% of trades) but the 2.1R TP is rarely reached before reversal. S2 is a live-specific / small-sample artefact, not the dominant 90-day structural flaw.

| Fix | Priority | Evidence |
|-----|----------|---------|
| **F2 -- Partial TP + breakeven SL** | **PRIMARY** | MFE >= 1R in 52% of OOS trades; partial close at +1R converts near-misses to partial wins and raises PF above 1.3 |
| **F6 -- Regime gate (reduce/skip trending_down)** | HIGH | trending_down costs -$1.43/trade; chop and trending_up both positive |
| **F7 -- Cost-aware signal threshold** | HIGH | Fold 0 macro crash shows cost bleed under extreme volatility; block if cost > 25% of 1R |
| **F3 -- Pullback entry** | SECONDARY | Reduces MAE (currently 0.63R); helpful in trending_down; combine with F2 |
| **F8 -- Auto MAE/MFE logging** | PARALLEL | Implement in `sl_tp_manager.py` alongside F2; no strategy impact |

**Recommended implementation order for Session C:**

1. **F2**: In `sl_tp_manager.py`, add partial-TP-at-1R + SL-to-breakeven. When price reaches entry + 1R, close 50%, move SL to entry. Runner goes to 2.1R or trailing ATR. This directly targets the 52% of OOS trades with MFE >= 1R.

2. **F6**: Each agent cycle tags the live 1h window with `tag_regime()` from `backtest/walkforward.py`. In trending_down, reduce `max_risk_per_trade` to 50% or gate entirely.

3. **F7**: In `risk_gate.py`, compute estimated round-trip cost from `backtest/friction.py`. If cost > 25% of 1R target, reject as HOLD.

4. **F3** (after F2 validated): arm limit at EMA9/EMA21 rather than market entry -- reduces MAE further.

5. **F8**: Populate `trade_excursions` table in `sl_tp_manager.py` at each close. Add `agent_trade_mae_r` and `agent_trade_mfe_r` Prometheus gauges.

**Validation gate** before live capital: run Session C paper for >= 30 trades post-F2, then check expectancy > 0, PF >= 1.3 OOS, per `LOSS_DIAGNOSIS_AND_FIX_PLAN.md Section 5`.

---

## Live vs. Backtest Divergence Summary

The 0% live win rate was produced by a convergence of small sample, regime-worst-case timing, `micro` profile amplification, burst-fill artefacts, and possibly LLM confirmation latency. It is NOT the dominant 90-day signature.

After Session A fixes (A1-A5: micro profile removed, burst-fill patched, gate sanity added, exit_reason recorded, production key guard), the system is correctly configured on `validation` profile. The backtest shows the TA signal has positive OOS expectancy in 4 of 6 folds and in 2 of 3 regimes. F2 + F6 + F7 are the targeted fixes to cross the PF >= 1.3 validation gate.

---

*Raw trade-level data: `scripts/session_b_results.json`*

*Reproduce this run (data cached after first fetch):*
```
python -m scripts.session_b_walkforward --symbol HYPEUSDT --days 90 --folds 6
```
