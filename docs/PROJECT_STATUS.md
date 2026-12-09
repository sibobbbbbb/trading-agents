# PROJECT STATUS — crypto-agents

> **As of:** 2026-06-12
> **Branch:** main (adc9b46)
> **State:** PAUSED — signal-stack chapter closed. Development resumes only on
> the conditions stated in §4.

---

## 1. Executive Verdict

**The current signal stack (lagging-TA confirmation scoring + LLM filtering)
has no exploitable edge on HYPEUSDT after costs.**

This was tested across five sequential measurement sessions:

| Session | Question asked | Method | Key numbers | Conclusion |
|---------|----------------|--------|-------------|------------|
| **Diagnosis** | What is killing every live trade? | D1–D5 on 12 live trades, 1m MAE/MFE replay | 0/7 win rate, avg MAE=1.171R > avg MFE=0.628R, SL-hit=7/7, entry lag<3s | Primary signature S2 (late entry at exhaustion); secondary S5 (TP unreachable). Source: [DIAGNOSIS_RESULTS.md](research/DIAGNOSIS_RESULTS.md) |
| **Session A** | Fix safety and ops foundations | Code review + 5 targeted patches, 36 new tests | micro profile gone, burst-fill patched, R:R directional gate added, exit_reason recorded, prod key guard | Safety layer solid. Source: [SESSION_A_SUMMARY.md](research/SESSION_A_SUMMARY.md) |
| **Session B** | Does S2 hold historically? Is there an OOS edge? | 90d walk-forward, 6 folds, ta_only, 15 bps slip / 0.1% fee | PF=0.987, Exp=$-0.094/trade, MAE=0.625R < MFE=1.121R, MFE≥1R in 52% of trades | S2 NOT confirmed historically. S5 is the dominant OOS pattern. Barely negative expectancy. Source: [SESSION_B_BACKTEST.md](research/SESSION_B_BACKTEST.md) |
| **Session C1** | Can F2 partial TP fix S5? | 6-fold simulation, 4-variant grid (baseline/F2/F2+F6/F2+F6+F7) | Best PF=1.170 (F2+F6+F7, 33 trades — statistically thin). All variants NO-GO. | NO-GO: no variant clears PF≥1.3. F2 made 4 of 6 variants worse than baseline. Source: [SESSION_C1_SIMULATION.md](research/SESSION_C1_SIMULATION.md) |
| **Session C1b** | Does NO-GO hold over 180d with correct parameters? | 12-fold expanding OOS, 4 pre-registered variants, fixed F2 runner TP, honest F7 threshold | Best PF=0.870 (V0-baseline). Unseen first-6-folds PF=0.732. F7 gated 0.4% of signals (1/273). | NO-GO confirmed. Base TA signal has no exploitable edge on HYPEUSDT across 180d. Exit engineering cannot manufacture edge the signal does not have. Source: [SESSION_C1B_RESULTS.md](research/SESSION_C1B_RESULTS.md) |
| **Session C1b.2** | Does the LLM reasoning layer add edge over ta_only? | 4-fold arm comparison, folds 8–11, ta_plus_llm vs ta_only V0 control, 875 LLM calls (owl-alpha, 0.1% failure rate) | ta_plus_llm PF=0.996, Exp=$-0.031/trade; ta_only Exp≈$+1.63/trade; LLM blocked 32 net-positive trades ($+1.452/trade avg) | VERDICT (b): LLM layer NEUTRAL/NEGATIVE — blocks winning trades. Source: [SESSION_C1B2_ARM_COMPARISON.md](research/SESSION_C1B2_ARM_COMPARISON.md) |

### Honest caveats (as recorded, not inferred)

**(a) Session B tested `ta_only`; live system ran `ta_plus_llm`.**
Session B was labelled "sentiment-neutralised, decision_arm=ta_only" because
running the full LangGraph pipeline required the VM (Postgres + Redis + LLM API)
and the session ran locally. The backtest therefore validated the TA signal
geometry independently, not the full stack.
Source: [SESSION_B_BACKTEST.md](research/SESSION_B_BACKTEST.md) §Methodology.

**(b) C1b.2 ran without news/whale/on-chain context.**
Postgres auth failed (password mismatch — see §5 Open items), so news history
was unavailable. Sentiment was 0 for all 1,320 bars evaluated. C1b.2 proved
"TA+LLM-without-news has no edge." The question "does full-context LLM add edge?"
was closed by inference: there is no net-positive base signal for the LLM to
improve, and the LLM demonstrably blocks above-average trades when operating
on TA signals alone.
Source: [SESSION_C1B2_ARM_COMPARISON.md](research/SESSION_C1B2_ARM_COMPARISON.md)
§Infrastructure Notes and §Filtered-Trade Outcome.

