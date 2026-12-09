# Crypto Trading Agent — System Design

**Date:** 2026-05-17
**Approach:** Modular Monolith (single Python process, strict internal package boundaries)
**Status:** Approved

---

## 1. Overall Architecture & Module Structure

The system is a single Python process (one Docker container) composed of isolated internal packages. The only shared data structure between packages is the `AgentState` dataclass that flows through the LangGraph graph. Packages do not import from each other except through well-defined function signatures.

```
crypto-agents/
├── ingestion/          # WebSocket client, news poller, data source abstraction
├── engines/            # ta_engine.py, sentiment_engine.py
├── llm/                # LLM abstraction layer (swap providers via config)
├── agents/             # LangGraph graph definition, nodes, state schema
├── risk/               # risk_gate.py — non-bypassable validation
├── execution/          # order_executor.py, sl_tp_manager.py via ccxt
├── store/              # Redis client, PostgreSQL models (asyncpg)
├── api/                # FastAPI app, endpoints, Telegram notifier
├── monitoring/         # Prometheus metrics, health probes
├── backtest/           # Historical data replay, backtest runner
├── config.py           # All env vars in one place (pydantic-settings)
└── main.py             # Entry point: wires everything together, starts graph
```

**Config:** All secrets and tunable parameters (API keys, risk constants, LLM provider, exchange, trading pair) live in `config.py` backed by environment variables. `.env.local` for dev, `.env.prod` for VPS — Docker Compose loads the right one per environment. Key configurable values include `MIN_SIGNAL_CONFIDENCE` (default 0.6) and `NEWS_POLL_INTERVAL_SECONDS` (default 300).

---

## 2. Data Ingestion & Storage

### Live Data Sources

Two concurrent async loops:

1. **Binance WebSocket** (`ingestion/ws_client.py`) — subscribes to `kline_1m` and `kline_1h` streams via `python-binance`. Each closed candle is parsed into an `OHLCV` dataclass and pushed into Redis. Redis holds a rolling window of the last 500 candles per timeframe.

2. **News Poller** (`ingestion/news_poller.py`) — polls CryptoPanic public API every 5 minutes, deduplicates by article ID stored in Redis, enqueues new items for the sentiment engine.

### Data Source Abstraction

Both live sources implement a common `DataSource` protocol, enabling the same LangGraph graph to run against live data or historical replays without modification:

```python
class DataSource(Protocol):
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]: ...
    async def get_news(self, symbol: str) -> list[NewsItem]: ...
```

- `LiveDataSource` — wraps WebSocket + Redis reads
- `BacktestDataSource` — reads from PostgreSQL historical data and replays candles chronologically

### Storage

| Store | Contents |
|---|---|
| Redis | Rolling OHLCV windows, signal deduplication keys, position state, kill switch flag |
| PostgreSQL | Trade log, OHLCV historical data (for backtesting), agent decision log |

---

## 3. Analysis Engines & LLM Abstraction

### TA Engine (`engines/ta_engine.py`)

Pure function: takes `list[OHLCV]`, returns `TASignal`. Computes:
- EMA(9), EMA(21), EMA(200) on the 1h timeframe via `pandas-ta`
- Support/resistance levels from rolling swing high/low pivot detection
- Bias: `BULLISH` if price > EMA200 and EMA9 > EMA21 and price near support; `BEARISH` for the inverse; `NEUTRAL` otherwise
- Suggested entry, stop-loss, and take-profit prices derived from nearest S/R levels

Fully unit-testable with static candle fixtures — no side effects.

### Sentiment Engine (`engines/sentiment_engine.py`)

Takes `list[NewsItem]`, returns `SentimentSignal` with an aggregated score (-1.0 to 1.0). For each item, calls the LLM via the abstraction layer to produce `{score: float, relevance: float}`. Aggregates the last 20 items weighted by relevance. If `AgentState.macro_flag == "HIGH_RISK"`, overrides to neutral regardless of score. The sentiment engine sets `macro_flag = "HIGH_RISK"` when the aggregate weighted score drops below -0.7; it clears back to `"NORMAL"` when the score rises above -0.3. It can also be set manually via `POST /agent/macro-flag`.

### LLM Abstraction (`llm/`)

Uses **LiteLLM** as the provider-switching layer. Entire LLM configuration is two env vars:

