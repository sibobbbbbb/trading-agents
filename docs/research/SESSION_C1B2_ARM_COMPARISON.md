# SESSION C1b.2 — ta_plus_llm vs ta_only Arm Comparison

> **Generated:** 2026-06-12 UTC
> **Constraint:** Measurement only — no changes to execution/, risk/, engines/, agents/
> **Symbol:** HYPEUSDT 1h | **Folds:** 8–11 (2026-04-17 to 2026-06-11)
> **Arm A (control):** `ta_only` — V0 baseline from SESSION_C1B_RESULTS.md (not recomputed)
> **Arm B (test):** `ta_plus_llm` — REASONING_MODE=monolithic, validation risk profile
> **LLM:** openrouter/owl-alpha | Temperature=0.0 | Friction: 15 bps slip / 0.1% fee

---

## Infrastructure Notes

| Component | Status |
|-----------|--------|
| Postgres tunnel (localhost:5433) | **Auth failure** — `password authentication failed for user 'trader'` |
| Redis tunnel (localhost:6380) | Socket open (not used by this script) |
| LLM API (openrouter/owl-alpha) | Key configured, calls attempted per non-NEUTRAL bar |
| OHLCV data | Local C1b cache (scripts/session_c1b_cache.json, 4,321×1h bars) |
| Historical news | **Unavailable** (Postgres inaccessible) — sentiment=0 all bars |
| Sentiment cache | In-memory only (PostgresSentimentCache unavailable) |

**Implication:** The LLM reasoning operates with TA signals only. Sentiment, on-chain,
whale, and Fear & Greed context are either zero/default. This tests TA-filtering edge only.

**News headline counts per fold:** 0 across all folds (DB unavailable).

---

## Side-by-Side Performance: Folds 8–11

### Arm A — ta_only (V0 control, pre-computed)

| Fold | Regime | Window | Trades | Win% | Exp$/tr | PF |
|------|--------|--------|--------|------|---------|----|
| 8 | trending_down | 2026-04-17→2026-05-01 | 11 | 54.5% | $+5.175 | 1.920 |
| 9 | chop | 2026-05-01→2026-05-15 | 18 | 44.4% | $+1.857 | 1.282 |
| 10 | trending_up | 2026-05-15→2026-05-28 | 25 | 32.0% | $-1.027 | 0.862 |
| 11 | trending_down | 2026-05-28→2026-06-11 | 18 | 44.4% | $+2.932 | 1.467 |
| **AGG** | — | folds 8–11 | **72** | **41.7%** | **$+1.631** | (weighted) |

### Arm B — ta_plus_llm (this run)

| Fold | Regime | Window | Trades | Win% | Exp$/tr | PF | SL% |
|------|--------|--------|--------|------|---------|----|-----|
| 8 | trending_down | 2026-04-17→2026-05-01 | 10 | 30.0% | $-2.575 | 0.687 | 70% |
| 9 | chop | 2026-05-01→2026-05-15 | 18 | 38.9% | $+0.172 | 1.024 | 61% |
| 10 | trending_up | 2026-05-15→2026-05-28 | 22 | 31.8% | $-1.085 | 0.854 | 68% |
| 11 | trending_down | 2026-05-28→2026-06-11 | 13 | 46.2% | $+3.429 | 1.571 | 54% |
| **AGG** | — | folds 8–11 | **63** | **36.5%** | **$-0.031** | **0.996** | 63% |

---

## Agreement Analysis

Comparing LLM decision on the 71 bars where ta_only entered a trade:

| Outcome | Count | % | Interpretation |
|---------|-------|---|---------------|
| Same direction | 39 | 54.9% | LLM confirmed TA bias |
| LLM said HOLD | 32 | 45.1% | LLM blocked trade |
| Opposite direction | 0 | 0.0% | LLM reversed signal |

### Filtered-Trade Outcome

Trades ta_only took that ta_plus_llm blocked (n=32):

- **Win rate of filtered trades:** 40.6% (13 winners / 32 filtered)
- **Average PnL of filtered trades (V0 outcome):** $+1.452/trade
- **Total PnL mass of filtered trades:** $+46.47

→ Filter **removed winning trades** — LLM destroys value by over-sitting.

---

## LLM Reliability

| Metric | Value |
|--------|-------|
| Test bars processed (folds 8–11) | 1320 |
| LLM calls made (non-NEUTRAL bars) | 875 |
| Fast-path HOLD (NEUTRAL TA + near-zero sentiment) | 445 |
| LLM failures / errors | 1 |
| Model | openrouter/owl-alpha |
| Temperature | 0.0 |
| Max attempts | 3 (exponential backoff) |

Effective failure rate: **0.1%**

---

## Verdict

**VERDICT: (b) LLM layer NEUTRAL or NEGATIVE**

- ta_plus_llm: 63 trades, PF=0.996, Exp=$-0.031/trade
- ta_only:     72 trades, Exp≈$+1.631/trade

**Caveat:** tested without historical news (Postgres unavailable). The full multi-signal stack may perform differently with real news data.
However, given that ta_only itself has no edge (C1b PF=0.870 across 12 folds),
a LLM layer that filters already-negative-edge signals does not create net edge.

### Consequence:
Entire ta_plus_llm signal stack is closed as **no-edge** given:
1. Base TA signal: no edge (C1b PF=0.870, 215 trades, 12 OOS folds).
2. LLM filtering: does not reliably improve expectancy on available evidence.

### Jalur 3 paths:
- **F3**: redesign entry signal (different TA indicators, pair, or timeframe).
- **Macro wait**: pause until HYPEUSDT trend quality improves.
- **Archive**: preserve pipeline; resume when edge found in paper trading.

---

## Per-Fold LLM Detail

| Fold | Bars eval'd | LLM called | Fast-path | Failures | ta+llm Trades | ta_only Trades |
|------|------------|-----------|-----------|----------|---------------|----------------|
| 8 | 336 | 163 | 173 | 0 | 10 | 11 |
| 9 | 336 | 223 | 113 | 0 | 18 | 18 |
| 10 | 312 | 250 | 62 | 1 | 22 | 25 |
| 11 | 336 | 239 | 97 | 0 | 13 | 18 |

---

*ta_only control: SESSION_C1B_RESULTS.md (V0-baseline, folds 8–11)*
*Reproduce: `python -m scripts.session_c1b2_arm_comparison`*