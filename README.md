# Crypto Trading Agent

[![CI](https://github.com/sibobbbbbb/trading-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/sibobbbbbb/trading-agents/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An autonomous crypto trading agent for Binance USDⓈ-M Futures, built in Python with **LangGraph** as the decision engine and a **non-bypassable deterministic risk gate** between every signal and every order.

The project is also an experiment in measuring, not guessing: every signal layer (TA scoring, an LLM reasoning layer, sentiment, advisory engines) was tested with walk-forward backtests and live paper/micro-account runs, and anything that showed no edge after costs was removed. See [Results](#results).

> **Status:** paused (June 2026). The agent loop runs with a `NullSignalSource` (logs decisions, never trades) until a validated signal source is plugged in. Details in [PROJECT_STATUS.md](docs/PROJECT_STATUS.md).

## Architecture

```
            LangGraph (agents/graph.py)
 START -> signal_node -> risk_gate -> log_node -> END
              |              |            |
     pluggable SignalSource  |     PostgreSQL decision audit
                    deterministic, non-bypassable

            Outside the graph (main.py)
 risk_gate == APPROVE -> execute_order() -> attach SL/TP (native + software backup)
```

Background tasks run in parallel with `asyncio.gather`: candle WebSocket stream, agent loop (every 5 min), position monitor (every 20 s, SL/TP), and a Telegram control bot.

**Key design rules**

- The signal source never touches the order executor. Every signal goes through `risk/risk_gate.py` first: max risk per trade, max leverage, minimum risk:reward, daily drawdown circuit breaker, mandatory stop loss, one open position at a time.
- Kill switch: `POST /agent/halt` sets a Redis key that the executor checks before every order.
- Redis `NX` execution lock prevents one decision from triggering multiple fills before position state is written.
- Every close records an `exit_reason`, and every decision is written to PostgreSQL for attribution.

## Tech stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph |
| Market data & execution | Binance WebSocket + REST via ccxt.pro |
| State / cache | Redis (asyncio) |
| Decision & trade log | PostgreSQL (asyncpg) |
| API | FastAPI + uvicorn |
| Notifications / control | Telegram bot |
| Metrics | Prometheus + Grafana |
| Backtesting | Walk-forward engine with slippage, fee and funding model |
| Runtime | Python 3.12, asyncio, Docker Compose |

## Project structure

```
agents/      LangGraph state, nodes and graph
engines/     SignalSource interface and pure indicator helpers
risk/        Risk gate and volatility/VaR
execution/   Order executor, SL/TP manager, order book guards
ingestion/   Binance WebSocket client and data sources
api/         FastAPI app, kill switch, Telegram notifier and bot
store/       Redis and PostgreSQL clients
monitoring/  Prometheus metrics, edge metrics, attribution
backtest/    Runner, walk-forward folds, friction model, paper broker
scripts/     Operational and research scripts (see scripts/README.md)
deploy/      Prometheus config
docs/        Documentation, research reports, design docs, runbooks
tests/       Pytest suite
main.py      Agent entry point
config.py    Settings loaded from .env
```

## Getting started

Requirements: Python 3.12+, Docker, and a **Binance Futures Testnet** API key (no withdraw permission).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt   # runtime deps + pytest + ruff
cp .env.example .env              # fill in testnet keys, Redis/Postgres URLs, API secret

docker compose up -d redis postgres
python main.py                    # agent loop
# or the API only:
uvicorn api.main:app --port 8000 --reload
```

Full stack (API, agent loop, Redis, PostgreSQL, Prometheus, Grafana):

```bash
docker compose up -d
```

Use `RUN_MODE=paper` for virtual fills with costs and no real orders.

## API

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Health check |
| POST | `/agent/halt` | Kill switch |
| POST | `/agent/resume` | Resume trading |
| GET | `/agent/status` | Agent and position status |
| GET | `/agent/performance` | Edge metrics (expectancy, profit factor, win rate) |
| POST | `/backtest/run` | Start a backtest |
| GET | `/backtest/results`, `/backtest/{run_id}` | Backtest results |

All endpoints except `/health` require the API secret key.

## Testing and linting

```bash
pytest
ruff check .
```

Both run in GitHub Actions on every push and pull request.

The suite (120+ tests) covers the risk gate, graph flow, burst-fill guard, SL/TP manager, order book guards, friction model, walk-forward folds, paper broker, edge metrics and API auth.

## Results

The goal was to find out whether the signal stack has a real edge after costs, using pre-registered tests instead of tuning until it looks good.

| Study | Finding |
|---|---|
| Live trade diagnosis (12 trades, 1m MAE/MFE replay) | Losses came from late entries and unreachable take-profits |
| 90-day walk-forward, 6 folds | TA signal profit factor 0.987, slightly negative after costs |
| 180-day walk-forward, 12 folds, 4 pre-registered variants | Best profit factor 0.870, no variant passed the PF ≥ 1.3 bar |
| LLM layer vs TA-only (875 LLM calls) | The LLM filter blocked net-positive trades and did not add edge |

Conclusion: the base signal had no exploitable edge on HYPEUSDT, so the LLM reasoning, sentiment and advisory layers were removed and the strategy was paused. The infrastructure (risk gate, execution safety, walk-forward engine, friction model, attribution schema) is kept for future signal sources. Full reports are in [docs/research](docs/research).

## Disclaimer

This is a personal research project, not financial advice. Run it on testnet or in paper mode.

## License

[MIT](LICENSE)