```
LLM_MODEL=claude-sonnet-4-20250514   # or gpt-4o, gemini/gemini-pro, openrouter/...
LLM_API_KEY=sk-...
```

`llm/client.py` exposes one async function:
```python
async def complete(prompt: str, response_format: type) -> T: ...
```

All engines and the reasoning node call only this function. Zero provider-specific imports outside `llm/`. Switching provider = changing `.env`, not touching engine code.

---

## 4. LangGraph Agent Graph & Risk Gate

### Agent State (`agents/state.py`)

```python
@dataclass
class AgentState:
    symbol: str
    candles_1m: list[OHLCV]
    candles_1h: list[OHLCV]
    news: list[NewsItem]
    ta_signal: TASignal | None
    sentiment_signal: SentimentSignal | None
    trade_signal: TradeSignal | None      # output of reasoning_node
    risk_decision: RiskDecision | None
    account: AccountState
    macro_flag: str                       # "NORMAL" | "HIGH_RISK"
    run_mode: str                         # "live" | "backtest"
```

### Graph Topology (`agents/graph.py`)

```
START
  ├── ta_node          ─┐
  └── sentiment_node   ─┴→ reasoning_node → risk_gate_node
                                                  │
                              ┌───────────────────┴──────────────────┐
                           APPROVE                              REJECT / HALT
                              │                                       │
                        executor_node                          log_node
                              │
                         sl_tp_node
                              │
                       state_store_node
                              │
                             END
```

`ta_node` and `sentiment_node` run in parallel via LangGraph's native fan-out. `reasoning_node` merges both signals using a DSPy chain-of-thought prompt and produces a `TradeSignal` (entry, SL, TP, direction, confidence). If confidence is below `MIN_SIGNAL_CONFIDENCE` (default 0.6), it emits `TradeSignal(action="HOLD")`.

**Tick frequency:** The graph fires once per closed 1h candle — this is the primary decision timeframe. 1m candles are used only by `sl_tp_manager` for intra-candle position monitoring, not for new signal generation.

### Risk Gate (`risk/risk_gate.py`)

Runs synchronously — no LLM involved. Hard-coded constants (not configurable via env):

```python
MAX_RISK_PER_TRADE  = 0.01   # 1% of account equity per trade
MAX_LEVERAGE        = 3
MIN_RISK_REWARD     = 2.0    # TP must be >= 2x SL distance
MAX_DAILY_DRAWDOWN  = 0.05   # Circuit-breaker: halt if -5% today
MIN_NOTIONAL_BUFFER = 1.20   # Order must be 20% above exchange minimum
MAX_OPEN_POSITIONS  = 1      # One trade at a time
REQUIRED_STOP_LOSS  = True   # Hard-block any order without SL
```

Position sizing formula: `position_size = (equity * MAX_RISK_PER_TRADE) / stop_distance`

Returns:
- `RiskDecision.approve(position_size)` → graph routes to `executor_node`
- `RiskDecision.reject(reason)` → graph routes to `log_node`
- `RiskDecision.halt(reason)` → sets Redis kill switch key + fires Telegram alert; graph routes to `log_node`

---

## 5. Order Execution & Position Management

### Order Executor (`execution/order_executor.py`)

Polls Redis kill switch key before every execution — if set, skips immediately. Uses `ccxt.pro` (async):

```
EXCHANGE=binance          # swap to bybit, okx, etc. without code changes
EXCHANGE_TESTNET=true     # flips to testnet URLs automatically
```

Execution flow:
1. Place market order for calculated `position_size`
2. Confirm fill via order status poll (retry up to 3× with exponential backoff)
3. On confirmed fill, hand off entry price + filled size to `sl_tp_manager`
4. On partial fill, size down the SL/TP to match actual filled quantity
5. On failure after 3 retries, emit `RiskDecision.reject("execution_failed")` and log

### SL/TP Manager (`execution/sl_tp_manager.py`)

Places an OCO order immediately after fill confirmation, attaching SL and TP atomically. Polls position status every 30 seconds. When either leg triggers, writes the closed trade to PostgreSQL and sends a Telegram summary.

**Position state:** `position:{symbol}` Redis key holds current open position. `MAX_OPEN_POSITIONS = 1` enforced by the risk gate checking this key — if a position is open, all new signals are rejected with `"position_already_open"`.

