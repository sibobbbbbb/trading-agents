# Crypto Trading Agent — Dokumentasi Lengkap

> **Autonomous crypto trading agent** berbasis Python, menggunakan **LangGraph** sebagai orkestrator stateful dan **DSPy/LiteLLM** sebagai lapisan reasoning/prompt optimization.  
> Menargetkan **Binance** (spot → futures) dan dirancang untuk akun mikro dengan modal rendah.

---

## Daftar Isi

1. [Arsitektur Sistem](#1-arsitektur-sistem)
2. [Tech Stack](#2-tech-stack)
3. [Struktur Direktori](#3-struktur-direktori)
4. [Setup & Instalasi](#4-setup--instalasi)
5. [Konfigurasi](#5-konfigurasi)
6. [LangGraph Pipeline](#6-langgraph-pipeline)
7. [Komponen Detail](#7-komponen-detail)
   - [7.1 Agents — State & Graph](#71-agents--state--graph)
   - [7.2 Engines — TA & Sentiment](#72-engines--ta--sentiment)
   - [7.3 Risk Gate](#73-risk-gate)
   - [7.4 Execution — Order Executor & SL/TP Manager](#74-execution--order-executor--sltp-manager)
   - [7.5 Ingestion — WebSocket, News Poller, Data Source](#75-ingestion--websocket-news-poller-data-source)
   - [7.6 LLM Client](#76-llm-client)
   - [7.7 API Layer — FastAPI, Telegram, Kill Switch](#77-api-layer--fastapi-telegram-kill-switch)
   - [7.8 Store — Redis & PostgreSQL](#78-store--redis--postgresql)
   - [7.9 Monitoring — Prometheus Metrics](#79-monitoring--prometheus-metrics)
   - [7.10 Backtesting Engine](#710-backtesting-engine)
8. [API Endpoints](#8-api-endpoints)
9. [Testing](#9-testing)
10. [Deployment](#10-deployment)
11. [Development Guide](#11-development-guide)

---

## 1. Arsitektur Sistem

Sistem berjalan sebagai **stateful graph 5 lapisan** di mana setiap node adalah coroutine Python asinkronus terpisah:

```
                      ┌───────────────────┐
                      │      START        │
                      └────────┬──────────┘
                               │
                    ┌──────────┴──────────┐
                    │                     │
              ┌─────▼─────┐        ┌──────▼──────┐
              │  ta_node   │        │sentiment_node│
              │ (TA Engine)│        │(Sentiment)   │
              └─────┬─────┘        └──────┬───────┘
                    │                     │
                    └──────────┬──────────┘
                               │
                      ┌───────▼────────┐
                      │  reasoning_node │  ← DSPy/LiteLLM chain-of-thought
                      │  (LLM merger)   │
                      └───────┬────────┘
                              │
                      ┌───────▼────────┐
                      │   risk_gate     │  ← NON-BYPASSABLE, deterministik
                      │  (conditional)  │
                      └───────┬────────┘
                              │
              ┌───────────────┼───────────────┐
              │ APPROVE       │ REJECT/HALT    │
              ▼               ▼                │
      ┌───────────────┐      │                │
      │ order_executor │     │                │
      └───────┬───────┘      │                │
              │              │                │
      ┌───────▼───────┐     │                │
      │ sl_tp_manager  │     │                │
      │ (OCO attach)   │     │                │
      └───────┬───────┘     │                │
              │              │                │
              └──────┬───────┘                │
                     │                        │
              ┌──────▼──────┐                 │
              │  log_node   │◄────────────────┘
              │ (Postgres)  │
              └──────┬──────┘
                     │
              ┌──────▼──────┐
              │ state_store  │
              └──────┬──────┘
                     │
              ┌──────▼──────┐
              │     END     │
              └─────────────┘
```

**Prinsip desain inti:** LLM (sentiment + reasoning) **tidak pernah memiliki akses langsung ke order executor**. Semua sinyal melewati `risk_gate.py` deterministik yang hanya bisa menyetujui trade yang memenuhi aturan keras (hard-coded constants, bukan dari LLM).

---

## 2. Tech Stack

| Lapisan | Teknologi | Versi |
|---|---|---|
| **Orkestrasi** | LangGraph | 0.2.28+ |
| **Reasoning LLM** | LiteLLM (multi-provider) | 1.45.0 |
| **Optimisasi Prompt** | DSPy (terintegrasi via LiteLLM) | 2.5.17 |
| **Analisis Teknikal** | pandas-ta + custom S/R detector | 0.4.71b0 |
| **Data Pasar** | Binance WebSocket via ccxt.pro | 4.3.89 |
| **Eksekusi Exchange** | ccxt (unified API) | 4.3.89 |
| **Berita & Sentimen** | CryptoPanic API + RSS → LLM scorer | — |
| **State / Cache** | Redis (asyncio) | 5.0.8 |
| **Trade Log** | PostgreSQL (asyncpg) | 0.29.0 |
| **API Layer** | FastAPI + uvicorn | 0.115.0 |
| **Metrik** | Prometheus + Grafana | — |
| **Runtime** | Python 3.12 + asyncio | — |
| **Container** | Docker Compose | — |

## 3. Struktur Direktori

```
crypto-agents/
│
├── agents/                  # LangGraph graph definitions & nodes
│   ├── graph.py             # StateGraph builder, conditional routing
│   ├── nodes.py             # Setiap fungsi node (ta, sentiment, reasoning, risk, log)
│   └── state.py             # Dataclasses: AgentState, TradeSignal, RiskDecision, AccountState
│
├── api/                     # FastAPI app & notifikasi
│   ├── main.py              # FastAPI app, kill switch, backtest endpoints
│   └── telegram.py          # Notifikasi Telegram (trade open/close, error, halt)
│
├── backtest/                # Backtesting engine
│   ├── data_collector.py    # CLI untuk menarik data historis dari exchange
│   ├── results.py           # Kalkulasi performa (return, drawdown, Sharpe)
│   ├── runner.py            # Backtest runner: replay historis melalui graph
│   └── source.py            # BacktestDataSource (mimik LiveDataSource)
│
├── engines/                 # Mesin analisis
│   ├── ta_engine.py         # Technical analysis: EMA cross, S/R detection
│   ├── sentiment_engine.py  # LLM-based news scoring
│   └── types.py             # TASignal, SentimentSignal, Bias enum
│
├── execution/               # Eksekusi order & manajemen posisi
│   ├── order_executor.py    # Market order via ccxt.pro, kill switch poll
│   └── sl_tp_manager.py     # OCO attach, position monitoring, close detection
│
├── ingestion/               # Data ingestion
│   ├── bootstrap.py         # Pre-load historical OHLCV ke Redis
│   ├── live_source.py       # LiveDataSource (baca candle dari Redis)
│   ├── news_poller.py       # RSS feed poller (CoinDesk, CoinTelegraph, Decrypt)
│   ├── types.py             # OHLCV, NewsItem dataclass, DataSource protocol
│   └── ws_client.py         # Binance WebSocket streaming (1m, 1h)
│
├── llm/                     # LLM client
│   └── client.py            # LiteLLM wrapper: JSON extraction, retry, model routing
│
├── monitoring/              # Prometheus metrics
│   └── metrics.py           # Counter, Gauge, Histogram
│
├── risk/                    # Risk gate (NON-BYPASSABLE)
│   └── risk_gate.py         # Validasi: R:R, drawdown, notional, sizing
│
├── store/                   # State & persistence
│   ├── postgres.py          # asyncpg pool, schema (OHLCV, trades, decisions, backtest)
│   └── redis_client.py      # Redis asyncio client singleton
│
├── tests/                   # Unit tests (pytest + pytest-asyncio)
│   ├── conftest.py          # Helper: make_candles()
│   ├── agents/
│   │   └── test_graph.py    # Graph integration test
│   ├── api/
│   │   └── test_endpoints.py # FastAPI endpoint tests
│   ├── backtest/
│   │   └── test_runner.py   # BacktestDataSource tests
│   ├── engines/
│   │   ├── test_ta_engine.py
│   │   └── test_sentiment_engine.py
│   └── risk/
│       └── test_risk_gate.py
│
├── config.py                # Pydantic BaseSettings (.env)
├── main.py                  # Entry point: asyncio.gather semua service
├── Dockerfile               # Python 3.12-slim
├── docker-compose.yml       # agent, redis, postgres, prometheus, grafana
├── docker-compose.override.yml  # Dev override: hot-reload, live-agent
├── docker-compose.prod.yml  # Prod: .env.prod
├── prometheus.yml           # Scrape config
├── requirements.txt         # Dependencies pinned
├── .env.example             # Template env
├── CLAUDE.md                # Petunjuk untuk Claude Code
├── BRIEF.md                 # Evaluasi framework & roadmap (Indonesian)
└── DOCUMENTATION.md         # Dokumentasi ini
```

## 4. Setup & Instalasi

### Prasyarat

- Python 3.12+
- Docker & Docker Compose (untuk Redis, PostgreSQL, Prometheus, Grafana)
- Akun Binance Testnet (untuk development)

### Instalasi Lokal

```bash
# 1. Clone repository
git clone <repo-url>
cd crypto-agents

# 2. Buat virtual environment
python -m venv .venv
source .venv/bin/activate  # Linux/Mac
.venv\Scripts\activate     # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Salin .env.example ke .env dan isi konfigurasi
cp .env.example .env
# Edit .env: isi API key Binance Testnet, LLM API key, dll.

# 5. Jalankan infrastruktur (Redis + PostgreSQL)
docker compose up -d redis postgres

# 6. Jalankan agent
python main.py

# Atau jalankan API server saja:
uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
```

### Setup Docker Lengkap

```bash
# Build & jalankan semua service
docker compose up -d

# Lihat log agent
docker compose logs -f agent

# Service yang berjalan:
# - agent        (FastAPI)     → http://localhost:8000
# - redis        (Redis)       → localhost:6379
# - postgres     (PostgreSQL)  → localhost:5432
# - prometheus   (Metrics)     → http://localhost:9090
# - grafana      (Dashboard)   → http://localhost:3000
```

## 5. Konfigurasi

Semua konfigurasi via file `.env` (atau environment variables), divalidasi oleh `config.py` menggunakan Pydantic `BaseSettings`.

### Variabel Environment

| Variabel | Wajib | Default | Deskripsi |
|---|---|---|---|
| `EXCHANGE` | Ya | `binance` | Exchange ID (ccxt format) |
| `EXCHANGE_TESTNET` | Ya | `true` | Gunakan sandbox/testnet |
| `EXCHANGE_API_KEY` | Ya | — | API key exchange |
| `EXCHANGE_API_SECRET` | Ya | — | API secret exchange |
| `TRADING_SYMBOL` | Ya | `BTCUSDT` | Pair yang di-trade |
| `LLM_API_KEY` | Ya | — | API key untuk LiteLLM |
| `LLM_MODEL` | Tidak | `claude-sonnet-4-20250514` | Model default |
| `SENTIMENT_LLM_MODEL` | Tidak | — | Model untuk sentiment (fallback ke LLM_MODEL) |
| `REASONING_LLM_MODEL` | Tidak | — | Model untuk reasoning (fallback ke LLM_MODEL) |
| `MIN_SIGNAL_CONFIDENCE` | Tidak | `0.75` | Threshold confidence minimum |
| `REDIS_URL` | Ya | `redis://redis:6379` | Redis connection string |
| `DATABASE_URL` | Ya | `postgresql://trader:trader@postgres:5432/trading` | PostgreSQL connection string |
| `TELEGRAM_BOT_TOKEN` | Tidak | — | Bot token Telegram (opsional) |
| `TELEGRAM_CHAT_ID` | Tidak | — | Chat ID Telegram (opsional) |
| `API_SECRET_KEY` | Ya | `dev_secret` | Secret key untuk API auth |
| `API_PORT` | Tidak | `8000` | Port FastAPI |
| `NEWS_POLL_INTERVAL_SECONDS` | Tidak | `300` | Interval polling berita (detik) |
| `CRYPTOPANIC_API_KEY` | Tidak | `free` | API key CryptoPanic |

### Model Routing

LLM client mendukung **role-based model routing**:
- `role="reasoning"` → menggunakan `REASONING_LLM_MODEL` → fallback ke `LLM_MODEL`
- `role="sentiment"` → menggunakan `SENTIMENT_LLM_MODEL` → fallback ke `LLM_MODEL`

Ini memungkinkan penggunaan model berbeda (misal: model murah untuk sentiment, model mahal untuk reasoning).

---

## 6. LangGraph Pipeline

### Graph Definition (`agents/graph.py`)

Graf didefinisikan sebagai `StateGraph[AgentState]` dengan node-node berikut:

| Node | Fungsi | Input | Output |
|---|---|---|---|
| `ta_node` | Hitung sinyal teknikal | `candles_1h` | `ta_signal` |
| `sentiment_node` | Hitung sinyal sentimen | `news`, `macro_flag` | `sentiment_signal`, `macro_flag` |
| `reasoning_node` | Gabungkan sinyal + LLM reasoning | `ta_signal`, `sentiment_signal`, `account` | `trade_signal` |
| `risk_gate_node` | Validasi risiko | `trade_signal`, `account` | `risk_decision` |
| `log_node` | Log ke PostgreSQL | Semua state | — |
| `state_store_node` | Simpan state ke Redis | Semua state | — |

### Routing Logic

```python
def _route_risk(state: AgentState) -> str:
    if state.risk_decision.status == RiskDecisionStatus.APPROVE:
        return "executor"    # → log_node (sebenarnya dirutekan ke log setelah approve)
    return "log"             # → log_node (reject/halt langsung di-log)
```

> **Catatan:** Dalam implementasi saat ini, routing `"executor"` dan `"log"` sama-sama menuju `log_node`. Eksekusi order sebenarnya terjadi di `main.py` loop setelah `graph.ainvoke()` selesai, bukan di dalam graph. Ini adalah desain yang memisahkan tanggung jawab: graph = decision engine, main loop = execution.

### Agent Loop (`main.py`)

Loop utama berjalan setiap `TICK_INTERVAL` (60 detik):

1. Ambil candle 1h terbaru dari LiveDataSource (min 210 candle)
2. Ambil news dari antrian
3. Ambil macro_flag dari Redis
4. Fetch account state dari exchange
5. Buat `AgentState`
6. Jalankan `graph.ainvoke(state)` — measure latency via Prometheus
7. Jika `risk_decision == APPROVE` → `execute_order()` → `attach_oco()`
8. Jika `risk_decision == HALT` → notifikasi Telegram
9. Update metrik Prometheus

---

## 7. Komponen Detail

### 7.1 Agents — State & Graph

#### `agents/state.py`

**Dataclasses utama:**

```python
@dataclass
class TradeSignal:
    action: str        # "LONG" | "SHORT" | "HOLD"
    entry: float
    stop_loss: float
    take_profit: float
    confidence: float  # 0.0 - 1.0
    reasoning: str

@dataclass
class RiskDecision:
    status: str        # "APPROVE" | "REJECT" | "HALT"
    reason: str
    position_size: float

@dataclass
class AccountState:
    total_equity_usdt: float
    available_balance_usdt: float
    daily_pnl_pct: float
    open_positions: int
    exchange_min_notional: float

@dataclass
class AgentState:
    symbol: str
    candles_1m: list[OHLCV]
    candles_1h: list[OHLCV]
    news: list[NewsItem]
    ta_signal: TASignal | None
    sentiment_signal: SentimentSignal | None
    trade_signal: TradeSignal | None
    risk_decision: RiskDecision | None
    account: AccountState | None
    macro_flag: str            # "NORMAL" | "HIGH_RISK"
    run_mode: str              # "live" | "backtest"
```

#### `agents/nodes.py`

**`ta_node`** — Memanggil `compute_ta_signal(candles_1h)` jika tersedia >= 210 candle.

**`sentiment_node`** — Memanggil `compute_sentiment_signal(news, macro_flag)` secara paralel, lalu update `macro_flag` berdasarkan skor sentimen.

**`reasoning_node`** — Node paling kompleks:
1. Jika TA atau sentiment signal tidak ada → `HOLD`
2. Hitung konteks: trend (SMA5 vs SMA20), 24h range, daily drawdown
3. Buat prompt LLM yang mencakup:
   - Market context (price, range, trend)
   - TA signal (bias, entry, SL, TP)
   - Sentiment & risk context
   - Decision rules (5 aturan keras)
4. Panggil LLM via `complete()` dengan response format structur
5. Jika confidence < `MIN_SIGNAL_CONFIDENCE` → override ke `HOLD`

**`risk_gate_node`** — Delegasi ke `risk_gate.validate()`.

**`log_node`** — Insert ke tabel `agent_decisions` di PostgreSQL.

### 7.2 Engines — TA & Sentiment

#### `engines/ta_engine.py`

**Technical Analysis Engine** menggunakan `pandas-ta`:

- **EMA(9), EMA(21), EMA(200)** — dihitung dari dataframe OHLCV
- **Support/Resistance Detection** — rolling window max/min 20 periode
- **Logika sinyal:**
  - **BULLISH** jika: `price > EMA200`, `EMA9 > EMA21`, price dekat support (< 2%)
  - **BEARISH** jika: `price < EMA200`, `EMA9 < EMA21`, price dekat resistance (< 2%)
  - **NEUTRAL** jika tidak keduanya
- **Entry/SL/TP:**
  - BULLISH: entry = price, SL = support * 0.995, TP = entry + (entry - SL) * 2.1
  - BEARISH: entry = price, SL = resistance * 1.005, TP = entry - (SL - entry) * 2.1
  - NEUTRAL: entry = price, SL/TP based on S/R

#### `engines/sentiment_engine.py`

**Sentiment Engine** menggunakan LLM untuk memberi skor berita:

- Untuk setiap item berita: LLM diminta mengembalikan `{score: -1..1, relevance: 0..1}`
- Agregasi: **weighted average** berdasarkan relevance
- Maksimal 20 item berita per siklus
- Jika `macro_flag == "HIGH_RISK"` → force score = 0.0 (ignore sentiment)
- **Macro flag update:**
  - `sentiment_score < -0.7` → `HIGH_RISK`
  - `sentiment_score > -0.3` → `NORMAL`
  - Di antara -0.7 dan -0.3 → pertahankan flag saat ini

### 7.3 Risk Gate

**File:** `risk/risk_gate.py` — **NON-BYPASSABLE**, deterministik, hard-coded constants.

#### Konstanta

| Konstanta | Nilai | Deskripsi |
|---|---|---|
| `MAX_RISK_PER_TRADE` | `0.01` (1%) | Risiko maks per trade dari equity |
| `MIN_RISK_REWARD` | `2.0` | Minimal risk-reward ratio (TP ≥ 2× SL) |
| `MAX_DAILY_DRAWDOWN` | `0.05` (5%) | Circuit-breaker drawdown harian |
| `MIN_NOTIONAL_BUFFER` | `1.20` | Order harus 20% di atas minimum exchange |
| `MAX_OPEN_POSITIONS` | `1` | Satu posisi terbuka maksimal |

#### Alur Validasi

1. **HOLD check** → reject jika action = HOLD
2. **Daily drawdown** → HALT jika `daily_pnl_pct <= -5%`
3. **Max open positions** → reject jika sudah ada posisi
4. **Stop loss defined** → reject jika SL = 0
5. **Stop distance** → reject jika entry = SL
6. **Risk:Reward** → reject jika TP/SL < 2.0
7. **Position sizing** → `size = (equity * 0.01) / stop_distance`
8. **Available balance cap** → size dibatasi 95% available balance
9. **Notional minimum** → reject jika `size * entry < exchange_min * 1.2`
10. **Fee check** → reject jika estimasi fee > 10% equity

Semua trade yang lolos akan mendapat `RiskDecision.approve(position_size=...)`.

### 7.4 Execution — Order Executor & SL/TP Manager

#### `execution/order_executor.py`

- Menggunakan **ccxt.pro** (async WebSocket-ready)
- Singleton exchange instance dengan sandbox mode untuk testnet
- **Kill switch poll** — cek Redis key `agent:kill_switch` sebelum setiap order
- **Market order** dengan retry (3 percobaan, exponential backoff)
- Poll status order hingga 10 detik sampai `closed`
- `fetch_account_state()` — ambil balance USDT dari exchange

#### `execution/sl_tp_manager.py`

- **`attach_oco()`** — Setelah posisi terbuka:
  1. Simpan posisi ke Redis (`position:{symbol}`)
  2. Kirim **OCO order** (One-Cancels-Other): take profit limit + stop loss
- **`monitor_position()`** — Background task:
  1. Poll Redis setiap 30 detik
  2. Cek open orders di exchange
  3. Jika tidak ada open orders → posisi ditutup (SL/TP ter-eksekusi oleh OCO)
  4. Catat trade ke PostgreSQL via `_record_closed_trade()`
  5. Panggil callback `on_close_callback` → notifikasi Telegram

### 7.5 Ingestion — WebSocket, News Poller, Data Source

#### `ingestion/ws_client.py`

- **Binance WebSocket** via `ccxt.pro.watch_ohlcv()`
- Subscribe ke **2 timeframe**: `1m` dan `1h`
- Menyimpan candle yang **sudah tertutup** (candles[-2]) ke Redis
- Rolling window: maks 500 candle per key (`ltrim`)
- Auto-reconnect dengan delay 5 detik

#### `ingestion/news_poller.py`

- Poll 3 RSS feed setiap `NEWS_POLL_INTERVAL_SECONDS` (default 300 detik):
  - CoinDesk RSS
  - CoinTelegraph RSS
  - Decrypt RSS
- Parse XML → `NewsItem` dataclass
- **Deduplication** via Redis (key `news:seen:{md5(guid)}`, TTL 24 jam)
- Item baru dimasukkan ke `asyncio.Queue` untuk diproses agent

#### `ingestion/bootstrap.py`

- **Pre-load historical OHLCV** dari exchange ke Redis saat startup
- Memastikan agent punya data cukup (250+ candle) untuk kalkulasi EMA-200
- Hanya fetch jika jumlah candle di Redis kurang dari limit

#### `ingestion/live_source.py`

- `LiveDataSource.get_candles()` — baca N candle terakhir dari Redis list
- `LiveDataSource.get_news()` — baca 20 news item terakhir dari Redis

#### `ingestion/types.py`

```python
@dataclass
class OHLCV:
    symbol, timeframe, open_time, open, high, low, close, volume

@dataclass
class NewsItem:
    id, title, url, published_at, currencies

class DataSource(Protocol):
    async def get_candles(symbol, timeframe, limit) -> list[OHLCV]
    async def get_news(symbol) -> list[NewsItem]
```

Protocol `DataSource` memungkinkan polimorfisme antara `LiveDataSource` dan `BacktestDataSource`.

### 7.6 LLM Client

**File:** `llm/client.py`

Wrapper robust untuk LiteLLM dengan fitur:

- **Role-based model routing** — model berbeda untuk reasoning vs sentiment
- **JSON extraction** — 3 fallback strategy:
  1. Cari JSON di dalam code blocks `` ```json ``` ``
  2. Parse JSON objects paling dalam dari teks (`_find_json_objects`)
  3. Repair JSON terpotong (`_close_truncated`)
- **Stripping** — hapus `<think>` / `<thinking>` tags (untuk reasoning models)
- **Retry** — 3 percobaan dengan exponential backoff (2s, 4s)
- **Structured output** — gunakan dataclass sebagai schema → LLM diminta return JSON sesuai schema
- **Timeout** — 60 detik per request

### 7.7 API Layer — FastAPI, Telegram, Kill Switch

#### `api/main.py`

FastAPI app dengan lifespan manajemen (create tables → cleanup).

**Authentication:** HTTP Bearer token, divalidasi terhadap `API_SECRET_KEY`.

**Endpoints:** Lihat [Bagian 8 — API Endpoints](#8-api-endpoints).

#### `api/telegram.py`

Notifikasi Telegram via bot, mencakup:

| Fungsi | Trigger | Konten |
|---|---|---|
| `notify_restart()` | Startup agent (cooldown 5 menit) | Waktu, symbol, mode |
| `notify_trade_opened()` | Trade berhasil dieksekusi | Direction, entry, SL, TP, R:R, size, notional |
| `notify_trade_closed()` | Posisi tertutup | Exit price, PnL (USDT & %) |
| `notify_decision()` | Setiap keputusan non-HOLD | Action, confidence, risk status, reasoning |
| `notify_halt()` | Circuit-breaker aktif | Alasan halt |
| `notify_error()` | Error eksekusi | Context & error message |
| `notify_backtest_complete()` | Backtest selesai | Return, win rate, max drawdown |

### 7.8 Store — Redis & PostgreSQL

#### `store/redis_client.py`

- Singleton `aioredis.Redis` client dengan `decode_responses=True`
- Fungsi: `get_redis()`, `close_redis()`

**Key convention:**

| Key | Tipe | TTL | Deskripsi |
|---|---|---|---|
| `ohlcv:{symbol}:{timeframe}` | List | — | Rolling window OHLCV (max 500) |
| `position:{symbol}` | String | — | JSON posisi terbuka |
| `agent:kill_switch` | String | — | Ada = halted |
| `agent:macro_flag` | String | — | `NORMAL` / `HIGH_RISK` |
| `news:seen:{id}` | String | 86400s | Deduplikasi berita |
| `news:queue:{symbol}` | List | — | News item terbaru |
| `telegram:last_restart` | String | 300s | Cooldown notifikasi restart |

#### `store/postgres.py`

- asyncpg connection pool singleton
- Fungsi: `get_pool()`, `close_pool()`, `create_tables()`

**Tables:**

1. **`ohlcv`** — Historical OHLCV data (digunakan backtesting)
   - UNIQUE on `(symbol, timeframe, open_time)` — upsert safe

2. **`trades`** — Trade log (setiap posisi terbuka & tertutup)
   - Kolom: symbol, direction, entry_price, exit_price, stop_loss, take_profit, position_size, pnl_usdt, pnl_pct, entry_time, exit_time, exit_reason, signal_confidence, risk_reason, run_mode

3. **`agent_decisions`** — Setiap keputusan agent per siklus
   - Kolom: symbol, timestamp, ta_bias, sentiment_score, trade_action, signal_confidence, risk_decision, risk_reason, run_mode

4. **`backtest_results`** — Hasil backtest
   - equity_curve (JSONB), trade_log (JSONB), total_return_pct, win_rate, max_drawdown_pct, sharpe_ratio, total_fees_usdt, total_trades

### 7.9 Monitoring — Prometheus Metrics

**File:** `monitoring/metrics.py`

| Metric | Tipe | Label | Deskripsi |
|---|---|---|---|
| `agent_signals_total` | Counter | `action` (LONG/SHORT/HOLD) | Total sinyal trade |
| `agent_risk_rejections_total` | Counter | `reason` | Total penolakan risk gate |
| `agent_daily_pnl_usdt` | Gauge | — | PnL harian |
| `agent_equity_usdt` | Gauge | — | Total equity akun |
| `agent_open_position` | Gauge | — | 1 jika ada posisi terbuka |
| `agent_graph_latency_seconds` | Histogram | — | Latensi eksekusi graph (buckets: 0.5, 1, 2, 5, 10, 30) |

Endpoint `/metrics` via ASGI mount menggunakan `make_asgi_app()`.

### 7.10 Backtesting Engine

**Package:** `backtest/`

#### `backtest/runner.py`

Backtest replay historis melalui LangGraph yang **sama persis** dengan live:

1. `BacktestDataSource.load(timeframe)` — load candle dari PostgreSQL
2. Iterasi setiap candle:
   - Cek apakah posisi terbuka terkena SL/TP
   - Hitung equity & equity curve
   - Buat `AgentState` dengan candle yang terlihat hingga titik ini
   - Jalankan `graph.ainvoke(state)` — dapatkan keputusan
   - Jika trade disetujui & tidak ada posisi terbuka → buka posisi (kurangi fee)
3. Simpan hasil ke `backtest_results`

**Constraints:**
- Fee rate: 0.1% per transaksi (entry + exit = 0.2% round-trip)
- Initial equity: $1000
- Tidak ada news feed saat backtest (sentiment = neutral)

#### `backtest/results.py`

Kalkulasi performa:
- **Total return** — `(final_equity - initial) / initial`
- **Win rate** — persentase trade dengan PnL positif
- **Max drawdown** — peak-to-trough terbesar dari equity curve
- **Sharpe ratio** — annualized (sqrt(252)), berdasarkan return per candle
- **Total fees** — akumulasi biaya

#### `backtest/data_collector.py`

CLI untuk menarik data historis dari exchange:

```bash
python -m backtest.data_collector \
    --symbol BTCUSDT \
    --timeframe 1h \
    --start 2024-01-01 \
    --end 2024-12-31
```

Data disimpan ke tabel `ohlcv` di PostgreSQL.

#### `backtest/source.py`

`BacktestDataSource` — implementasi `DataSource` protocol untuk backtest:
- `load(timeframe, warmup=210)` — load warmup + live candle dari PostgreSQL
- `advance()` — maju satu candle, return `OHLCV | None`
- `has_next()` — cek apakah masih ada candle
- `get_candles()` — return N candle terakhir dari posisi cursor (sama seperti LiveDataSource)

---

## 8. API Endpoints

### Public Endpoints

| Method | Path | Auth | Deskripsi |
|---|---|---|---|
| `GET` | `/health` | Tidak | Health check |

### Protected Endpoints (Bearer Token)

| Method | Path | Auth | Deskripsi |
|---|---|---|---|
| `POST` | `/agent/halt` | Ya | Set kill switch → hentikan semua trading |
| `POST` | `/agent/resume` | Ya | Hapus kill switch → lanjutkan trading |
| `GET` | `/agent/status` | Ya | Status agent (halted/running, symbol, open position) |
| `POST` | `/agent/macro-flag` | Ya | Set macro flag (`NORMAL` / `HIGH_RISK`) |
| `POST` | `/backtest/run` | Ya | Jalankan backtest (async, return `run_id`) |
| `GET` | `/backtest/results` | Ya | List 20 backtest terakhir |
| `GET` | `/backtest/{run_id}` | Ya | Detail hasil backtest |
| `GET` | `/metrics` | Tidak | Prometheus metrics (via ASGI mount) |

### Contoh Penggunaan

```bash
# Kill switch
curl -X POST http://localhost:8000/agent/halt \
  -H "Authorization: Bearer dev_secret"

# Set macro flag
curl -X POST http://localhost:8000/agent/macro-flag \
  -H "Authorization: Bearer dev_secret" \
  -H "Content-Type: application/json" \
  -d '{"flag": "HIGH_RISK"}'

# Jalankan backtest
curl -X POST http://localhost:8000/backtest/run \
  -H "Authorization: Bearer dev_secret" \
  -H "Content-Type: application/json" \
  -d '{"symbol": "BTCUSDT", "start": "2024-01-01", "end": "2024-12-31", "timeframe": "1h"}'
```

---

## 9. Testing

### Menjalankan Tests

```bash
# Semua test
pytest

# Test spesifik package
pytest engines/ risk/ --asyncio-mode=auto

# Dengan coverage
pytest --cov=. --cov-report=term-missing

# Verbose
pytest -v
```

### Test Coverage

| File | Fixtures | Apa yang di-test |
|---|---|---|
| `tests/agents/test_graph.py` | `_state()` | Graph run-to-completion, mock LLM |
| `tests/api/test_endpoints.py` | `client()` | Health, auth, halt, macro-flag |
| `tests/backtest/test_runner.py` | — | BacktestDataSource iterations |
| `tests/engines/test_ta_engine.py` | `_candles()` | Bullish/bearish signals, min candle, R:R |
| `tests/engines/test_sentiment_engine.py` | `_news()` | Empty news, HIGH_RISK override, weighted avg |
| `tests/risk/test_risk_gate.py` | `_account()`, `_signal()` | All validation paths (approve, reject, halt) |

**Mocking strategy:**
- LLM calls (`engines.sentiment_engine.complete`, `agents.nodes.complete`) → `AsyncMock`
- Database pool (`get_pool`) → `AsyncMock`
- Redis (`get_redis`) → `AsyncMock`

---

## 10. Deployment

### Docker Compose (Production)

```bash
# Deploy dengan konfigurasi production
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d

# Siapkan .env.prod dengan kunci live
```

### Service Architecture

```
┌─────────────┐     ┌──────────────┐     ┌────────────────┐
│   Agent      │────▶│   Redis      │     │   Binance       │
│  (FastAPI)   │◀────│  (State)     │     │  WebSocket API  │
└──────┬──────┘     └──────────────┘     └────────────────┘
       │                                         ▲
       ▼                                         │
┌─────────────┐     ┌──────────────┐     ┌───────┴────────┐
│  PostgreSQL  │     │  Prometheus  │     │   ccxt.pro      │
│  (Trades)    │     │  (Metrics)   │     │  (Exchange)     │
└─────────────┘     └──────┬───────┘     └────────────────┘
                           │
                    ┌──────▼───────┐
                    │   Grafana    │
                    │ (Dashboard)  │
                    └──────────────┘
```

### Production Checklist

- [ ] Ganti `API_SECRET_KEY` dengan nilai kuat
- [ ] Set `EXCHANGE_TESTNET=false` dan gunakan API key live
- [ ] Gunakan `.env.prod` terpisah (tidak di-commit)
- [ ] Konfigurasi **volume persistence** untuk Redis & PostgreSQL
- [ ] Set alert Prometheus untuk drawdown > 3%
- [ ] Pastikan Grafana dashboard monitoring aktif
- [ ] Test kill switch sebelum live trading
- [ ] Monitor selama 72 jam pertama terus-menerus

---

## 11. Development Guide

### Menambahkan Engine Baru

1. Buat file di `engines/`
2. Definisikan output dataclass di `engines/types.py`
3. Tambahkan field baru di `AgentState` di `agents/state.py`
4. Buat node baru di `agents/nodes.py`
5. Tambahkan edge di `agents/graph.py`
6. Update prompt `reasoning_node` untuk menyertakan sinyal baru

### Aturan Keamanan

1. **LLM never touches executor** — semua sinyal lewat `risk_gate.py`
2. **Kill switch wajib** — build sebelum live trading
3. **Testnet dulu** — jangan pernah gunakan API key live saat development
4. **OCO orders** — pasang SL + TP segera setelah posisi terbuka
5. **20% balance reserve** — jangan trade > 80% balance (cadangan fee)
6. **Circuit breaker** — halt otomatis jika drawdown > 5% dalam sehari

### Troubleshooting

| Masalah | Kemungkinan Penyebab | Solusi |
|---|---|---|
| `fetch_account_state failed` | Exchange API key salah / testnet down | Verifikasi `.env`, cek koneksi exchange |
| `LLM ... failed after 3 attempts` | API key invalid / rate limit | Cek `LLM_API_KEY`, cek provider status |
| Redis connection error | Redis container tidak running | `docker compose up -d redis` |
| PostgreSQL connection error | Postgres container tidak running | `docker compose up -d postgres` |
| `Notional below min` pada backtest | Equity kecil + price tinggi | Backtest dengan equity lebih besar atau pair lebih murah |
| Tidak ada sinyal trade | Kurang dari 210 candle | Bootstrap ulang: `python main.py` |
| WebSocket disconnect | Network / Binance rate limit | Auto-reconnect built-in (5s delay) |

### Alur Development yang Direkomendasikan

```
Fase 0 → Fase 1 → Fase 2 → Fase 3 → Fase 4 → Fase 5
(Minggu 1) (Mgg 2) (Mgg 3) (Mgg 4) (Mgg 5) (Mgg 6)
```

Detail setiap fase ada di `BRIEF.md`.

---

> **Peringatan:** Sistem ini dirancang untuk akun mikro dengan manajemen risiko ketat. Trading cryptocurrency mengandung risiko tinggi. Selalu gunakan testnet untuk development dan mulai dengan modal yang Anda relakan untuk hilang ketika live trading.