---

## 2. What Was Fixed and Is Worth Keeping

### Session A — Safety and ops (5 commits: 8fc30c9 → b32c680)

| Fix | What it guards against | File(s) |
|-----|----------------------|---------|
| A1: micro risk profile removed | 15%/trade sizing that turned diagnostic losses into account-threatening drawdowns | [config.py](../config.py) |
| A2: burst-fill race condition patched | Single decision triggering multiple fills before Redis position state was written | [execution/order_executor.py](../execution/order_executor.py), [main.py](../main.py) |
| A3: R:R directional sanity gate | LONG with TP below entry, SHORT with TP above entry (trade 5 scenario) | [risk/risk_gate.py](../risk/risk_gate.py) |
| A4: exit_reason recorded on every close | Null exit_reason required manual price inspection for every post-mortem | [execution/sl_tp_manager.py](../execution/sl_tp_manager.py) |
| A5: production API key guard | Insecure default key (`change_me_in_prod`) reaching a live exchange | [api/main.py](../api/main.py) |

### Validated infrastructure (do not discard)

| Component | Purpose | Location |
|-----------|---------|----------|
| Walk-forward engine | Expanding-window OOS with no look-ahead, fold 0 included by default | [backtest/runner.py](../backtest/runner.py), [backtest/walkforward.py](../backtest/walkforward.py) |
| Friction model | 15 bps slippage + 0.1% fee + Binance 8h funding events | [backtest/friction.py](../backtest/friction.py) |
| 1m MAE/MFE replay | Intra-bar excursion analysis that distinguished S2 from S5 | [scripts/diagnose_mae_mfe.py](../scripts/diagnose_mae_mfe.py) |
| Attribution schema | `signal_attribution`, `decision_audit` tables enable per-bucket edge measurement | [store/postgres.py](../store/postgres.py) |
| Paper broker | Paper fills at next-bar open with costs — live-identical path except order routing | [backtest/runner.py](../backtest/runner.py) |
| Session C1b cache | 4,321 × 1h HYPEUSDT bars (2025-12-13 to 2026-06-11) | `scripts/session_c1b_cache.json` (gitignored) |

---

## 3. What Was Disproven (Do Not Retry)

These hypotheses were tested rigorously and falsified. A future session proposing
them again must present new evidence from outside this data window.

| Hypothesis | Test | Result | Source |
|-----------|------|--------|--------|
| **Partial exit at +1R (F2) fixes the S5 pattern** | C1: 4-variant grid, 6 folds; C1b: 4-variant grid, 12 folds | C1 best PF=1.170 (below gate). C1b V1-F2prime PF=0.865 — worse than V0 baseline (0.870). Root cause: F2 caps profitable runners and generates negative-expectancy bonus trades. | [SESSION_C1_SIMULATION.md §Root-Cause Analysis](research/SESSION_C1_SIMULATION.md), [SESSION_C1B_RESULTS.md §Key C1b Findings](research/SESSION_C1B_RESULTS.md) |
| **F7 cost gate is a useful edge lever** | C1b: F7 threshold set honestly at 50% of 1R | 1 signal gated across all 12 folds (0.4% of 273). RT cost for HYPEUSDT signals is far below any meaningful threshold. F7 is not a useful filter at this price level. | [SESSION_C1B_RESULTS.md §Key C1b Findings](research/SESSION_C1B_RESULTS.md) |
| **LLM reasoning layer (owl-alpha) improves TA signal quality** | C1b.2: 4-fold arm comparison, 875 LLM calls, folds 8–11 | LLM blocked 32/71 V0 entry bars; those filtered trades had $+1.452/trade positive expectancy. ta_plus_llm PF=0.996 vs ta_only Exp≈$+1.63/trade. LLM destroys value by over-sitting on TA-only context. | [SESSION_C1B2_ARM_COMPARISON.md §Filtered-Trade Outcome](research/SESSION_C1B2_ARM_COMPARISON.md) |
| **90-day OOS is a representative data window** | C1b extended to 180d with 12 folds | Session B's 90d window was a favourable stretch (PF=0.987). Full 180d V0 PF=0.870; unseen first-6-folds PF=0.732. The 90d result was upward-biased. | [SESSION_C1B_RESULTS.md §Key C1b Findings](research/SESSION_C1B_RESULTS.md) |

---

## 4. Reopening Conditions

**Development resumes only when a candidate signal satisfies all three gates,
evaluated pre-registered and run once on the existing walk-forward engine:**

