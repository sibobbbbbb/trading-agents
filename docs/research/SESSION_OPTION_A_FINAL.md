# SESSION OPTION A — Final Pre-Registered Strategy Test

> **Generated:** 2026-06-12 09:59 UTC
> **Constraint:** Simulation only — no changes to execution/, risk/, engines/, agents/
> **Data:** 2025-12-13 to 2026-06-11 | 4,321 x 1h + 259,201 x 1m
> **Folds:** 12 expanding-window OOS | first 6 = unseen (pre-session-B data)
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

## Grid Aggregate — All 12 Folds

| Strategy | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |
|----------|--------|------|-----------|-----|-------------|---------|
| S-A Donchian breakout | 3 | 0.0% | $-7.326 | 0.000 | 1.0% | NO-GO |
| S-B Bollinger fade | 0 | 0.0% | $+0.000 | 0.000 | 0.0% | NO-GO |
| S-C Funding-extreme fade | 22 | 59.1% | $+0.089 | 1.159 | 0.5% | NO-GO |

*GO gate: PF >= 1.3 AND Exp > $0 AND WorstFoldDD <= 25.0%*

---

## Grid Aggregate — First 6 Folds (Unseen Window)

| Strategy | Trades | Win% | Exp$/trade | PF | WorstFoldDD | Verdict |
|----------|--------|------|-----------|-----|-------------|---------|
| S-A Donchian breakout | 1 | 0.0% | $-6.540 | 0.000 | 0.7% | NO-GO |
| S-B Bollinger fade | 0 | 0.0% | $+0.000 | 0.000 | 0.0% | NO-GO |
| S-C Funding-extreme fade | 10 | 50.0% | $-0.113 | 0.756 | 0.2% | NO-GO |

*Folds 0-5 predate the session-B window. Passes here without all-12 = overfit flag.*

---

## Per-Fold Detail

### S-A Donchian breakout

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | FillRate |
|------|--------|-----------|--------|------|-----------|-----|-------|----------|
| 0 | chop | 2025-12-27→2026-01-10 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 1 | trending_down | 2026-01-10→2026-01-24 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 2 | trending_up | 2026-01-24→2026-02-07 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 3 | trending_down | 2026-02-07→2026-02-20 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 4 | trending_up | 2026-02-20→2026-03-06 | 1 ⚠️ | 0.0% | $-6.540 | 0.000 | 0.7% | 100% (2/2) |
| 5 | trending_up | 2026-03-06→2026-03-20 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 6 | trending_down | 2026-03-20→2026-04-03 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 7 | trending_up | 2026-04-03→2026-04-17 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 8 | trending_down | 2026-04-17→2026-05-01 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 9 | chop | 2026-05-01→2026-05-15 | 1 ⚠️ | 0.0% | $-10.279 | 0.000 | 1.0% | 100% (2/2) |
| 10 | trending_up | 2026-05-15→2026-05-28 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | 100% (1/1) |
| 11 | trending_down | 2026-05-28→2026-06-11 | 1 ⚠️ | 0.0% | $-5.159 | 0.000 | 0.5% | 100% (2/2) |

### S-B Bollinger fade

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | FillRate |
|------|--------|-----------|--------|------|-----------|-----|-------|----------|
| 0 | chop | 2025-12-27→2026-01-10 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 1 | trending_down | 2026-01-10→2026-01-24 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 2 | trending_up | 2026-01-24→2026-02-07 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 3 | trending_down | 2026-02-07→2026-02-20 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 4 | trending_up | 2026-02-20→2026-03-06 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 5 | trending_up | 2026-03-06→2026-03-20 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 6 | trending_down | 2026-03-20→2026-04-03 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 7 | trending_up | 2026-04-03→2026-04-17 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 8 | trending_down | 2026-04-17→2026-05-01 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 9 | chop | 2026-05-01→2026-05-15 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 10 | trending_up | 2026-05-15→2026-05-28 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 11 | trending_down | 2026-05-28→2026-06-11 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |

### S-C Funding-extreme fade

| Fold | Regime | OOS Window | Trades | Win% | Exp$/trade | PF | MaxDD | FillRate |
|------|--------|-----------|--------|------|-----------|-----|-------|----------|
| 0 | chop | 2025-12-27→2026-01-10 | 3 ⚠️ | 66.7% | $-0.342 | 0.485 | 0.2% | 100% (4/4) |
| 1 | trending_down | 2026-01-10→2026-01-24 | 1 ⚠️ | 0.0% | $-0.004 | 0.000 | 0.0% | 100% (2/2) |
| 2 | trending_up | 2026-01-24→2026-02-07 | 3 ⚠️ | 66.7% | $0.478 | 2.732 | 0.1% | 100% (4/4) |
| 3 | trending_down | 2026-02-07→2026-02-20 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 4 | trending_up | 2026-02-20→2026-03-06 | 2 ⚠️ | 0.0% | $-0.899 | 0.000 | 0.2% | 100% (2/2) |
| 5 | trending_up | 2026-03-06→2026-03-20 | 1 ⚠️ | 100.0% | $0.267 | inf | 0.0% | 100% (1/1) |
| 6 | trending_down | 2026-03-20→2026-04-03 | 1 ⚠️ | 0.0% | $-2.411 | 0.000 | 0.2% | 100% (1/1) |
| 7 | trending_up | 2026-04-03→2026-04-17 | 2 ⚠️ | 100.0% | $1.172 | inf | 0.0% | 100% (3/3) |
| 8 | trending_down | 2026-04-17→2026-05-01 | 0 ⚠️ | 0.0% | $0.000 | 0.000 | 0.0% | N/A |
| 9 | chop | 2026-05-01→2026-05-15 | 3 ⚠️ | 0.0% | $-1.782 | 0.000 | 0.5% | 100% (3/3) |
| 10 | trending_up | 2026-05-15→2026-05-28 | 2 ⚠️ | 100.0% | $2.399 | inf | 0.0% | 100% (2/2) |
| 11 | trending_down | 2026-05-28→2026-06-11 | 4 ⚠️ | 100.0% | $0.926 | inf | 0.0% | 100% (4/4) |

