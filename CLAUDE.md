# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an **autonomous crypto trading agent** built on Python, using LangGraph as the orchestrator and DSPy for the reasoning/prompt optimization layer. The system targets Binance (spot first, then futures) and is designed to run on a low-capital micro account.

The LLM backbone is `claude-sonnet-4-20250514`. The LLM **must never have direct access to the order executor** — all signals pass through a deterministic Python risk gate first.

## Intended Project Structure

```
trading-agent/
├── agents/       # LangGraph graph definitions
├── engines/      # ta_engine.py, sentiment_engine.py
├── risk/         # risk_gate.py (non-bypassable validation layer)
├── execution/    # order_executor.py via ccxt
├── ingestion/    # ws_client.py (Binance WebSocket), news_poller.py
├── api/          # FastAPI app, webhook receiver (POST /agent/halt kill switch)
├── store/        # redis_client.py, postgres models
└── monitoring/   # prometheus metrics, pnl tracker
```

## Tech Stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph 0.2+ (stateful graph, conditional edges) |
| Reasoning | DSPy (self-correcting chain-of-thought in `reasoning_node`) |
| LLM | `claude-sonnet-4-20250514` |
| Technical analysis | `pandas-ta` + custom S/R detector |
| Market data | Binance WebSocket via `python-binance` (streaming tick + OHLCV) |
| Exchange execution | `ccxt` (unified API, swap exchange without rewrite) |
| News/sentiment | CryptoPanic API + RSS → LLM scorer (score: -1..1, relevance: 0..1) |
| State/cache | Redis (position state, signal deduplication, rolling 200-candle OHLCV window) |
| Trade log | PostgreSQL via `asyncpg` |
| API layer | FastAPI + uvicorn |
| Metrics | Prometheus + Grafana |
| Runtime | Python + asyncio (not Node/Bun — Python ecosystem owns quant finance libs) |

## LangGraph Pipeline Architecture

The agent runs as a **5-layer stateful graph**:

```
START → [ta_node, sentiment_node]  (parallel)
      → reasoning_node             (merge signals, DSPy chain-of-thought)
      → risk_gate                  (conditional: APPROVE → executor, REJECT → log)
      → order_executor
      → sl_tp_manager
      → state_store
      → END
```

## Risk Gate (Non-Bypassable)

`risk/risk_gate.py` must run before every order. Hard-coded constants — not LLM-controlled:

```python
MAX_RISK_PER_TRADE   = 0.02   # 2% of equity/trade (raised from 1% for micro-account to clear exchange min-notional)
MAX_LEVERAGE         = 3
MIN_RISK_REWARD      = 2.0    # TP must be >= 2x SL distance
MAX_DAILY_DRAWDOWN   = 0.05   # Circuit-breaker: halt if -5% today
MIN_NOTIONAL_BUFFER  = 1.05   # Order must be 5% above exchange minimum
MAX_OPEN_POSITIONS   = 1      # One trade at a time on micro account
REQUIRED_STOP_LOSS   = True   # Hard-block any order without SL
```

Position sizing formula: `position_size = (equity * MAX_RISK_PER_TRADE) / stop_distance`

## Kill Switch

`POST /agent/halt` FastAPI endpoint sets a Redis key that the executor polls every cycle before placing any order. Build this before any live trading code.

## Development Rules

- Always develop against Binance Testnet — never use live API keys during development.
- TA signals are Python dataclasses validated by `risk_gate.py`; LLM output is never passed directly to `order_executor.py`.
- Use `asyncpg` for all Postgres access (not sync drivers).
- Use OCO (One-Cancels-Other) orders immediately after position open to attach both SL and TP atomically.
- Never trade more than 80% of balance in one position — reserve 20% for fees.

## Common Commands (to be filled in as project scaffolds)

```bash
# Run the agent (once implemented)
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload

# Docker Compose (local dev)
docker compose up -d

# Run tests
pytest engines/ risk/ --asyncio-mode=auto
```
