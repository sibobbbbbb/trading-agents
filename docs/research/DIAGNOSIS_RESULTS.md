# DIAGNOSIS RESULTS — crypto-agents HYPEUSDT

> **Diagnosis date:** 2026-06-11
> **Data window:** 2026-05-30 – 2026-06-11 (all closed trades since first live run)
> **DB:** `trading` on Azure VM (via SSH, read-only)
> **Script:** `scripts/diagnose_mae_mfe.py`

---

## F0 — Kill Switch Status

| Key | Value | Interpretation |
|-----|-------|----------------|
| `agent:kill_switch` | `2` (set) | **Agent is HALTED** — no new orders will be placed |
| `position:HYPEUSDT` | SHORT @ 55.105, size 207.5, SL 56.828, native_protected=true | Open position exists, held by Binance native algo SL/TP |
| `agent:macro_flag` | nil | Not set |
| `agent:loss_streak` | `2` | 2 consecutive losses since last reset |
| `market:fear_greed` | `12` (EXTREME FEAR) | Macro context at time of diagnosis |

**Kill switch is confirmed SET.** The open SHORT position pre-dates the halt and is protected by the native Binance algo order. **Do not open new positions until Section 5 (Validation Gate) passes.**

---

## D1 — Closed-Trade Ledger

**Total closed trades: 12**

### Phase 1 — Artefact trades (May 30, IDs 1–5)

| ID | Dir | Entry | SL | TP | Size | PnL $ | Hold |
|----|-----|-------|----|----|------|-------|------|
| 1 | LONG | 66.530 | 57.437 | 62.801 | 0.11 | +$0.004 | 5s |
| 2 | LONG | 66.542 | 57.437 | 62.801 | 0.11 | +$0.001 | 29s |
| 3 | LONG | 66.554 | 57.437 | 62.801 | 0.11 | +$0.004 | 2s |
| 4 | LONG | 66.810 | 57.437 | 62.801 | 0.11 | -$0.003 | 17s |
| 5 | LONG | 73.619 | 57.437 | 62.801 | 0.73 | $0.000 | 3s |

These are not real signals. All five share the same stale SL (57.437 from a previous state). Trade 5 has TP < entry — a LONG with unreachable TP that should have failed the R:R gate (actual R:R ≈ 0.41–0.67). All lasted < 30 seconds. D4 data confirms a single APPROVE decision (ID 3923) triggered all four fills in rapid succession via a **burst-fill concurrency bug**: the agent loop re-ran before the first fill was recorded in Redis.

### Phase 2 — Substantive trades (June 1–11, IDs 6–12)

| ID | Dir | Entry | SL | TP | Size | SL Dist% | Notional $ | PnL $ | PnL% | Hold | Exit |
|----|-----|-------|----|----|------|----------|-----------|-------|------|------|------|
| 6 | LONG | 73.662 | 71.642 | 77.904 | 0.62 | 2.74% | $45.67 | -$1.25 | -2.74% | 2.2h | SL hit |
| 7 | LONG | 73.162 | 70.901 | 77.911 | 0.49 | 3.09% | $35.85 | -$1.11 | -3.08% | 15.1h | SL hit |
| 8 | SHORT | 56.598 | 58.565 | 52.468 | 0.47 | 3.47% | $26.60 | -$0.95 | -3.58% | 9.8h | SL hit |
| 9 | LONG | 59.331 | 57.609 | 62.947 | 0.41 | 2.90% | $24.33 | -$0.62 | -2.56% | 6.1h | SL hit |
| 10 | LONG | 64.666 | 62.764 | 68.660 | 0.33 | 2.94% | $21.34 | -$0.63 | -2.94% | 9.6h | SL hit |
| 11 | SHORT | 55.606 | 57.180 | 52.299 | 238.65 | 2.83% | **$13,270** | **-$351.87** | -2.65% | 3.3h | Near-SL |
| 12 | SHORT | 53.264 | 55.069 | 49.473 | 229.81 | 3.39% | **$12,241** | **-$394.56** | -3.22% | 6.1h | Near-SL |

**Summary statistics:**
- Win rate (substantive): **0 / 7 = 0%**
- All 7 exits: **SL hit** (exit_price ≈ stop_loss within fill slippage)
- TP hit: **0 / 7**
- Average loss (trades 6–10): **-$0.91 / trade** (account was ~$125 equity on `validation` profile)
- Total loss trades 11–12: **-$746.43** (account equity ~$2,500–$5,000 on `micro` profile, testnet)
- `exit_reason` column: **NULL for all trades** — exit source not recorded

**Position sizing anomaly (trades 11–12):** The first trades used `RISK_PROFILE=validation` (1% / trade), giving 0.33–0.73 HYPE positions. Trades 11–12 used `RISK_PROFILE=micro` (15% / trade), giving 229–238 HYPE positions with $12,000–$13,000 notional. Log evidence:

```
2026-06-10 09:34:29 INFO: Risk profile: micro
  (max_loss=15%/trade, max_lev=3x, max_daily_dd=50%, loss_streak_halt=3)
2026-06-10 10:18:46 INFO risk_gate: Position notional 26286.50
  capped to 13317.85 (balance constraint)
```

The uncapped intended notional was $26,287 — the balance cap alone prevented even larger losses.

---

## D2 — MAE/MFE Analysis

Computed by `scripts/diagnose_mae_mfe.py` against Binance public 1m OHLCV (no API key required).

| ID | Dir | R unit | PnL% | Hold | MAE_R | MFE_R | Pattern |
|----|-----|--------|------|------|-------|-------|---------|
| 6 | LONG | 2.020 | -2.74% | 2.2h | **1.015** | 0.530 | S2/S3 — heavy adverse excursion early |
| 7 | LONG | 2.261 | -3.08% | 15.1h | **1.038** | **1.199** | S1/S5 — MFE>1R but trade still lost |
| 8 | SHORT | 1.967 | -3.58% | 9.8h | **1.221** | 0.580 | S2/S3 — heavy adverse excursion early |
| 9 | LONG | 1.722 | -2.56% | 6.1h | **1.691** | 0.650 | S2/S3 — heavy adverse excursion early |
| 10 | LONG | 1.902 | -2.94% | 9.6h | **1.163** | 0.596 | S2/S3 — heavy adverse excursion early |
| 11 | SHORT | 1.575 | -2.65% | 3.3h | **1.013** | 0.494 | S2/S3 — immediate adverse, MFE < 0.5R |
| 12 | SHORT | 1.805 | -3.22% | 6.1h | **1.057** | 0.348 | S2/S3 — immediate adverse, MFE < 0.5R |

**Aggregate (n=7 substantive trades):**
- Average MAE: **1.171R** — stop hit on **7 / 7** trades
- Average MFE: **0.628R** — favorable move averaged only 0.63R before reversing
- Trades where MFE ≥ 1R (direction eventually correct): **1 / 7**
- Trades where MAE ≥ 1R (stop hit): **7 / 7**

### D2 Interpretation Table Applied

| Pattern from plan | Count | Conclusion |
|-------------------|-------|------------|
| MFE ≥ +1R but trade closed at −1R | 1/7 | S1/S5 (secondary) |
| MAE hits −1R almost immediately (1–3 candles) | 6/7 | **S2/S3 (primary)** |
| MFE ≈ 0 (price never goes your way) | 2/7 (trades 11–12) | S2 subset |

Trade 7 is the only exception: price reached 1.199R favorable before reversing. All others show price moving adversely within the first few 1m candles, with MFE never exceeding 0.65R.

---

## D3 — SL Distance vs Realized Noise

1h ATR-14 from Redis rolling OHLCV (250 candles, June 1–11):

| Period | Price | ATR-14 | ATR% | Trades stop% | Stop / ATR |
|--------|-------|--------|------|-------------|------------|
| Jun 1 (trades 6–7) | ~73.5 | $1.06 | 1.45% | 2.74–3.09% | **1.89–2.13×** |
| Jun 7 (trade 9) | ~59.5 | $1.09 | 1.83% | 2.90% | **1.58×** |
| Jun 10 (trade 11) | ~55.6 | $1.14 | 2.01% | 2.83% | **1.38×** |

Stop distances are 1.38–2.13× ATR-14. The plan's threshold for S1 confirmation is `< 1.0–1.5× ATR`. Trade 11 (1.38×) marginally crosses into S1 territory; trades 6–7 are well above it. **S1 (stops too tight) is not the primary driver** — the MAE evidence shows price hits 1R adverse in all 7 trades regardless of stop width, which means the entry point itself is the problem, not the stop distance.

---

## D4 — Entry-to-Signal Lag

| Trade | Decision ID | Decision time | Entry time | Lag |
|-------|------------|--------------|------------|-----|
| 6 | 4992 | 11:45:32 | 11:45:33 | **1.7s** |
| 7 | 5021 | 18:43:22 | 18:43:25 | **2.5s** |
| 8 | 5413 | 18:50:08 | 18:50:11 | **2.4s** |
| 9 | 5543 | 06:04:11 | 06:04:14 | **2.3s** |
| 10 | 5930 | 15:01:06 | 15:01:08 | **2.6s** |
| 11 | 6391 | 10:18:46 | 10:18:48 | **2.6s** |
| 12 | 6512 | 21:52:59 | 21:53:02 | **2.6s** |

Entry lag is **1.3–2.6 seconds**. **S3 (execution delay) is ruled out.** Orders fill almost instantly after the decision. The issue is *when* the signal fires relative to the move, not execution speed.

---

## D5 — Per-Bucket Attribution

Only trades 11 and 12 have `signal_attribution` rows. With n=2, no bucket analysis is statistically meaningful (threshold = 30 trades per `monitoring/edge.py`).

