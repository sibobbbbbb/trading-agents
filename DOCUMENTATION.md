# Crypto Trading Agent — Dokumentasi Lengkap

> **Autonomous crypto trading agent** berbasis Python, menggunakan **LangGraph** sebagai orkestrator stateful dan **LiteLLM** sebagai lapisan reasoning/sentiment via multi-provider LLM (OpenRouter / NVIDIA NIM).
> Menargetkan **Binance USDⓈ-M Futures** dan dirancang untuk akun mikro dengan modal rendah.

---

## Daftar Isi

1. [Arsitektur Sistem](#1-arsitektur-sistem)
2. [Tech Stack](#2-tech-stack)
3. [Struktur Direktori](#3-struktur-direktori)
4. [Setup & Instalasi](#4-setup--instalasi)
5. [Konfigurasi](#5-konfigurasi)
6. [LangGraph Pipeline & Agent Loop](#6-langgraph-pipeline--agent-loop)
7. [Komponen Detail](#7-komponen-detail)
   - [7.1 Agents — State & Graph](#71-agents--state--graph)
   - [7.2 Engines — TA & Sentiment](#72-engines--ta--sentiment)
   - [7.3 Risk Gate](#73-risk-gate)
   - [7.4 Execution — Order Executor & SL/TP Manager](#74-execution--order-executor--sltp-manager)
   - [7.5 Ingestion — WebSocket, News Poller, Data Source](#75-ingestion--websocket-news-poller-data-source)
   - [7.6 LLM Client](#76-llm-client)
   - [7.7 API Layer — FastAPI, Telegram Notif, Telegram Bot, Kill Switch](#77-api-layer--fastapi-telegram-notif-telegram-bot-kill-switch)
   - [7.8 On-Demand Analysis (`/check`)](#78-on-demand-analysis-check)
   - [7.9 Store — Redis & PostgreSQL](#79-store--redis--postgresql)
   - [7.10 Monitoring — Prometheus Metrics](#710-monitoring--prometheus-metrics)
   - [7.11 Backtesting Engine](#711-backtesting-engine)
8. [Operational Scripts](#8-operational-scripts)
9. [API Endpoints](#9-api-endpoints)
10. [Testing](#10-testing)
11. [Deployment](#11-deployment)
12. [Development Guide](#12-development-guide)

---

## 1. Arsitektur Sistem

Sistem berjalan sebagai **stateful graph 5 lapisan** (decision engine) yang di-orkestrasi oleh sebuah **agent loop** terpisah. Eksekusi order terjadi **di luar graph** untuk menjaga pemisahan tegas antara *keputusan* dan *aksi*.

```
 ═══════════════════ INSIDE LANGGRAPH (agents/graph.py) ═══════════════════

                      ┌───────────────────┐
                      │      START        │
                      └────────┬──────────┘
                               │
                    ┌──────────┴──────────┐   (paralel)
                    │                     │
              ┌─────▼─────┐        ┌──────▼───────┐
              │  ta_node   │        │sentiment_node│
              │ (TA Engine)│        │(LLM scorer)  │
              └─────┬─────┘        └──────┬───────┘
                    │                     │
                    └──────────┬──────────┘
                               │
                      ┌────────▼─────────┐
                      │  reasoning_node   │ ← LLM chain-of-thought (LiteLLM)
                      │  scoring -10..+10  │   + early-skip kalau chop
                      └────────┬─────────┘
                               │
                      ┌────────▼────────┐
                      │   risk_gate      │ ← NON-BYPASSABLE, deterministik
                      │  (conditional)   │
                      └────────┬────────┘
                               │
              ┌────────────────┼────────────────┐
              │ APPROVE        │ REJECT/HALT     │
              └───────┬────────┘                 │
                      │                          │
              ┌───────▼───────┐                 │
              │   log_node    │◄────────────────┘
              │  (Postgres)   │
              └───────┬───────┘
                      │
              ┌───────▼───────┐
              │  state_store  │  (no-op placeholder)
              └───────┬───────┘
                      │
                  ┌───▼───┐
                  │  END  │
                  └───────┘

 ═══════════════ OUTSIDE GRAPH (main.py — setelah graph.ainvoke) ═══════════════

   risk_decision == APPROVE
              │
              ▼
   ┌──────────────────────┐   ┌────────────────────────────┐
   │  execute_order()     │──▶│  attach_sl_tp()            │
   │  ccxt.pro market     │   │  • NATIVE Binance algo SL/TP │
   │  • leverage auto-fit │   │    (/fapi/v1/algoOrder)     │
   │  • size cap          │   │  • SOFTWARE stop backup     │
   │  • stale-price guard │   └────────────────────────────┘
   └──────────────────────┘

 ═══════════════ BACKGROUND TASKS (asyncio.gather — 5 paralel) ═══════════════

  run_ws_client     poll_news     run_agent_loop    monitor_position    run_bot
  (candle stream)   (RSS feed)    (tiap 300s)       (tiap 20s, SL/TP)   (Telegram cmd)
```

**Prinsip desain inti:** LLM (sentiment + reasoning) **tidak pernah memiliki akses langsung ke order executor**. Semua sinyal melewati `risk_gate.py` deterministik yang hanya bisa menyetujui trade yang memenuhi aturan keras (hard-coded constants, bukan dari LLM). Eksekusi order terjadi di `main.py` **setelah** graph selesai, bukan di dalam graph node.

---

## 2. Tech Stack

| Lapisan | Teknologi | Versi |
|---|---|---|
| **Orkestrasi** | LangGraph | 0.2.28+ |
| **Reasoning/Sentiment LLM** | LiteLLM (multi-provider: OpenRouter / NVIDIA NIM) | 1.45.0 |
| **Model default** | DeepSeek v4 (`deepseek-v4-pro` reasoning, `deepseek-v4-flash` sentiment) | — |
| **Analisis Teknikal** | pandas-ta + custom S/R detector | 0.4.71b0 |
| **Data Pasar** | Binance WebSocket via ccxt.pro | 4.3.89 |
| **Eksekusi Exchange** | ccxt.pro + signed REST manual (endpoint Algo) | 4.3.89 |
| **Berita & Sentimen** | RSS (CoinDesk, CoinTelegraph, Decrypt) → LLM scorer | — |
| **State / Cache** | Redis (asyncio) | 5.0.8 |
| **Trade Log** | PostgreSQL (asyncpg) | 0.29.0 |
| **API Layer** | FastAPI + uvicorn | 0.115.0 |
| **Bot kontrol** | Telegram long-polling (`getUpdates`) | — |
| **Metrik** | Prometheus + Grafana | — |
| **Runtime** | Python 3.12 + asyncio | — |
| **Container** | Docker Compose | — |

> **Catatan model:** `CLAUDE.md` menyebut `claude-sonnet-4` sebagai backbone (intent desain awal). Implementasi saat ini **provider-agnostic** via LiteLLM dan default-nya DeepSeek v4 di OpenRouter — bisa diganti lewat env (lihat [Konfigurasi](#5-konfigurasi)).

## 3. Struktur Direktori

```
crypto-agents/
│
├── agents/                  # LangGraph graph definitions & nodes
│   ├── graph.py             # StateGraph builder, conditional routing
│   ├── nodes.py             # Node functions (ta, sentiment, reasoning, risk, log, state_store)
│   └── state.py             # Dataclasses: AgentState, TradeSignal, RiskDecision, AccountState
│
├── api/                     # FastAPI app, notifikasi & bot kontrol
│   ├── main.py              # FastAPI app, kill switch, macro-flag, backtest endpoints
│   ├── telegram.py          # Notifikasi Telegram OUTBOUND (trade open/close, error, halt, decision)
│   └── telegram_bot.py      # Bot kontrol INBOUND: long-poll /commands (/status /positions /check /halt /resume /close)
│
├── backtest/                # Backtesting engine
│   ├── data_collector.py    # CLI menarik OHLCV + funding history dari exchange
│   ├── friction.py          # slippage/funding/profit-factor/expectancy/alpha (pure)
│   ├── sentiment_cache.py   # cache skor sentiment (reproducible backtest)
│   ├── walkforward.py       # walk-forward OOS folds + regime tagging (T2)
│   ├── results.py           # Kalkulasi performa (return, drawdown, Sharpe)
│   ├── runner.py            # Backtest runner: replay historis melalui graph
│   └── source.py            # BacktestDataSource (mimik LiveDataSource)
│
├── engines/                 # Mesin analisis
│   ├── ta_engine.py         # Technical analysis: EMA/RSI/MACD/ADX/ATR + ADX-gated vote + S/R
│   ├── sentiment_engine.py  # LLM-based news scoring (conviction-weighted)
│   ├── on_demand.py         # Analisa on-demand TERISOLASI untuk /check (TA + sentiment)
│   └── types.py             # TASignal, SentimentSignal, Bias enum
│
├── execution/               # Eksekusi order & manajemen posisi
│   ├── order_executor.py    # Market order via ccxt.pro, leverage auto-fit, size cap, kill switch
│   ├── sl_tp_manager.py     # Native algo SL/TP + software-stop backup, position monitor
│   ├── paper_broker.py      # Virtual broker untuk RUN_MODE=paper (T3)
│   └── orderbook.py         # Depth guard + funding-net PnL (pure, T5)
│
├── ingestion/               # Data ingestion
│   ├── bootstrap.py         # Pre-load + stale-refetch historical OHLCV ke Redis
│   ├── live_source.py       # LiveDataSource (baca candle/news dari Redis)
│   ├── news_poller.py       # RSS feed poller (CoinDesk, CoinTelegraph, Decrypt)
│   ├── types.py             # OHLCV, NewsItem dataclass, DataSource protocol
│   └── ws_client.py         # Binance WebSocket streaming (1m, 1h)
│
├── llm/                     # LLM client
│   └── client.py            # LiteLLM wrapper: provider routing, JSON extraction, retry
│
├── monitoring/              # Prometheus metrics
│   └── metrics.py           # Counter, Gauge, Histogram
│
├── risk/                    # Risk gate (NON-BYPASSABLE)
│   └── risk_gate.py         # Validasi: R:R, drawdown, notional, loss-sizing, auto-leverage
│
├── scripts/                 # Operational scripts (dijalankan manual via docker exec)
│   ├── check_positions.py   # Cek balance + posisi + SL/TP + open orders
│   ├── protect_position.py  # Tulis record posisi ke Redis (aktifkan software stop manual)
│   └── close_positions.py   # Market-close semua posisi + hapus record Redis
│
├── store/                   # State & persistence
│   ├── postgres.py          # asyncpg pool, schema (ohlcv, trades, agent_decisions, decision_audit, backtest_results, funding_history, sentiment_cache)
│   └── redis_client.py      # Redis asyncio client singleton
│
├── tests/                   # Unit tests (pytest + pytest-asyncio)
│   ├── conftest.py          # Helper: make_candles()
│   ├── agents/test_graph.py
│   ├── api/test_endpoints.py
│   ├── backtest/test_runner.py
│   ├── engines/test_ta_engine.py, test_sentiment_engine.py
│   └── risk/test_risk_gate.py
│
├── docs/                    # Dokumentasi perencanaan (superpowers plans/specs)
├── config.py                # Pydantic BaseSettings (.env)
├── main.py                  # Entry point: asyncio.gather 5 service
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
- Akun Binance Futures Testnet (untuk development) — **API key TANPA izin Withdraw**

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
# Edit .env: isi API key Binance Testnet, LLM API key, Telegram (opsional), dll.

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

# Lihat log live-agent (agent loop)
docker compose logs -f live-agent

# Service yang berjalan:
# - agent        (FastAPI)     → http://localhost:8000
# - live-agent   (main.py loop) — hanya di dev (docker-compose.override.yml)
# - redis        (Redis)       → localhost:6379
# - postgres     (PostgreSQL)  → localhost:5432
# - prometheus   (Metrics)     → http://localhost:9090
# - grafana      (Dashboard)   → http://localhost:3000
```

> **Dual-service architecture** (`docker-compose.override.yml`): Di development ada 2 service agent:
> - `agent` — FastAPI server (API endpoints, webhooks, metrics)
> - `live-agent` — `python main.py` (agent loop, WebSocket, polling, Telegram bot)
>
> Pemisahan ini menjaga API tetap responsif saat agent sibuk memproses data.

## 5. Konfigurasi

Semua konfigurasi via file `.env` (atau environment variables), divalidasi oleh `config.py` menggunakan Pydantic `BaseSettings` (`extra="ignore"`).

### Variabel Environment

| Variabel | Wajib | Default | Deskripsi |
|---|---|---|---|
| `EXCHANGE` | Tidak | `binance` | Exchange ID (ccxt format) |
| `EXCHANGE_TESTNET` | Tidak | `true` | Gunakan sandbox/testnet |
| `EXCHANGE_API_KEY` | Ya | — | API key exchange (**TANPA Withdraw**) |
| `EXCHANGE_API_SECRET` | Ya | — | API secret exchange |
| `TRADING_SYMBOL` | Tidak | `BTCUSDT` | Pair yang di-trade (deployment live memakai `HYPEUSDT`) |
| `LLM_PROVIDER` | Tidak | `openrouter` | `openrouter` \| `nvidia` |
| `LLM_API_KEY` | Ya* | — | API key OpenRouter (*wajib jika provider=openrouter) |
| `REASONING_LLM_MODEL` | Tidak | `openrouter/deepseek/deepseek-v4-pro` | Model reasoning (OpenRouter) |
| `SENTIMENT_LLM_MODEL` | Tidak | `openrouter/deepseek/deepseek-v4-flash` | Model sentiment (OpenRouter) |
| `NVIDIA_API_KEY` | Ya* | — | API key NVIDIA NIM (*wajib jika provider=nvidia) |
| `NVIDIA_BASE_URL` | Tidak | `https://integrate.api.nvidia.com/v1` | Endpoint NVIDIA NIM |
| `NVIDIA_REASONING_MODEL` | Tidak | `deepseek-ai/deepseek-v4-pro` | Model reasoning (NVIDIA) |
| `NVIDIA_SENTIMENT_MODEL` | Tidak | `deepseek-ai/deepseek-v4-pro` | Model sentiment (NVIDIA) |
| `MIN_SIGNAL_CONFIDENCE` | Tidak | `0.60` | Threshold confidence minimum (di bawah ini → HOLD) |
| `REDIS_URL` | Tidak | `redis://localhost:6379` | Redis connection (Docker: `redis://redis:6379`) |
| `DATABASE_URL` | Tidak | `postgresql://trader:trader@localhost:5432/trading` | PostgreSQL connection |
| `TELEGRAM_BOT_TOKEN` | Tidak | — | Bot token Telegram (notif + bot kontrol) |
| `TELEGRAM_CHAT_ID` | Tidak | — | Chat ID terotorisasi (satu-satunya yg boleh kirim command) |
| `API_SECRET_KEY` | Tidak | `dev_secret` | Bearer token untuk API auth |
| `API_PORT` | Tidak | `8000` | Port FastAPI |
| `NEWS_POLL_INTERVAL_SECONDS` | Tidak | `300` | Interval polling berita (detik) |
| `FUTURES_LEVERAGE` | Tidak | `3` | Leverage diminta (di-auto-fit oleh risk gate/executor) |
| `FUTURES_MARGIN_MODE` | Tidak | `isolated` | `isolated` \| `cross` |
| `HYPERLIQUID_ENABLED` | Tidak | `true` | Tarik funding/OI HYPE dari DEX HyperLiquid (advisory) |
| `FRED_API_KEY` | Tidak | — | Key gratis FRED untuk macro regime (kosong → `NEUTRAL`, tanpa HTTP) |
| `FRED_REFRESH_SECONDS` | Tidak | `21600` | TTL cache macro regime (FRED harian; default 6 jam) |
| `VOL_TARGET_ANNUAL` | Tidak | `0.80` | Referensi vol-targeting (annualised) untuk fraction sizing advisory |

> **Konteks eksternal (advisory) bersifat opsional** — semua degrade aman ke default kalau API/HTTP gagal, dan **tidak pernah** memblok order. HyperLiquid & vol/VaR aktif tanpa konfigurasi; FRED butuh `FRED_API_KEY` (gratis).

### Model Routing (`llm/client.py`)

LLM client mendukung **provider switch + role-based routing** (`_resolve`):

- `LLM_PROVIDER=openrouter` → pakai `REASONING_LLM_MODEL` / `SENTIMENT_LLM_MODEL` dengan `LLM_API_KEY`.
- `LLM_PROVIDER=nvidia` → pakai `NVIDIA_*_MODEL` via OpenAI-compatible SDK (`api_base=NVIDIA_BASE_URL`), `num_retries=0` (cegah retry bertumpuk dengan retry loop kita), dan `extra_body.chat_template_kwargs.thinking=False` (matikan extended-thinking DeepSeek agar output JSON bersih).
- `role="reasoning"` → model reasoning; `role="sentiment"` → model sentiment.
- Argumen `model=` / `api_key=` pada `complete()` bisa override semuanya (dipakai test).

Ini memungkinkan model berbeda untuk sentiment vs reasoning dan ganti provider tanpa ubah kode.

---

## 6. LangGraph Pipeline & Agent Loop

### Graph Definition (`agents/graph.py`)

Graf didefinisikan sebagai `StateGraph(AgentState)`:

| Node | Fungsi | Input | Output |
|---|---|---|---|
| `ta_node` | Hitung sinyal teknikal | `candles_1h` | `ta_signal` |
| `sentiment_node` | Hitung sinyal sentimen | `news`, `macro_flag` | `sentiment_signal`, `macro_flag` |
| `reasoning_node` | Gabungkan sinyal + LLM reasoning | `ta_signal`, `sentiment_signal`, `account`, `funding_rate`, `open_interest` | `trade_signal` |
| `risk_gate_node` | Validasi risiko | `trade_signal`, `account` | `risk_decision` |
| `log_node` | Log ke PostgreSQL | Semua state | — |
| `state_store_node` | Placeholder (no-op) | Semua state | — |

Edge: `START → {ta, sentiment}` (paralel) `→ reasoning → risk_gate → log → state_store → END`.

### Routing Logic

```python
def _route_risk(state: AgentState) -> str:
    if state.risk_decision and state.risk_decision.status == RiskDecisionStatus.APPROVE:
        return "executor"
    return "log"
```

> **Catatan:** Conditional edge memetakan **`"executor"` dan `"log"` sama-sama ke `log_node`** (`{"executor": "log", "log": "log"}`). Eksekusi order sebenarnya terjadi di `main.py` setelah `graph.ainvoke()` selesai, **bukan** di dalam graph. Desain ini memisahkan tanggung jawab: graph = decision engine, main loop = execution.

### Agent Loop (`main.py` → `run_agent_loop`)

Loop berjalan setiap `TICK_INTERVAL = 300` detik (5 menit; candle 1h tidak berubah signifikan per-menit). `await asyncio.sleep(300)` berada **di awal** loop — jadi setelah sebuah posisi ditutup, analisa berikutnya menunggu tick 5-menit berikutnya (bukan event-driven).

Per siklus:

1. Ambil candle 1h dari `LiveDataSource` (Redis). **Skip senyap** jika `< 210` candle.
2. **Skip + warning** jika candle 1h terakhir basi (`open_time > 3 jam` lalu) — feed WS mungkin putus; mencegah TA menganalisa harga lama.
3. Drain semua news dari `asyncio.Queue`.
4. Ambil `macro_flag` dari Redis (`agent:macro_flag`, default `NORMAL`).
5. Fetch account state via `fetch_account_state()` — **skip + warning** jika gagal.
6. Cek posisi terbuka via Redis (`position:{symbol}`) → set `account.open_positions = 1`.
7. Fetch `funding_rate` + `open_interest` via `fetch_market_context()` (gagal → 0.0), hitung `oi_change_pct` vs `market:prev_oi`.
8. **Konteks eksternal advisory (FinceptTerminal-inspired)** — semua degrade-safe, **tidak pernah** memblok order, hanya menyuap reasoning + metrics:
   - **HyperLiquid** (`fetch_hyperliquid_context`) — funding & open interest HYPE di DEX HyperLiquid; `hl_funding_spread = HL − Binance funding` (skew positioning antar-venue).
   - **FRED macro** (`_get_macro_regime`, cache Redis `market:macro_regime` TTL `FRED_REFRESH_SECONDS`) — `RISK_ON`/`RISK_OFF`/`NEUTRAL` dari arah Fed Funds (DFF). Tanpa `FRED_API_KEY` → `NEUTRAL` tanpa HTTP.
   - **Volatilitas** (`risk/volatility.py`) — `realized_vol` (annualised) + `var_95` (parametric VaR 1h) dari closes 1h. Set Gauge `agent_hl_funding_spread`, `agent_hl_open_interest`, `agent_realized_vol_annual`, `agent_var_95`.
9. Bangun `AgentState` (termasuk field advisory di atas), jalankan `graph.ainvoke(state)` (latency diukur Prometheus).
10. Parse hasil (handle dict vs dataclass LangGraph 0.2.x), log `cycle: action=… confidence=… risk=… | ta_bias=… sentiment=…`.
11. Kirim `notify_decision()` jika ada trade_signal + risk_decision (HOLD+non-APPROVE → silent).
12. **APPROVE:** `execute_order()` → jika fill berhasil `attach_sl_tp()` → `notify_trade_opened()`.
13. **HALT:** `notify_halt()`. **REJECT:** increment `risk_rejections_total`.
14. Update `equity_usdt` Gauge.

### Concurrency Model

`main()` menjalankan **5 service** konkuren via `asyncio.gather`:

```python
await asyncio.gather(
    run_ws_client(...),      # WebSocket streaming candle (1m, 1h)
    poll_news(...),          # RSS polling tiap NEWS_POLL_INTERVAL_SECONDS
    run_agent_loop(...),     # Loop utama (tiap 300 detik)
    monitor_position(...),   # Poll posisi tiap 20 detik (software SL/TP + close detection)
    run_bot(),               # Telegram command bot (long-poll getUpdates)
)
```

Sebelum loop dimulai, `main()` menjalankan `create_tables()`, `bootstrap_ohlcv(symbol, ["1h","1m"], limit=250)`, lalu `notify_restart()`. `news_queue` menjembatani `poll_news → run_agent_loop`; candle & posisi dijembatani via Redis.

---

## 7. Komponen Detail

### 7.1 Agents — State & Graph

#### `agents/state.py`

```python
@dataclass
class TradeSignal:
    action: str  # "LONG" | "SHORT" | "HOLD"
    entry: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0
    reasoning: str = ""

class RiskDecisionStatus:           # APPROVE / REJECT / HALT
    ...

@dataclass
class RiskDecision:
    status: str
    reason: str
    position_size: float = 0.0
    leverage: int = 1               # leverage auto-safe dari risk gate
    # classmethods: approve(position_size, leverage), reject(reason), halt(reason)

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
    candles_1m / candles_1h: list[OHLCV]
    news: list[NewsItem]
    ta_signal / sentiment_signal / trade_signal / risk_decision / account: ... | None
    macro_flag: str = "NORMAL"      # "NORMAL" | "HIGH_RISK"
    funding_rate: float = 0.0       # funding rate perp, 0.0001 = 0.01%/interval
    open_interest: float = 0.0      # open interest saat ini
    oi_change_pct: float = 0.0      # % perubahan OI vs siklus sebelumnya
    run_mode: str = "live"          # "live" | "backtest"
```

#### `agents/nodes.py`

**`ta_node`** — `compute_ta_signal(candles_1h)` jika tersedia ≥ 210 candle.

**`sentiment_node`** — `compute_sentiment_signal(news, macro_flag)`, lalu `update_macro_flag()`.

**`reasoning_node`** — node paling kompleks:
1. TA/sentiment signal tidak ada → `HOLD` ("insufficient data").
2. **Early-skip LLM** (hemat biaya): jika `ta_signal.bias == NEUTRAL` **dan** `abs(sentiment) < 0.4` → langsung `HOLD` (confidence 0.20) **tanpa memanggil LLM** (pasar sideways tidak actionable).
3. Hitung konteks: trend (SMA5 vs SMA20), 24h range, `pct_from_sma20`, ATR-sized order levels (RR 2.1) untuk LONG & SHORT.
4. Susun prompt **scoring framework −10..+10**: empat komponen — **A) Trend** (EMA200/EMA9-21/ADX), **B) Momentum** (MACD_hist + RSI, exhaustion handling), **C) Sentiment** (`round(sentiment*2)`), **D) Positioning** (OI + funding). NET ≥ +4 → LONG, ≤ −4 → SHORT, selain itu HOLD. Ada **risk overrides** (HIGH_RISK butuh NET≥+5 untuk LONG; Daily PnL ≤ −3% butuh |NET|≥6).
5. Panggil LLM via `complete(..., role="reasoning")` dengan response dataclass.
6. Jika `confidence < MIN_SIGNAL_CONFIDENCE` → override ke `HOLD`. LLM error → fallback `HOLD`.

**`risk_gate_node`** — delegasi ke `risk_gate.validate()`.

**`log_node`** — insert ke tabel `agent_decisions`.

### 7.2 Engines — TA & Sentiment

#### `engines/ta_engine.py` (`compute_ta_signal`)

Butuh ≥ 210 candle (untuk EMA-200). Indikator via `pandas-ta`:

- **EMA(9/21/200)**, **RSI(14)**, **ATR(14)**, **MACD(12,26,9)**, **ADX(14)**, **volume SMA(20)** → `volume_ratio`.
- Pemilihan kolom robust terhadap suffix versi pandas-ta (`_pick` cari substring) + guard NaN (`_last`).
- **Support/Resistance**: rolling window 20, support/resistance terdekat di bawah/atas harga (trailing, tanpa lookahead).

**Logika bias (directional vote + ADX gate):**
- Vote dari 4 kondisi: `price > EMA200`, `EMA9 > EMA21`, `MACD_hist > 0`, `RSI ≥ 50`.
- `trending = ADX ≥ 20` (di bawah = chop).
- `bull ≥ 3 & trending` → **BULLISH**; `bear ≥ 3 & trending` → **BEARISH**; selain itu **NEUTRAL**.
- RSI ekstrem **sengaja tidak** jadi veto — exhaustion ditangani layer reasoning.

**Level order (ATR-sized, RR ~2.1):** `risk = max(ATR*1.5, price*0.005)`. BEARISH → SL di atas, TP di bawah; BULLISH/NEUTRAL → long-oriented default.

`TASignal` membawa: bias, entry/SL/TP, support/resistance, ema9/21/200, rsi, macd/macd_signal/macd_hist, atr, adx, volume_ratio.

#### `engines/sentiment_engine.py` (`compute_sentiment_signal`)

Skor berita per item via LLM (`role="sentiment"`), dikalibrasi khusus **HYPE / Hyperliquid** (high-beta, ikut macro BTC/ETH):

- Tiap item → `{score: -1..1, relevance: 0..1}`. Maks `MAX_NEWS_ITEMS = 20`.
- Buang item dengan `relevance < MIN_RELEVANCE (0.3)`.
- **Conviction weight** = `relevance * (0.5 + abs(score))` → satu headline tajam tidak dirata-rata habis oleh banyak yang lukewarm.
- Agregasi: `0.7 * weighted_avg + 0.3 * strongest_catalyst`, di-clamp ke [−1, 1].
- `SentimentSignal` hanya menyimpan `score` + `item_count`.

**Macro flag (`update_macro_flag`):**
- `score < -0.85` → `HIGH_RISK` (hanya read bearish ekstrem yang flip).
- `score > -0.3` → `NORMAL`. Di antaranya → pertahankan flag saat ini.

### 7.3 Risk Gate

**File:** `risk/risk_gate.py` — **NON-BYPASSABLE**, deterministik. Konstanta **config-driven** (via `RiskProfile` di `config.py`), **bukan dari LLM**: `validate()` membaca profil yang di-pass atau `settings.active_risk_profile` (tidak pernah nilai turunan LLM).

#### Risk Profiles (config-driven)

Profil dipilih lewat env `RISK_PROFILE` (default `validation`) dan **di-log saat startup**. Didefinisikan di `config.py` (`RISK_PROFILES`):

| Parameter | `validation` (default) | `aggressive` | Deskripsi |
|---|---|---|---|
| `max_loss_per_trade` | `0.01` (1%) | `0.10` (10%) | Maks rugi per trade dari equity (sizing berbasis loss) |
| `max_daily_drawdown` | `0.05` (5%) | `0.20` (20%) | Circuit-breaker harian → HALT |
| `max_leverage` | `3` | `10` | Plafon leverage |
| `min_risk_reward` | `2.0` | `2.0` | TP harus ≥ 2× jarak SL |
| `min_notional_buffer` | `1.05` | `1.05` | Order harus ≥ 5% di atas minimum exchange |
| `max_open_positions` | `1` | `1` | Satu posisi terbuka maksimal |
| `liq_buffer` | `2.0` | `2.0` | Likuidasi minimal 2× jarak SL dari entry |
| `max_consecutive_losses` | `4` | `4` | Breaker beruntun-rugi → HALT sampai `/resume` |

> **`validation` adalah default selama edge belum terbukti** — tujuannya bertahan cukup lama untuk mengumpulkan sampel yang berarti, bukan memaksimalkan ukuran per-trade. `aggressive` (nilai lama 10%/3x→10x) harus dipilih eksplisit (`RISK_PROFILE=aggressive`).

#### Consecutive-loss circuit breaker

- `agent:loss_streak` (Redis) di-`incr` tiap trade rugi, di-`delete` tiap trade menang (di `on_position_close`, `main.py`).
- Saat streak `>= max_consecutive_losses`, `on_position_close` menyetel `agent:kill_switch` dan kirim notifikasi Telegram (auto-HALT). `validate()` juga me-`HALT` jika `account.consecutive_losses >= max_consecutive_losses`.
- `/resume` (API & Telegram) menghapus **`agent:kill_switch` dan `agent:loss_streak`** → reset breaker.

#### Alur Validasi (`validate`)

1. **HOLD** → reject.
2. **Daily drawdown** → HALT jika `daily_pnl_pct ≤ -max_daily_drawdown`.
3. **Loss streak** → HALT jika `consecutive_losses ≥ max_consecutive_losses`.
4. **Max open positions** → reject jika sudah ada posisi.
5. **Stop loss defined** → reject jika SL = 0; **entry > 0**; **stop_distance ≠ 0**.
6. **Risk:Reward** → reject jika `reward/stop_distance < min_risk_reward`.
7. **Loss-oriented sizing**: `max_loss_usd = equity * max_loss_per_trade`; `position_size = max_loss_usd / stop_distance`; `notional = position_size * entry`.
8. **Auto-safe leverage**: `safe_leverage = 1 / (liq_buffer * stop_pct)`; `leverage = max(1, int(min(safe_leverage, max_leverage)))`; `margin = notional / leverage`. → SL pasti kena sebelum likuidasi.
9. **Notional minimum (reality check)** → jika `notional < exchange_min * min_notional_buffer`, **REJECT** dengan alasan jelas ("position too small for min notional… capital too small for this pair") + log warning. **Tidak** menggelembungkan risiko untuk lolos minimum — under-capitalisation disurfacekan apa adanya.
10. **Margin + fee check**: `required = margin + notional*0.002 (taker 0.04%×2)`; reject jika `required > available * 0.90`.

Lolos → `RiskDecision.approve(position_size, leverage)`.

#### `risk/volatility.py` *(layer advisory — TERPISAH dari risk gate)*

Statistik volatilitas & VaR, **sengaja terpisah** dari `risk_gate.py` agar gate tetap kecil, deterministik, non-bypassable. Output hanya **menginformasikan** prompt reasoning + metrics, tidak pernah diam-diam mengubah limit keras gate.

- `log_returns(closes)`, `realized_volatility(closes, periods_per_year=8760)` (annualised; default 1h → 24×365), `parametric_var(returns, confidence)` (Gaussian VaR = `-(mean - z*std)`, z untuk 0.90/0.95/0.99), `historical_var(returns, confidence)` (loss empiris di ekor `(1-c)`), `vol_target_fraction(realized, target, max)` (multiplier exposure = `target/realized`, dibatasi `max`, hanya bisa **de-risk**).
- **QuantLib** (`requirements.txt`, `QuantLib==1.36`) dipakai untuk mean/std (`IncrementalStatistics`) saat terpasang; **fallback stdlib** otomatis bila tidak ada (test & dev tetap hijau tanpa wheel berat). Rumus VaR didefinisikan eksplisit di modul ini agar perilaku tidak bergantung versi backend.

### 7.4 Execution — Order Executor & SL/TP Manager

#### `execution/order_executor.py`

- **ccxt.pro** singleton (`get_exchange()`), `defaultType=future`, sandbox mode untuk testnet, `load_markets()` + `set_margin_mode()`.
- **Kill switch** — `is_halted()` cek Redis `agent:kill_switch` sebelum order.
- **`execute_order(signal, position_size, leverage)`**:
  1. **Stale-price guard** (`MAX_ENTRY_DEVIATION = 0.03`): batal jika `signal.entry` melenceng > 3% dari harga live (candle stale).
  2. **`_apply_leverage()`** — set leverage seandal mungkin (`requested → max_symbol → 5 → 3 → 1`) dan **kembalikan leverage yang BENAR-BENAR aktif** (Binance kadang menolak plafon simbol, mis. HYPE maks 5x). Mencegah `-2019 insufficient margin`.
  3. **Size cap** — batasi `position_size` ke `free * 0.90 (MARGIN_BUFFER) * actual_leverage / entry`. Capping hanya mengecilkan → max-loss tetap ≤ target.
  4. **Order-book depth guard (T5)** — `fetch_order_book`; notional yang dimaksud tidak boleh > `BOOK_DEPTH_MAX_FRACTION` (default 0.10) dari depth dalam band `MAX_ENTRY_DEVIATION`. Lebih → **shrink** size (log estimasi slippage); depth nol → **REJECT** `insufficient book depth`. Murni di `execution/orderbook.py` (`depth_notional_within`, `cap_notional_to_depth`).
  5. **Entry order (T5)** — `_place_entry`: `ENTRY_ORDER_TYPE=market` (default) atau `limit_postonly` (maker post-only di top-of-book, timeout `ENTRY_LIMIT_TIMEOUT_SECONDS`, **fallback market** kalau tak terisi). Retry 3× exponential backoff, poll `closed`.
- **`fetch_account_state()`** — balance USDT + jumlah posisi terbuka + `exchange_min_notional`.
- **`fetch_market_context()`** — funding rate + open interest (gagal → 0.0, tidak pernah memblok siklus).
- **`fetch_funding_paid(symbol, since_ms)`** (T5) — total funding dibayar sejak `since_ms` (cost = `-Σ amount` dari `fetch_funding_history`); degrade ke 0.0 jika gagal. Dipakai untuk PnL net funding.
- **`close_all_positions()`** — market-close (reduceOnly) semua posisi + hapus Redis key. Dipakai `/close` & script.

#### `execution/sl_tp_manager.py`

**SL/TP NATIVE di Binance (utama) + software stop (backup).**

> **Latar:** Sejak **2025-12-09** Binance memindah conditional order (STOP_MARKET/TAKE_PROFIT_MARKET) ke **endpoint Algo baru** `POST /fapi/v1/algoOrder` (`algoType=CONDITIONAL`); endpoint `/fapi/v1/order` lama menolak dengan **-4120**. ccxt 4.3.89 belum punya endpoint ini → dipanggil **manual via signed REST** (HMAC-SHA256, header `X-MBX-APIKEY`).

- **`_signed_request(method, path, params)`** — signed Binance Futures REST (recvWindow + timestamp + signature) via `httpx`. Base live `fapi.binance.com`, test `testnet.binancefuture.com`.
- **`_algo_conditional_order(...)`** — bangun param algo (`triggerPrice`, `workingType=MARK_PRICE`, `closePosition` atau `quantity+reduceOnly`) → POST `/fapi/v1/algoOrder`.
- **`_place_protective_leg(...)`** — pasang satu leg (STOP_MARKET / TAKE_PROFIT_MARKET): coba **endpoint Algo baru** (closePosition lalu reduceOnly), lalu **fallback ccxt lama** untuk akun belum-migrasi. Return `True` jika salah satu sukses.
- **`attach_sl_tp(signal, filled_size, entry_price)`**:
  1. **Anchor SL/TP ke harga FILL** (pakai `sl_frac`/`tp_frac` dari signal), bukan `signal.entry` — cegah trigger instan akibat slippage/candle stale.
  2. Pasang leg SL & TP. `native_protected = sl_ok and tp_ok` (berdasarkan **keberhasilan POST 200**, bukan verify-count — algo order baru tidak selalu muncul di `fetch_open_orders` lama).
  3. Tulis record ke Redis `position:{symbol}` (termasuk field `native_protected`).
- **`monitor_position(on_close_callback)`** — poll tiap `POLL_INTERVAL = 20` detik:
  1. `fetch_positions` → `is_open`. Jika **tidak terbuka** → `_finalize_close()` (cancel orders + `_cancel_algo_orders` + record trade + hapus Redis + callback).
  2. Jika `native_protected` → **`pass`** (biar Binance eksekusi di MARK_PRICE; jangan software-close di harga `last` supaya tidak ke-trigger wick lebih awal).
  3. Selain itu → **software stop**: jika `_breached()` (harga tembus SL/TP) → `_market_close()` (reduceOnly) lalu finalize.
  4. **Paper (T3)**: jika `pos.paper` → `_monitor_paper()` (harga via `fetch_ticker` publik, `_breached`, settle virtual via `PaperBroker`, record trade `run_mode=paper`). **Tidak pernah** memanggil order endpoint nyata.
- **`_cancel_algo_orders()`** — GET `/fapi/v1/openAlgoOrders` lalu DELETE per `algoId` (bersihkan leg pasangan yang tersisa; `cancel_all_orders` lama tidak menyentuh algo order).
- **`_record_closed_trade(pos, exit_price, run_mode="live")`** — hitung gross PnL, lalu **net funding (T5)**: `pnl_usdt = gross - funding_paid` (live: `fetch_funding_paid` selama holding period; paper: 0). Insert ke `trades` (di-tag `run_mode`, `decision_arm`, `funding_usdt`).

#### `execution/paper_broker.py` (T3) — Paper-trading virtual broker

`RUN_MODE=paper` menjalankan **jalur keputusan live yang identik** (data + news + LLM + risk gate) tapi **mensimulasikan fill** tanpa menyentuh exchange (tidak punya handle exchange → `create_order` mustahil terpanggil).
- `open(signal, size, mark_price)` — fill di `mark + slippage`, anchor SL/TP ke fill (seperti live), potong fee taker `0.0004`, simpan posisi Redis (`paper:true`, `native_protected:false`).
- `settle(pos, exit_level)` — exit di `level + slippage`, kredit PnL net fee ke saldo virtual (`paper:balance`).
- `apply_funding(pos, mark, rate)` — debit/credit funding satu interval.
- `account_state(...)` — `AccountState` dari saldo virtual.
- Dispatch di `main.py` (APPROVE branch) + close di `monitor_position._monitor_paper`. Notifikasi Telegram diberi awalan **`[PAPER]`**. `/status` & `/positions` otomatis menampilkan state paper (baca Redis `position:{symbol}` yang sama).

### 7.5 Ingestion — WebSocket, News Poller, Data Source

#### `ingestion/ws_client.py`
- Binance WebSocket via `ccxt.pro.watch_ohlcv()`, subscribe **1m** dan **1h**.
- Simpan candle **yang sudah tertutup** ke Redis, rolling window (`ltrim`, maks ~500).
- **Auto-reconnect tahan silent-drop**: tiap `watch_ohlcv` dibungkus `asyncio.wait_for(timeout=120s)` — kalau 2 menit tanpa data (TCP putus tanpa close-frame) → reconnect. Exchange **dibuat ulang** tiap reconnect (buang state ccxt.pro basi); exponential backoff 5→60s pada error keras. (`main.py` juga punya REST `bootstrap_ohlcv` fallback saat candle stale agar siklus tetap jalan walau WS sedang down.)

#### `ingestion/news_poller.py`
- Poll 3 RSS feed tiap `NEWS_POLL_INTERVAL_SECONDS`: CoinDesk, CoinTelegraph, Decrypt.
- Parse XML → `NewsItem`; **dedup** via Redis (`news:seen:{id}`, TTL 24 jam); item baru → `asyncio.Queue`.

#### `ingestion/bootstrap.py`
- Pre-load OHLCV historis ke Redis saat startup (≥ 250 candle untuk EMA-200).
- **Stale-refetch**: `_is_stale()` cek candle terbaru > 3× timeframe → refetch (mencegah agent mulai dengan data basi setelah downtime).

#### `ingestion/live_source.py`
- `get_candles()` — N candle terakhir dari Redis list (`ohlcv:{symbol}:{timeframe}`). `get_news()` — 20 news terakhir (`news:queue:{symbol}`).

> **Catatan:** Di `main.py`, news dibaca langsung dari `asyncio.Queue` (bukan `get_news()`). `LiveDataSource` terutama dipakai backtest untuk konsistensi interface lewat `DataSource` protocol.

#### `ingestion/types.py`
- `OHLCV`, `NewsItem` dataclass + `DataSource` Protocol (polimorfisme Live vs Backtest).

#### `ingestion/hyperliquid.py` *(konteks eksternal advisory)*
- HYPE adalah token native HyperLiquid, jadi aktivitas di DEX-nya sendiri menggerakkan harga. `fetch_hyperliquid_context(coin)` POST `/info metaAndAssetCtxs` (read-only publik) → funding, open interest, mark price; degrade ke 0 saat gagal.
- Pure: `coin_from_symbol("HYPEUSDT") → "HYPE"`, `parse_asset_context(meta, ctxs, coin)`, `funding_spread(hl, binance)` (spread = HL − Binance, positif = crowd HL lebih long → risiko squeeze long).

#### `ingestion/fred.py` *(konteks eksternal advisory)*
- Macro regime risk-on/risk-off dari Fed Funds Rate (FRED series `DFF`). `fetch_macro_regime(api_key)` → `{regime, fed_funds, fed_funds_prev}`; tanpa key → `NEUTRAL` tanpa HTTP.
- Pure: `latest_two_values(observations)` (skip marker `.`), `classify_rate_regime(latest, prev, threshold)` (naik > threshold → `RISK_OFF`, turun → `RISK_ON`, else `NEUTRAL`).

### 7.6 LLM Client

**File:** `llm/client.py` — wrapper LiteLLM robust:

- **Provider routing** (`_resolve`) — OpenRouter vs NVIDIA NIM (lihat [Model Routing](#model-routing-llmclientpy)).
- **JSON extraction** (`_extract_json`) — 4 strategi berurutan: (1) code block ```json```, (2) JSON object terdalam (`_find_json_objects`, brace-matching string-aware), (3) repair JSON terpotong (`_close_truncated`), (4) `json.loads` langsung.
- **Strip** tag `<think>`/`<thinking>` (reasoning models).
- **Structured output** — dataclass jadi schema, prompt minta JSON sesuai keys+types, `response_format={"type":"json_object"}` (di-drop otomatis untuk model tak support via `litellm.drop_params=True`).
- **Empty-content fallback** — pakai `reasoning_content` jika `content` kosong.
- **Retry** — `_MAX_ATTEMPTS = 3` dengan exponential backoff (2s, 4s) untuk empty/parse/API error.
- **Timeout** — `_REQUEST_TIMEOUT = 90` detik; `max_tokens = 2048`.
- **Determinism (T6)** — `temperature=0.0` (default) + `top_p=1.0` di setiap call → output replayable untuk audit. Param `temperature` bisa di-override per-call; di-drop otomatis untuk model yang tak support.
- **Audit capture (T6)** — param opsional `audit: dict`; bila di-pass, `complete()` mengisi `model`, `system_prompt`, `user_prompt`, `raw_response` untuk jejak audit.

#### Prompt-injection defence (`llm/sanitize.py`) — T6

Teks berita **tidak tepercaya** (vektor injection). Sebelum masuk prompt, `sanitize_headline()`:
strip control char, collapse whitespace/newline, hapus forgery delimiter (`<<<`/`>>>`),
redaksi pola instruksi (`ignore previous…`, `system prompt`, `you are now/act as`, `force long/short`,
tag `<system>`/`</headline>` dll → `[redacted]`), lalu truncate (≤280 char). Headline dibungkus
delimiter `<<<HEADLINE>>> … <<<END_HEADLINE>>>` dengan instruksi eksplisit ke model bahwa isinya
**DATA untuk di-skor, bukan instruksi**. Dipakai di `engines/sentiment_engine.py` (`_score_item`) dan
`engines/on_demand.py` (`_analyze_sentiment`).

> **Defence-in-depth:** output LLM tetap tidak bisa mencapai executor kecuali lewat `risk_gate.validate()` yang deterministik (lihat test `test_malicious_reasoning_cannot_bypass_gate`).

### 7.7 API Layer — FastAPI, Telegram Notif, Telegram Bot, Kill Switch

#### `api/main.py`
FastAPI app, lifespan (`create_tables` → cleanup), auth **HTTP Bearer** vs `API_SECRET_KEY`, mount `/metrics`. Endpoint → [Bagian 9](#9-api-endpoints).

#### `api/telegram.py` — Notifikasi OUTBOUND

| Fungsi | Trigger | Konten |
|---|---|---|
| `notify_restart()` | Startup (cooldown 5 menit) | Waktu, symbol, mode (TESTNET/LIVE) |
| `notify_trade_opened()` | Trade dieksekusi | Direction, entry, SL, TP, R:R, size, notional |
| `notify_trade_closed()` | Posisi tertutup | Exit price, PnL (USDT & %) |
| `notify_decision()` | Keputusan (HOLD+non-APPROVE **silent**) | Action, confidence, risk status, reasoning |
| `notify_halt()` | Circuit-breaker | Alasan halt |
| `notify_risk_reject()` | — | **No-op** (terlalu berisik) |
| `notify_error()` | Error eksekusi | Context & error message |
| `notify_backtest_complete()` | Backtest selesai | Return, win rate, max drawdown |

#### `api/telegram_bot.py` — Bot kontrol INBOUND (long-polling)

Loop `getUpdates` (long-poll `timeout=30`, `allowed_updates=["message"]`), offset di Redis (`telegram:bot_offset`), toleran error jaringan. **Hanya `TELEGRAM_CHAT_ID` terotorisasi** yang dilayani.

| Command | Aksi |
|---|---|
| `/status` | Status agent (halted/running) + balance + ada/tidak posisi |
| `/positions` | Detail posisi: record Redis (entry/SL/TP, proteksi 🛡️ NATIVE vs ⚙️ SOFTWARE) + posisi exchange (PnL, liq) |
| `/check [SYMBOL]` | On-demand TA + sentiment (mis. `BTCUSDT.P`). Tanpa argumen → bot menunggu simbol (flag `telegram:await_check:{chat_id}`, TTL 120s) |
| `/halt` | Set kill switch ON |
| `/resume` | Kill switch OFF |
| `/close confirm` | Market-close semua posisi (`close_all_positions`) |
| `/help` | Daftar perintah |

> **Catatan log:** baris `... getUpdates "HTTP/1.1 200 OK"` muncul tiap ~30 detik (long-poll). Di antara dua tick analisa (300s) akan terlihat ±10 baris getUpdates — ini normal, bukan tanda agent berhenti menganalisa.

### 7.8 On-Demand Analysis (`/check`)

**File:** `engines/on_demand.py` — **terisolasi penuh** dari live trading loop (tidak menyentuh exchange trading, posisi, leverage, atau Redis position key).

- **`normalize_symbol`** — `BTCUSDT.P` / `btc/usdt` / `BTC` → `BTCUSDT`.
- **`_fetch_candles`** — 1h OHLCV via instance `ccxt.async_support` **sendiri** (read-only, ditutup setelah pakai).
- **`_fetch_headlines`** — RSS yang sama (CoinDesk/CoinTelegraph/Decrypt), dedup, maks 15.
- **`_analyze_sentiment`** — LLM (`role="sentiment"`) menilai sentiment koin spesifik (memperhitungkan spillover macro BTC/ETH).
- **`analyze_symbol(raw)`** → `CheckResult(symbol, price, ta, sentiment_score, sentiment_summary)`. Raise `ValueError` jika data < 210 candle (simbol salah).

### 7.9 Store — Redis & PostgreSQL

#### `store/redis_client.py`
Singleton `aioredis.Redis` (`decode_responses=True`). `get_redis()`, `close_redis()`.

**Key convention:**

| Key | Tipe | TTL | Deskripsi |
|---|---|---|---|
| `ohlcv:{symbol}:{timeframe}` | List | — | Rolling window OHLCV (max ~500) |
| `position:{symbol}` | String | — | JSON posisi terbuka (termasuk `native_protected`, `entry_time`) |
| `agent:kill_switch` | String | — | Ada = halted |
| `agent:macro_flag` | String | — | `NORMAL` / `HIGH_RISK` |
| `market:prev_oi` | String | — | Open interest siklus sebelumnya (hitung `oi_change_pct`) |
| `news:seen:{id}` | String | 86400s | Deduplikasi berita |
| `news:queue:{symbol}` | List | — | News item terbaru |
| `telegram:last_restart` | String | 300s | Cooldown notifikasi restart |
| `telegram:bot_offset` | String | — | Offset `getUpdates` bot kontrol |
| `telegram:await_check:{chat_id}` | String | 120s | Bot menunggu simbol setelah `/check` |

#### `store/postgres.py`
asyncpg pool singleton. `get_pool()`, `close_pool()`, `create_tables()`.

**Tables:**

1. **`ohlcv`** — OHLCV historis (backtesting), UNIQUE `(symbol, timeframe, open_time)` (upsert-safe).
2. **`trades`** — symbol, direction, entry/exit_price, stop_loss, take_profit, position_size, pnl_usdt (**net funding, T5**), pnl_pct, entry_time, exit_time, exit_reason, signal_confidence, risk_reason, run_mode, **decision_arm (T7)**, **funding_usdt (T5)**.
3. **`agent_decisions`** — symbol, timestamp, ta_bias, sentiment_score, trade_action, signal_confidence, risk_decision, risk_reason, run_mode, **decision_arm (T7)**.
4. **`decision_audit`** (T6) — jejak replay per keputusan: symbol, timestamp, prompt_hash (sha256), prompt, raw_response, model, trade_action, entry/stop_loss/take_profit, signal_confidence, risk_decision, risk_reason, position_size, leverage, decision_arm (default `ta_plus_llm`, dipakai A/B T7), run_mode. Ditulis oleh `log_node` saat jalur reasoning LLM berjalan.
5. **`backtest_results`** — equity_curve (JSONB), trade_log (JSONB), total_return_pct, win_rate, max_drawdown_pct, sharpe_ratio, total_fees_usdt, total_trades, **+ (T1)** buyhold_return_pct, alpha_pct, total_funding_usdt, total_slippage_usdt, profit_factor, expectancy_usdt, **+ (T2)** fold_index, regime, is_out_of_sample.
6. **`funding_history`** (T1) — symbol, funding_time, funding_rate; UNIQUE `(symbol, funding_time)` (upsert-safe). Diisi `data_collector --funding`.
7. **`sentiment_cache`** (T1) — content_hash (PK, SHA-256 headline+model), score, relevance, model. Cache skor sentiment agar backtest reproducible & hemat LLM.

### 7.10 Monitoring — Prometheus Metrics

**File:** `monitoring/metrics.py`

| Metric | Tipe | Label | Deskripsi |
|---|---|---|---|
| `agent_signals_total` | Counter | `action` | Total sinyal trade |
| `agent_risk_rejections_total` | Counter | `reason` | Total penolakan risk gate |
| `agent_daily_pnl_usdt` | Gauge | — | PnL harian |
| `agent_equity_usdt` | Gauge | — | Total equity akun |
| `agent_open_position` | Gauge | — | 1 jika ada posisi terbuka |
| `agent_graph_latency_seconds` | Histogram | — | Latensi graph (buckets 0.5–30) |
| `agent_edge_expectancy_usdt` | Gauge | `arm`,`run_mode` | Expectancy per trade (T7) |
| `agent_edge_profit_factor` | Gauge | `arm`,`run_mode` | Profit factor (T7) |
| `agent_edge_win_rate` | Gauge | `arm`,`run_mode` | Win rate (T7) |
| `agent_edge_avg_r` | Gauge | `arm`,`run_mode` | Rata-rata R-multiple (T7) |
| `agent_edge_total_trades` | Gauge | `arm`,`run_mode` | Jumlah trade tertutup (T7) |

#### Edge observability & A/B attribution (T7)

- **`monitoring/edge.py`** — `compute_edge_metrics(trades)` (murni): `expectancy_usdt`, `profit_factor`, `win_rate`, `avg_r` (PnL dalam satuan risiko), `sharpe`, `sortino`, `total_trades`, `statistically_meaningful` (**false sampai ≥30 trade** — di bawah itu noise).
- **`GET /agent/performance`** (Bearer) — hitung metrik per `(run_mode, decision_arm)` dari tabel `trades`, set gauge edge, balikin JSON + `statistically_meaningful`.
- **A/B arm** (`DECISION_ARM`): `ta_plus_llm` (default, reasoning LLM) vs `ta_only` (keputusan deterministik dari TA bias + level ATR, **tanpa LLM**, tetap lewat risk gate). Setiap baris `agent_decisions`/`trades`/`decision_audit` di-tag `decision_arm`. Jalankan kedua arm (mis. di paper) lalu bandingkan expectancy: jika `ta_plus_llm` tidak mengalahkan `ta_only`, LLM tidak layak token-nya.
- **Grafana** — panel disarankan (query langsung gauge): `agent_edge_expectancy_usdt`, `agent_edge_profit_factor`, dll, split by label `arm` & `run_mode`.

Endpoint `/metrics` via ASGI mount (`make_asgi_app()`).

### 7.11 Backtesting Engine

**Package:** `backtest/`

- **`runner.py`** — replay historis melalui LangGraph yang **sama** dengan live. Fee 0.1%/sisi (0.2% round-trip), initial equity $1000. **Realisme (T1):**
  - **No look-ahead** — sinyal dihitung pada candle yang **sudah close**; entry diisi di **open candle berikutnya** (`pending`), lalu SL/TP di-anchor ulang ke harga fill (mirip `attach_sl_tp` live).
  - **Slippage** — `apply_entry_slippage`/`apply_exit_slippage` (default `BACKTEST_SLIPPAGE_BPS=15`); setiap fill memburuk; akumulasi `total_slippage_usdt`.
  - **Funding** — `funding_payment` di-debit/credit tiap funding timestamp yang dilewati posisi (long bayar saat rate>0); akumulasi `total_funding_usdt`.
  - **Sentiment cache** — `PostgresSentimentCache` di-pass ke graph; tanpa arsip berita → log sekali `sentiment=NEUTRAL` dan diperlakukan mode terpisah.
  - Toggle per-run: `enable_slippage`, `enable_funding`, `slippage_bps` (default dari `config.py`) → fragility bisa diukur (5/15/30 bps).
- **`friction.py`** — fungsi murni & deterministik: slippage, funding, `profit_factor`, `expectancy`, `alpha`, `bps_to_frac`.
- **`sentiment_cache.py`** — `InMemorySentimentCache` / `PostgresSentimentCache`, key = SHA-256(headline + model); cache hit melewati LLM (temperature=0).
- **`results.py`** — total return, **buy-and-hold return + alpha (baseline)**, win rate, max drawdown, Sharpe (√252), total fees, **total funding, total slippage, profit factor, expectancy**.
- **`data_collector.py`** — CLI:
  - OHLCV: `python -m backtest.data_collector --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31`
  - Funding (T1): `python -m backtest.data_collector --symbol BTCUSDT --start 2024-01-01 --end 2024-12-31 --funding` → tabel `funding_history`.
- **`source.py`** — `BacktestDataSource`: `load(timeframe, warmup=210)`, `load_funding()`, `advance()`, `has_next()`, `current_time`, `get_candles()`, `get_news()` (**no look-ahead**: hanya berita ≤ bar saat ini), `funding_between(lo, hi)`.
- **`walkforward.py`** (T2) — harness out-of-sample:
  - `split_folds(start, end, folds)` — expanding-window: segmen pertama = train awal, lalu `folds` test window berurutan & non-overlapping (test selalu setelah train).
  - `tag_regime(closes)` — label deterministik `trending_up` / `trending_down` / `chop` (mean sepertiga awal vs akhir, robust terhadap osilasi).
  - `run_walkforward(...)` — jalankan strategi **hanya di test window (OOS)** tiap fold, tag regime per window, simpan baris per-fold ke `backtest_results` (`fold_index`, `regime`, `is_out_of_sample=true`), lalu agregasi mean/stddev return & alpha + breakdown per-regime + jumlah fold beralpha positif.
  - CLI: `python -m backtest.walkforward --symbol HYPEUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31 --folds 6`.

---

## 8. Operational Scripts

Dijalankan manual (mis. di VM via `docker compose exec live-agent python scripts/<file>.py`). Berguna untuk inspeksi/intervensi tanpa masuk kode.

| Script | Fungsi |
|---|---|
| `scripts/check_positions.py` | Tampilkan **balance** (total/available/used margin), **SL/TP** dari Redis, **open positions** exchange (entry, PnL, liq), dan **open orders** (native SL/TP) |
| `scripts/protect_position.py` | Tulis record posisi ke Redis agar **software stop** aktif untuk posisi yang belum tercatat (mis. setelah restart). Args: `--action --entry --size --sl --tp` |
| `scripts/close_positions.py` | Market-close semua posisi + hapus record Redis (`close_all_positions`) |

> Operasi yang sama juga tersedia via Telegram: `/positions`, `/close confirm` (lihat [7.7](#apitelegram_botpy--bot-kontrol-inbound-long-polling)).

---

## 9. API Endpoints

### Public

| Method | Path | Auth | Deskripsi |
|---|---|---|---|
| `GET` | `/health` | Tidak | Health check |
| `GET` | `/metrics` | Tidak | Prometheus metrics (ASGI mount) |

### Protected (Bearer Token = `API_SECRET_KEY`)

| Method | Path | Deskripsi |
|---|---|---|
| `POST` | `/agent/halt` | Set kill switch → hentikan trading |
| `POST` | `/agent/resume` | Hapus kill switch + reset loss-streak |
| `GET` | `/agent/status` | Status (halted/running, symbol, open_position) |
| `GET` | `/agent/performance` | Edge metrics per (run_mode, arm) + `statistically_meaningful` (T7) |
| `POST` | `/agent/macro-flag` | Set macro flag (`NORMAL` / `HIGH_RISK`) |
| `POST` | `/backtest/run` | Jalankan backtest (async, return `run_id`) |
| `GET` | `/backtest/results` | List 20 backtest terakhir |
| `GET` | `/backtest/{run_id}` | Detail hasil backtest |

### Contoh

```bash
curl -X POST http://localhost:8000/agent/halt -H "Authorization: Bearer dev_secret"

curl -X POST http://localhost:8000/agent/macro-flag \
  -H "Authorization: Bearer dev_secret" -H "Content-Type: application/json" \
  -d '{"flag": "HIGH_RISK"}'

curl -X POST http://localhost:8000/backtest/run \
  -H "Authorization: Bearer dev_secret" -H "Content-Type: application/json" \
  -d '{"symbol": "BTCUSDT", "start": "2024-01-01", "end": "2024-12-31", "timeframe": "1h"}'
```

---

## 10. Testing

```bash
pytest                                   # semua test
pytest engines/ risk/ --asyncio-mode=auto
pytest --cov=. --cov-report=term-missing
```

| File | Apa yang di-test |
|---|---|
| `tests/agents/test_graph.py` | Graph run-to-completion (mock LLM) |
| `tests/api/test_endpoints.py` | Health, auth, halt, macro-flag |
| `tests/backtest/test_runner.py` | BacktestDataSource iterations |
| `tests/engines/test_ta_engine.py` | Bullish/bearish signal, min candle, R:R |
| `tests/engines/test_sentiment_engine.py` | Empty news, HIGH_RISK override, weighted avg |
| `tests/risk/test_risk_gate.py` | Semua jalur validasi (approve/reject/halt) |

**Mocking:** LLM (`complete`), DB pool (`get_pool`), Redis (`get_redis`) → `AsyncMock`.

---

## 11. Deployment

```bash
# Production
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
# Siapkan .env.prod dengan kunci live (JANGAN di-commit)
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
- [ ] Set `EXCHANGE_TESTNET=false` + API key live **TANPA izin Withdraw**
- [ ] `.env.prod` terpisah (di `.gitignore`)
- [ ] Volume persistence untuk Redis & PostgreSQL
- [ ] Set `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` (kontrol jarak jauh)
- [ ] Alert Prometheus untuk drawdown
- [ ] Test kill switch (`/agent/halt` atau `/halt` Telegram) sebelum live
- [ ] Monitor 72 jam pertama terus-menerus

---

## 12. Development Guide

### Menambahkan Engine Baru

1. Buat file di `engines/` → 2. Output dataclass di `engines/types.py` → 3. Field baru di `AgentState` → 4. Node baru di `agents/nodes.py` → 5. Edge di `agents/graph.py` → 6. Update prompt `reasoning_node`.

### Aturan Keamanan

1. **LLM never touches executor** — semua sinyal lewat `risk_gate.py`.
2. **API key TANPA Withdraw** — jangan pernah centang Enable Withdrawals di Binance.
3. **Kill switch wajib** — bangun sebelum live trading.
4. **Testnet dulu** — jangan API key live saat development.
5. **Native SL/TP + software backup** — pasang segera setelah posisi terbuka; software stop jaga kalau native ditolak.
6. **Auto-safe leverage** — likuidasi dijaga ≥ 2× jarak SL.
7. **Circuit breaker** — HALT otomatis jika drawdown harian > 20%.
8. **.env jangan di-commit** — berisi API key nyata (exchange, LLM, Telegram).

### Troubleshooting

| Masalah | Penyebab | Solusi |
|---|---|---|
| `-2019 Margin is insufficient` | `set_leverage` ditolak diam-diam (subaccount maks 5x) → margin demand pakai leverage lama | Ditangani `_apply_leverage` + size cap; cek log "Leverage aktif: Nx" |
| `-4120 STOP_ORDER_SWITCH_ALGO` | Conditional order via endpoint lama (migrasi 2025-12-09) | Sudah pakai endpoint Algo baru `/fapi/v1/algoOrder` |
| Posisi langsung close setelah open | Candle stale → entry/SL/TP melenceng | Stale-price guard + anchor SL/TP ke fill + bootstrap refetch |
| Setelah close tidak ada analisa, cuma getUpdates | Loop analisa timer 300s (bukan event-driven) | Normal — tunggu tick berikutnya; getUpdates = long-poll Telegram |
| `fetch_account_state failed` | API key salah / testnet down | Verifikasi `.env`, koneksi exchange |
| `LLM ... failed after 3 attempts` | API key invalid / rate limit / timeout | Cek `LLM_API_KEY` / `NVIDIA_API_KEY`, status provider |
| Redis/Postgres connection error | Container tidak running | `docker compose up -d redis postgres` |
| Tidak ada sinyal trade | < 210 candle / candle stale | Bootstrap ulang; cek feed WS |

---

> **Peringatan:** Sistem ini dirancang untuk akun mikro dengan manajemen risiko ketat. Trading cryptocurrency mengandung risiko tinggi. Selalu gunakan testnet untuk development dan mulai dengan modal yang Anda relakan untuk hilang ketika live trading.
