# TASK: Repo Cleanup — Strip Unvalidated Signal Layers, Keep Validated Infrastructure

**Repo:** `crypto-agents` (branch: create `cleanup/signal-stack-removal` from `main`)
**Goal:** Reduce the codebase to validated, signal-source-agnostic infrastructure. Every component whose contribution to edge was tested and found neutral/negative/unvalidated is removed. The result must be a smaller repo where a future deterministic detector stack (price-action vocabulary: EMA 13/21, fib golden pocket, deviation, liquidity sweep, engulfing) can plug in as the single signal source.

**Discipline:** Work in phased commits (one removal group per commit), keep the test suite green after every commit, update `DOCUMENTATION.md` and `.env.example` in the same commit as the code they describe. Run the Fact-Forcing Gate before editing. No new features in this task — removal and simplification only.

---

## 1. REMOVE (evidence: tested or unvalidated-advisory)

| Component | Files (primary) | Evidence for removal |
|---|---|---|
| LLM reasoning layer | `agents/nodes.py` reasoning_node LLM path, `llm/client.py`, `llm/sanitize.py` | A/B arm C1b.2: ta_plus_llm ≤ ta_only; neutral-to-negative |
| Sub-agent pipeline (OPP-5) | `agents/sub_agents.py` | Depends on LLM layer; never validated |
| Sentiment engine + news | `engines/sentiment_engine.py`, `ingestion/news_poller.py`, `backtest/sentiment_cache.py` | LLM-scored sentiment never showed edge; C1b.2 |
| Whale engine (OPP-1) | `engines/whale_engine.py` | Advisory, never validated |
| On-chain engine (OPP-3) | `engines/onchain_engine.py` | Advisory, never validated |
| NeuroAPI (OPP-4) | `engines/neuroapi_engine.py`, `NEUROBRO_INTEGRATION.md` | Advisory, key-gated, never validated |
| Fear & Greed (OPP-2) | `ingestion/fear_greed.py`, macro_flag CAUTION_GREED path | Advisory, never validated |
| FRED macro regime | `ingestion/fred.py` | Advisory, never validated |
| Hyperliquid ingestion | `ingestion/hyperliquid.py` | Only consumed by OPP-1/3 and advisory funding context |
| Old TA vote stack | `engines/ta_engine.py` EMA200/MACD/ADX vote logic | Session B/C1b: PF ~0.87, structural NO-GO. Keep only pure indicator helpers that the future detector stack will reuse (EMA, ATR, swing high/low utilities) — move them to `engines/indicators.py` |
| On-demand /check analysis | `engines/on_demand.py`, bot `/check` command | Built on removed TA+sentiment stack |

Also remove: their tests, their Prometheus gauges (`agent_hl_*`, `agent_fear_greed_*`, `agent_onchain_*`, `agent_whale_*`), their config vars in `config.py` + `.env.example` (`LLM_*`, `REASONING_*`, `SENTIMENT_*`, `NVIDIA_*`, `SUBAGENT_*`, `NEUROAPI_*`, `FRED_*`, `FEAR_GREED_*`, `ONCHAIN_*`, `WHALE_*`, `HYPERLIQUID_*`, `MIN_SIGNAL_CONFIDENCE`, `DECISION_ARM`), and their `AgentState` fields.

## 2. KEEP (validated or structurally required)

- `risk/risk_gate.py` + profiles — non-bypassable gate, fully tested. Untouched.
- `execution/` — order executor, SL/TP manager (native algo + software backup), paper broker, orderbook depth guard, burst-fill guard. Untouched.
- `backtest/` — walkforward, friction, runner, data_collector, results (runner simplified: no sentiment cache, no LLM).
- `ingestion/` — ws_client, bootstrap, live_source, types.
- `store/`, `api/` (trim removed endpoints/commands), `monitoring/metrics.py` core + `edge.py` + `attribution.py` (schema: drop whale/onchain/fear_greed/sentiment columns via migration note, keep table).
- `scripts/` operational + diagnostic (incl. `diagnose_pull_ledger.py`, `diagnose_mae_mfe.py`) and all `docs/xander/` Phase-0 artifacts (parser, miners, reconstruction) — these are permanent audit tooling.
- All `docs/SESSION_*.md`, `PROJECT_STATUS.md` history — evidence trail is never deleted.

## 3. RESTRUCTURE

1. **SignalSource interface** (`engines/signal_source.py`): `def compute_signal(candles: list[OHLCV], state: MarketContext) -> TradeSignal | None`. Graph shrinks to: `signal_node -> risk_gate -> log`. Ship with a `NullSignalSource` (always HOLD) so the agent loop runs but never trades — the repo is paused by design until a validated source exists.
2. `agents/state.py` — remove dead fields; keep symbol, candles, account, funding_rate/OI (exchange-native, used by risk sizing context), trade_signal, risk_decision, run_mode.
3. `main.py` — asyncio.gather shrinks to: ws_client, agent_loop, monitor_position, telegram bot.
4. `reasoning`/`sentiment`/decision-arm columns in Postgres: keep columns (historical rows), stop writing them; document in `store/postgres.py`.

## 4. Acceptance criteria

- `pytest` green; removed-component tests deleted, no skipped leftovers.
- `grep -ri "litellm\|openrouter\|neuroapi\|fear_greed\|whale\|onchain\|fred" --include="*.py"` returns only historical docs/scripts under `docs/` and `scripts/session_*`/`scripts/xander_*`.
- `docker compose up` boots; agent loop runs with NullSignalSource; `/status` works; kill switch works.
- `requirements.txt` pruned (litellm, langgraph stays — graph still orchestrates; feedparser etc. removed if news-only).
- `DOCUMENTATION.md` rewritten to match reality; `PROJECT_STATUS.md` appended with a short cleanup changelog entry.
- Final: merge branch to `main` only after full suite + boot check pass.

## 5. Out of scope

- No detector implementation (EMA 13/21, fib, deviation, sweep) — that is the next task, with its own spec and pre-registration.
- No changes to risk limits, execution logic, or walk-forward math.