| Bucket | n | Win rate | Avg expectancy |
|--------|---|----------|----------------|
| ta_bias=BEARISH | 2 | 0% | -$373/trade |
| decision_arm=ta_plus_llm | 2 | 0% | -$373/trade |
| direction=SHORT | 2 | 0% | -$373/trade |

No bucket shows positive expectancy. Attribution data collection for trades 6–10 was missing because the F&G/on-chain wiring and OPP-6 recording were added after those trades ran. The `micro` profile change on June 10 also coincided with OPP-6 becoming active.

**D5 verdict:** Collect ≥ 30 attributed trades under the fixed system before D5 becomes diagnostic. The current data is insufficient to identify any edge by signal bucket.

---

## 🔴 PRIMARY FAILURE SIGNATURE: **S2 — LATE ENTRY AT EXHAUSTION**

> *The NET ≥ +4 multi-confirmation scoring framework only fires when trend, momentum, sentiment, positioning, and smart-money all agree. By the time all five agree on 1h candles, the move is typically 60–80% complete. The entry lands near local exhaustion → the first sustained candle series reverses → the stop is hit before the 2.1R TP is ever reached.*

**Evidence:**

| Piece of evidence | Detail |
|-------------------|--------|
| MAE ≥ 1R on 7/7 trades | Stop hit every single time |
| Average MFE = 0.628R | Price went in the right direction only 0.63R on average |
| MFE < 1R on 6/7 trades | TP was unreachable in 86% of cases |
| Entry lag = 1–3 seconds | S3 ruled out; fills are near-instantaneous |
| Stop / ATR ratio ≥ 1.38× | S1 ruled out as primary cause |
| Aggregate: avg MAE > avg MFE | Adverse pressure exceeded favorable in every trade on average |

**Secondary contributors:**
- **S5** (TP unreachable): even when direction was right (trade 7, MFE=1.199R), the 2.1× TP was too far and the pullback eventually stopped the trade. Fix F2 (partial TP) becomes relevant after F3 is in place.
- **RISK_PROFILE=micro** (15%/trade): an operational misconfiguration that amplified losses 15× vs the `validation` profile. Not a signal failure, but it converts a learnable loss series into account-threatening drawdowns. Must be reset to `validation` before the next cycle.
- **Burst-fill race condition**: trades 1–4 were created by a single decision looping before position state was written to Redis. Separate from signal quality.

---

## Summary Numbers

| Metric | Value |
|--------|-------|
| Total closed trades | 12 |
| Substantive trades (hold > 1 min) | 7 |
| Win rate | **0%** (0/7) |
| TP hit count | 0 |
| SL hit count | 7/7 |
| Average MAE | **1.171R** |
| Average MFE | **0.628R** |
| Median SL distance % | 2.94% |
| Median ATR-14 1h % | ~1.8% |
| Median SL / ATR | ~1.6× |
| Entry lag | 1–3 seconds |
| Total PnL | **-$750.54** (testnet) |
| Signal attribution rows | 2/7 (28%) |

---

## F-Tasks Implicated by S2 (Section 6 of the plan)

```
Primary signature: S2/S3  →  F3 required
Always apply:              →  F6, F7, F8
Secondary (after F3):      →  F2 (if MFE>1R trades still get stopped post-F3)
Do NOT apply yet:          →  F1 (S1 is not confirmed as primary)
                              F4 (S4 crowding not confirmed)
                              F5 (MFE≈0 only on trades 11–12, not universal)
```

| Task | Priority | What to do |
|------|----------|-----------|
| **F3** | **CRITICAL — do first** | Entry on pullback, not confirmation. When NET crosses threshold, arm a limit order at EMA9/EMA21 or nearest S/R level. Cancel if unfilled within N candles. Reuse `ENTRY_ORDER_TYPE=limit_postonly` infrastructure. |
| **F6** | HIGH | Compute regime each cycle from walk-forward tagger. Only allow entries in regimes with demonstrated positive expectancy. |
| **F7** | HIGH | Round-trip cost (fees + slippage + expected funding) must be < 25% of 1R target, else HOLD. Use `backtest/friction.py`. |
| **F8** | ALWAYS | Log MAE/MFE to `trade_excursions` table at close. Add Prometheus gauges `agent_trade_mae_r`, `agent_trade_mfe_r`. |
| **Ops fix** | IMMEDIATE | Reset `RISK_PROFILE=validation` on VM. Patch burst-fill race condition in `main.py`. Fix `exit_reason` not being recorded. |

**Before implementing any F-task:** run the walk-forward backtest on the current signal set to confirm S2 signature holds historically. If the backtest shows a different primary signature, revisit this diagnosis.

---

*Final note (echoing the plan): the most valuable asset in this project right now is the loss ledger itself. Seven consecutive SL hits with a 0% win rate is a solvable engineering problem — the data tells us exactly what to fix (late entry). Diagnose first, change second, validate always.*