```
PF >= 1.3
AND expectancy > $0.00 after costs (15 bps slip / 0.1% fee / funding)
AND worst per-fold DD <= 25%
```

Additional constraints that cannot be waived:
- Fold 0 (earliest available data, typically a stress period) **must be included** — no exclusions.
- The test must be run **once** on the pre-registered window. Re-running after seeing results is in-sample tuning.
- Minimum 30 OOS trades before any metric is interpreted (existing `statistically_meaningful` threshold in `monitoring/edge.py`).

**Expected source of the next candidate signal:**
Rules extracted from the operator's manual trading journal after accumulating
≥ 30 logged trades. Template: TRADING_JOURNAL_TEMPLATE.md.
The operator consistently profits manually on the same pair — the journal is
the fastest path to a hypothesis worth testing.

**F3 (pullback entry redesign) remains a permitted one-shot pre-registered test.**
The rationale: the operator's manual edge is documented to come partly from
entering on pullbacks rather than confirmation prints
(LOSS_DIAGNOSIS_AND_FIX_PLAN.md §F3).
If attempted, it must be combined with the full friction model and evaluated
against the same gate above.

**Do not retry** the disproven items in §3 unless the data window, pair, or
signal architecture changes substantially.

---

## 5. Open Items

| Item | Priority | Detail |
|------|----------|--------|
| **Postgres tunnel auth failure** | HIGH — blocks any VM data work | `asyncpg.exceptions.InvalidPasswordError` at localhost:5433. Docker-compose specifies `POSTGRES_PASSWORD: trader` but the running container rejected these credentials during the C1b.2 session. Must be diagnosed and fixed before the next measurement session. See [SESSION_C1B2_ARM_COMPARISON.md §Infrastructure Notes](research/SESSION_C1B2_ARM_COMPARISON.md). |
| **Open SHORT position (trade 12)** | CONFIRM CLOSED | At last check (2026-06-11), a SHORT @ 53.264 was open on testnet. Kill switch was set. Operator must confirm this position was closed before the VM is paused. See [DIAGNOSIS_RESULTS.md §F0](research/DIAGNOSIS_RESULTS.md). |
| **openrouter/owl-alpha model pinning** | ~~MEDIUM~~ OBSOLETE | Resolved by removal: the LLM reasoning layer was deleted in the 2026-07 signal-stack cleanup (see §6). |
| **Runbook / pause procedure** | DONE | See [docs/runbooks/RUNBOOK_PAUSE_RESUME.md](runbooks/RUNBOOK_PAUSE_RESUME.md). |

---

## 6. Changelog — Signal-Stack Cleanup (2026-07-07, `TASK_REPO_CLEANUP.md`)

Executed on branch `cleanup/signal-stack-removal`, merged to `main`. The repo is
now validated, signal-source-agnostic infrastructure only; the agent runs with
`NullSignalSource` (loop alive, decisions logged, **no trades by design**) until
a validated detector stack is plugged into `engines/signal_source.py`.

**Removed (evidence in parentheses):**
- LLM reasoning layer + llm/ + sub-agent pipeline OPP-5 (C1b.2: ta_plus_llm ≤ ta_only)
- Sentiment engine + news pipeline + sentiment cache (no edge shown, C1b.2)
- Advisory engines OPP-1..4: whale, on-chain, NeuroAPI, Fear & Greed; FRED macro;
  Hyperliquid ingestion (advisory-only, never validated)
- TA vote stack `engines/ta_engine.py` (Session B/C1b: PF ~0.87, structural NO-GO);
  pure helpers preserved in `engines/indicators.py` (EMA, Wilder ATR, swing levels)
- On-demand `/check`, `/agent/macro-flag`, decision-arm A/B plumbing
- Deps pruned: litellm, dspy-ai, pandas-ta

**Kept untouched:** risk gate + profiles, execution stack (native SL/TP, paper
broker, burst-fill guard, depth guard), backtest engine (walk-forward, friction),
ws ingestion, store, edge metrics, all evidence docs/scripts.

**Restructure:** graph is now `signal → risk_gate → log`; `SignalSource` protocol
(`compute_signal(candles, MarketContext) -> TradeSignal | None`) is the single
signal entry point. Legacy Postgres columns retained for historical rows but no
longer written (documented in `store/postgres.py`).

**Verification:** 197 tests green; `docker compose up` boots; live-agent ran
overnight on NullSignalSource (17 cycles, all HOLD→REJECT, zero trades);
`/health`, `/agent/status`, kill-switch halt/resume verified working.

**Next:** deterministic detector stack (EMA 13/21, fib golden pocket, deviation,
liquidity sweep, engulfing) as its own pre-registered task, evaluated against the
§4 reopening gate.