---

## 6. API, Kill Switch & Notifications

### FastAPI Endpoints (`api/main.py`)

All endpoints require a Bearer token (`API_SECRET_KEY` env var):

```
POST /agent/halt              # set Redis kill switch
POST /agent/resume            # clear Redis kill switch
GET  /agent/status            # running|halted, open position, daily PnL, last signal
POST /agent/macro-flag        # body: {"flag": "HIGH_RISK"|"NORMAL"}
GET  /health                  # Docker healthcheck
POST /backtest/run            # trigger backtest (symbol, date range, timeframe)
GET  /backtest/{run_id}       # fetch backtest results as JSON
GET  /metrics                 # Prometheus scrape endpoint
```

### Telegram Notifier (`api/telegram.py`)

Thin wrapper around Telegram Bot API using `httpx` — no third-party Telegram library needed.

| Event | Notification |
|---|---|
| Trade opened | Symbol, direction, entry, SL, TP, position size |
| Trade closed | Exit price, PnL (USDT + %), hold duration |
| Risk gate reject | Reason string |
| Daily drawdown halt | "Agent halted — daily drawdown limit reached" |
| Agent restart | "Agent restarted after crash" |
| Backtest complete | Win rate, total PnL, max drawdown summary |

**Telegram bot commands** (`/status`, `/halt`, `/resume`) call the FastAPI endpoints internally — control the agent from your phone without touching the server.

---

## 7. Backtesting Mode

### Historical Data Collection (`backtest/data_collector.py`)

One-time script to fetch and store historical OHLCV from Binance REST API via `ccxt`:

```bash
python -m backtest.collect --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31
```

Stores to PostgreSQL. Run before any backtest.

### Backtest Runner (`backtest/runner.py`)

`BacktestDataSource` reads candles from PostgreSQL chronologically and feeds them into the same LangGraph graph one candle at a time. Sentiment is set to neutral during backtests (no historical CryptoPanic data on free tier; static news fixtures can be provided optionally).

**Execution simulation:** Orders fill at the close price of the signal candle (conservative). No slippage model in v1 — known limitation.

### Results (`backtest/results.py`)

Writes `BacktestResult` to PostgreSQL after run completes:
- Equity curve (balance per candle)
- Per-trade log (entry, exit, PnL, hold duration)
- Aggregate stats: total return, win rate, max drawdown, Sharpe ratio, total fees paid

Retrieved via `GET /backtest/{run_id}` as JSON. No chart rendering — import into spreadsheet or Jupyter for visualization.

---

## 8. Monitoring & Deployment

### Prometheus Metrics (`monitoring/metrics.py`)

| Metric | Type | Description |
|---|---|---|
| `agent_signals_total{action}` | Counter | LONG/SHORT/HOLD signals fired |
| `agent_risk_rejections_total{reason}` | Counter | Rejection breakdown by reason |
| `agent_daily_pnl_usdt` | Gauge | Current day PnL |
| `agent_equity_usdt` | Gauge | Total account equity |
| `agent_open_position` | Gauge | 1 if position open, 0 if not |
| `agent_graph_latency_seconds` | Histogram | Time from signal to order placed |

Grafana alerts fire Telegram notifications at 3% daily drawdown (warning) and 5% (halt).

### Docker Compose

```
services:
  agent        # trading agent
  redis        # state, rolling OHLCV, kill switch
  postgres     # trade log, historical OHLCV, backtest results
  prometheus   # metrics scraper
  grafana      # dashboards + alerts
```

- `docker-compose.override.yml` — local dev (source volume mount, hot reload, Testnet)
- `docker-compose.prod.yml` — VPS (`restart: always`, live API keys from `.env.prod`)

### Deployment Flow

```bash
# Local dev
docker compose up -d

# VPS (live)
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

### Restart Resilience

Docker `restart: always` policy. On restart, the agent reads open position state from Redis and PostgreSQL before resuming — no orphaned positions.

---

## Known Limitations (v1)

- No slippage model in backtesting — fill at candle close is optimistic
- No historical news replay — sentiment is neutral during backtests
- TradingView webhook integration deferred to a future version
- Single trading pair and single exchange at a time (enforced by `MAX_OPEN_POSITIONS = 1`)