---

## Fill Rate Summary

| Strategy | Placed | Filled | Fill Rate | Maker | Taker | Maker% |
|----------|--------|--------|-----------|-------|-------|--------|
| S-A Donchian breakout | 13 | 13 | 100% | 0 | 16 | 0% |
| S-B Bollinger fade | 0 | 0 | N/A | 0 | 0 | N/A |
| S-C Funding-extreme fade | 26 | 26 | 100% | 26 | 22 | 54% |

*S-A fill rate = 100% by construction (taker fills at next-bar open, never cancelled).*
*S-B/S-C: limit orders can expire unfilled. Fill rate measures selection pressure of maker model.*
*Rows marked ⚠️ have < 5 trades; metrics unreliable.*

---

## Cost vs Gross PnL

| Strategy | Fees ($) | Gross PnL ($) | Fees % Gross |
|----------|---------|--------------|-------------|
| S-A Donchian breakout | $0.82 | $21.98 | 3.7% |
| S-B Bollinger fade | $0.00 | $0.00 | N/A |
| S-C Funding-extreme fade | $0.65 | $26.71 | 2.4% |

---

## Methodology Notes

### S-B: Zero trades — valid result, not a code defect

S-B places a LONG limit at the lower Bollinger band (BB\_dn) and stops at `BB_dn − 1.5×ATR`.
The pre-registered R:R guard requires `(BB_mid − BB_dn) / (1.5×ATR) ≥ 0.30`.

HYPEUSDT is a high-volatility token: its ATR(14) is consistently **4–8× larger than the BB(20,2) half-width** across the full 180d window. Spot-checking fold 9 (chop regime, 332 OOS bars): 77 bars had ADX < 20; all 77 failed the R:R guard (ratio ≈ 0.08–0.18, well below the 0.30 floor). The same pattern holds across all 12 folds.

Zero trades correctly reflects that HYPEUSDT never offered BB-fade conditions with adequate reward-to-risk under the pre-registered parameters. The R:R guard is not an artifact — it was pre-registered to protect against taking marginal mean-reversion bets where the ATR-sized stop is so wide that a full BB reversion to the midline still cannot cover it.

### S-A: Three trades total — sparse count is structural

The 20d Donchian channel requires a **480-bar warmup**. Each OOS fold window is ~332 bars (~14d). With the warmup consuming most of the per-fold in-sample data, S-A has only a narrow signal window at the tail of each fold. Positions open near fold-end are **abandoned** (not force-closed) per the pre-registration rule (each fold is isolated; equity resets to $1,000 at fold start). Many valid breakout signals either land during warmup or open and are abandoned at fold boundaries. The 3 completed trades are those where both entry and stop-out occurred within the same fold window.

---

## Verdict: NO-GO — All Three Strategies

No strategy passes the GO gate (PF >= 1.3 AND exp > 0 AND worst-fold DD <= 25.0%) on the full 12-fold window.

**S-A Donchian breakout** — PF = 0.000 < 1.3; Exp = $-7.326 <= 0.

**S-B Bollinger fade** — PF = 0.000 < 1.3; Exp = $+0.000 <= 0.

**S-C Funding-extreme fade** — PF = 1.159 < 1.3.

---

### Chapter Conclusion

This document is the final entry in the research chain for this project chapter.

Five measurement sessions (Diagnosis → A → B → C1 → C1b → C1b.2) and this Option A test converge on the same finding: **HYPEUSDT does not exhibit a consistently exploitable edge on the tested timeframes and strategy classes under realistic friction assumptions.**

- **Lagging-TA stack:** tested exhaustively across exit variants (C1, C1b). NO-GO.
- **LLM reasoning layer:** arm-tested (C1b.2), found to destroy value. NO-GO.
- **Funding carry:** structurally positive (+4.52%/yr) but cost-dominated at $500 account size (docs/FUNDING_FEASIBILITY.md). NO-GO.
- **Maker-fill strategies (this document):** Donchian, Bollinger, Funding-extreme fade — all NO-GO under honest maker-fill economics.

**Next step:** [docs/runbooks/RUNBOOK_PAUSE_RESUME.md](../runbooks/RUNBOOK_PAUSE_RESUME.md). Development does not resume until a candidate signal meets the reopening conditions in [PROJECT_STATUS.md §4](../PROJECT_STATUS.md): PF >= 1.3 AND expectancy > 0 AND worst-fold DD <= 25%, evaluated pre-registered and run once.

No parameter revisions. No additional variants. No re-runs on this dataset. Pre-registration is closed.


---

*Raw JSON: `scripts/session_option_a_results.json` (gitignored)*
*Reproduce: `python -m scripts.session_option_a_simulate`*
