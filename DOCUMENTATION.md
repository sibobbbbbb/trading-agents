# Crypto Trading Agent — Dokumentasi Lengkap

> **Autonomous crypto trading agent** berbasis Python dengan **LangGraph** sebagai orkestrator stateful dan **SignalSource** deterministik sebagai satu-satunya sumber sinyal.
> Menargetkan **Binance USDⓈ-M Futures** dan dirancang untuk akun mikro dengan modal rendah.
>
> **Status pasca-cleanup (TASK_REPO_CLEANUP.md, 2026-07):** seluruh lapisan sinyal yang tidak tervalidasi (LLM reasoning, sentiment, advisory engines, TA vote stack) telah DIHAPUS berdasarkan bukti pengujian. Agent sekarang berjalan dengan `NullSignalSource` — loop hidup, keputusan tercatat, **tidak pernah trade** — sampai detector stack deterministik yang tervalidasi di-plug-in. Lihat `PROJECT_STATUS.md` untuk changelog dan bukti per komponen.

---

## Daftar Isi

1. [Arsitektur Sistem](#1-arsitektur-sistem)
2. [Tech Stack](#2-tech-stack)
3. [Struktur Direktori](#3-struktur-direktori)
4. [Setup & Instalasi](#4-setup--instalasi)
5. [Konfigurasi](#5-konfigurasi)
6. [LangGraph Pipeline & Agent Loop](#6-langgraph-pipeline--agent-loop)
7. [Komponen Detail](#7-komponen-detail)
   - [7.1 SignalSource — Interface Sinyal Tunggal](#71-signalsource--interface-sinyal-tunggal)
   - [7.2 Agents — State & Graph](#72-agents--state--graph)
   - [7.3 Indicators — Helper Murni](#73-indicators--helper-murni)
   - [7.4 Risk Gate](#74-risk-gate)
   - [7.5 Execution — Order Executor & SL/TP Manager](#75-execution--order-executor--sltp-manager)
   - [7.6 Ingestion — WebSocket & Data Sources](#76-ingestion--websocket--data-sources)
   - [7.7 API Layer — FastAPI, Telegram Notif, Telegram Bot, Kill Switch](#77-api-layer--fastapi-telegram-notif-telegram-bot-kill-switch)
   - [7.8 Store — Redis & PostgreSQL](#78-store--redis--postgresql)
   - [7.9 Monitoring — Prometheus, Edge Metrics, Attribution](#79-monitoring--prometheus-edge-metrics-attribution)
   - [7.10 Backtesting Engine](#710-backtesting-engine)
8. [Operational Scripts](#8-operational-scripts)
9. [API Endpoints](#9-api-endpoints)
10. [Testing](#10-testing)
11. [Deployment](#11-deployment)
12. [Development Guide](#12-development-guide)

---

## 1. Arsitektur Sistem

Sistem berjalan sebagai **stateful graph 3 node** (decision engine) yang di-orkestrasi oleh sebuah **agent loop** terpisah. Eksekusi order terjadi **di luar graph** untuk menjaga pemisahan tegas antara *keputusan* dan *aksi*.

```
 ================== INSIDE LANGGRAPH (agents/graph.py) ==================

                      +-------------------+
                      |      START        |
                      +--------+----------+
                               |
                      +--------v---------+
                      |   signal_node    | <- SignalSource pluggable
                      | (NullSignalSource|    (default: selalu HOLD)
                      |  sampai ada stack|
                      |  tervalidasi)    |
                      +--------+---------+
                               |
                      +--------v--------+
                      |   risk_gate      | <- NON-BYPASSABLE, deterministik
                      +--------+--------+
                               |
                      +--------v-------+
                      |   log_node     |  (Postgres agent_decisions)
                      +--------+-------+
                               |
                           +---v---+
                           |  END  |
                           +-------+

 ============== OUTSIDE GRAPH (main.py -- setelah graph.ainvoke) ==============

   risk_decision == APPROVE
              |
              v
   +---------------------+   +----------------------------+
   |  execute_order()    |-->|  attach_sl_tp()            |
   |  ccxt.pro market    |   |  * NATIVE Binance algo SL/TP |
   |  * leverage auto-fit|   |    (/fapi/v1/algoOrder)    |
   |  * size cap         |   |  * SOFTWARE stop backup    |
   |  * stale-price guard|   +----------------------------+
   +---------------------+

 ============== BACKGROUND TASKS (asyncio.gather -- 4 paralel) ==============

  run_ws_client       run_agent_loop     monitor_position    run_bot
  (candle stream)     (tiap 300s)        (tiap 20s, SL/TP)   (Telegram cmd)
```

**Prinsip desain inti:** sumber sinyal **tidak pernah memiliki akses langsung ke order executor**. Semua sinyal melewati `risk_gate.py` deterministik, dan eksekusi hanya terjadi di `main.py` setelah gate APPROVE. Invariant era-LLM ini dipertahankan secara struktural meskipun lapisan LLM sudah dihapus.

---

## 2. Tech Stack

| Lapisan | Teknologi | Versi |
|---|---|---|
| **Orkestrasi** | LangGraph | 0.2.28+ |
| **Sinyal** | `engines/signal_source.py` (deterministik, pluggable) | -- |
| **Indikator** | pandas murni (`engines/indicators.py`) | pandas 2.3.2 |
| **Data Pasar** | Binance WebSocket via ccxt.pro | 4.3.89 |
| **Eksekusi Exchange** | ccxt.pro + signed REST manual (endpoint Algo) | 4.3.89 |
| **State / Cache** | Redis (asyncio) | 5.0.8 |
| **Trade Log** | PostgreSQL (asyncpg) | 0.29.0 |
| **API Layer** | FastAPI + uvicorn | 0.115.0 |
| **Bot kontrol** | Telegram long-polling (`getUpdates`) | -- |
| **Metrik** | Prometheus + Grafana | -- |
| **Vol/VaR** | QuantLib (opsional, fallback stdlib) | 1.36 |
| **Runtime** | Python 3.12 + asyncio | -- |
| **Container** | Docker Compose | -- |

---

## 3. Struktur Direktori

```
crypto-agents/
|
+-- agents/                  # LangGraph graph definitions & nodes
|   +-- graph.py             # StateGraph builder: signal -> risk_gate -> log
|   +-- nodes.py             # signal_node (+ set_signal_source), risk_gate_node, log_node
|   +-- state.py             # Dataclasses: AgentState, TradeSignal, RiskDecision, AccountState
|
+-- api/                     # FastAPI app, notifikasi & bot kontrol
|   +-- main.py              # FastAPI app, kill switch, backtest endpoints
|   +-- telegram.py          # Notifikasi Telegram OUTBOUND (trade open/close, error, halt, decision)
|   +-- telegram_bot.py      # Bot kontrol INBOUND: /status /positions /halt /resume /close /performance /attribution
|
+-- backtest/                # Backtesting engine
|   +-- data_collector.py    # CLI menarik OHLCV + funding history dari exchange
|   +-- friction.py          # slippage/funding/profit-factor/expectancy/alpha (pure)
|   +-- walkforward.py       # walk-forward OOS folds + regime tagging (T2)
|   +-- results.py           # Kalkulasi performa (return, drawdown, Sharpe)
|   +-- runner.py            # Backtest runner: replay historis melalui graph yang sama
|   +-- source.py            # BacktestDataSource (mimik LiveDataSource)
|
+-- engines/
|   +-- signal_source.py     # SignalSource protocol + MarketContext + NullSignalSource
|   +-- indicators.py        # Helper murni: EMA, true range/ATR (Wilder), swing S/R, last_value
|   +-- types.py             # LEGACY: Bias/TASignal (hanya dipakai skrip studi beku scripts/session_*)
|
+-- execution/               # Eksekusi order & manajemen posisi
|   +-- order_executor.py    # Market order via ccxt.pro, leverage auto-fit, size cap, kill switch
|   +-- sl_tp_manager.py     # Native algo SL/TP + software-stop backup, position monitor
|   +-- paper_broker.py      # Virtual broker untuk RUN_MODE=paper (T3)
|   +-- orderbook.py         # Depth guard + funding-net PnL (pure, T5)
|
+-- ingestion/               # Data ingestion
|   +-- bootstrap.py         # Pre-load + stale-refetch historical OHLCV ke Redis
|   +-- live_source.py       # LiveDataSource (baca candle dari Redis)
|   +-- types.py             # OHLCV dataclass, DataSource protocol
|   +-- ws_client.py         # Binance WebSocket streaming (1m, 1h)
|
+-- monitoring/              # Prometheus metrics + trade slicing
|   +-- metrics.py           # Counter, Gauge, Histogram
|   +-- edge.py              # compute_edge_metrics: expectancy, profit_factor, win_rate (T7)
|   +-- attribution.py       # Slicing trade per bucket: filter_recent, attribution_by, rank_buckets
|
+-- risk/                    # Risk gate (NON-BYPASSABLE)
|   +-- risk_gate.py         # Validasi: R:R, drawdown, notional, loss-sizing, auto-leverage
|   +-- volatility.py        # Realized vol + VaR advisory (QuantLib/stdlib fallback)
|
+-- scripts/                 # Operational & analysis scripts (dijalankan manual)
|   +-- check_positions.py   # Cek balance + posisi + SL/TP + open orders
|   +-- protect_position.py  # Tulis record posisi ke Redis (aktifkan software stop manual)
|   +-- close_positions.py   # Market-close semua posisi + hapus record Redis
|   +-- preflight_resume.py  # Read-only sanity check sebelum resume agent pasca VM pause
|   +-- diagnose_pull_ledger.py    # Tarik trade ledger otoritatif dari exchange (D1)
|   +-- diagnose_mae_mfe.py        # Diagnostik MAE/MFE per trade, read-only (D2)
|   +-- funding_feasibility.py     # Studi kelayakan strategi funding HYPEUSDT (hasil: NO-GO)
|   +-- session_*.py               # Skrip studi beku (SESSION B/C1/C1b/C1b.2/Option A) — bukti evaluasi
|   +-- xander_parse_signals.py    # Xander Phase 0a: parser sinyal Telegram -> dataset kanonik
|   +-- xander_mine_recaps.py      # Xander Phase 0b B1+B2: recap-claims + outcome-update miner
|   +-- xander_reconstruct_outcomes.py  # Xander Phase 0b B3+B4: rekonstruksi OHLCV + laporan (NO-GO)
|
+-- store/                   # State & persistence
|   +-- postgres.py          # asyncpg pool, schema CREATE + migratable ALTER TABLE + catatan kolom legacy
|   +-- redis_client.py      # Redis asyncio client singleton
|
+-- tests/                   # Unit tests (pytest + pytest-asyncio)
|   +-- agents/  api/  backtest/  engines/  execution/  ingestion/
|   +-- monitoring/  risk/  scripts/
|   +-- test_paper_broker.py
|
+-- docs/                    # Runbook, hasil diagnosis, laporan sesi, dataset Xander
|   +-- RUNBOOK_PAUSE_RESUME.md    # Prosedur pause/resume Azure VM
|   +-- DIAGNOSIS_RESULTS.md       # Hasil diagnosis kerugian live run
|   +-- FUNDING_FEASIBILITY.md     # Studi funding HYPEUSDT (NO-GO)
|   +-- SESSION_*.md               # Laporan sesi simulasi/backtest (A, B, C1, C1b, C1b.2, Option A)
|   +-- xander/                    # Phase 0 dataset + XANDER_PHASE0_REPORT.md (NO-GO)
+-- config.py                # Pydantic BaseSettings (.env)
+-- main.py                  # Entry point: asyncio.gather 4 service
+-- Dockerfile               # Python 3.12-slim
+-- docker-compose.yml       # agent, redis, postgres, prometheus, grafana
+-- docker-compose.override.yml  # Dev override: hot-reload, live-agent
+-- docker-compose.prod.yml  # Prod: .env.prod
+-- requirements.txt         # Dependencies pinned
+-- .env.example             # Template env
+-- CLAUDE.md                # Petunjuk untuk Claude Code
+-- DOCUMENTATION.md         # Dokumentasi ini
+-- PROJECT_STATUS.md        # Status proyek + changelog cleanup
+-- TASK_REPO_CLEANUP.md     # Spec cleanup signal-stack (terlaksana 2026-07)
```

## 4. Setup & Instalasi

### Prasyarat

- Python 3.12+
- Docker & Docker Compose (untuk Redis, PostgreSQL, Prometheus, Grafana)
- Akun Binance Futures Testnet (untuk development) -- **API key TANPA izin Withdraw**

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
# Edit .env: isi API key Binance Testnet, Telegram (opsional), dll.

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
# - agent        (FastAPI)      -> http://localhost:8000
# - live-agent   (main.py loop) -- hanya di dev (docker-compose.override.yml)
# - redis        (Redis)        -> localhost:6379
# - postgres     (PostgreSQL)   -> localhost:5432
# - prometheus   (Metrics)      -> http://localhost:9090
# - grafana      (Dashboard)    -> http://localhost:3000
```

> **Dual-service architecture** (`docker-compose.override.yml`): Di development ada 2 service agent:
> - `agent` -- FastAPI server (API endpoints, metrics)
> - `live-agent` -- `python main.py` (agent loop, WebSocket, Telegram bot)

## 5. Konfigurasi

Semua konfigurasi via file `.env` (atau environment variables), divalidasi oleh `config.py` menggunakan Pydantic `BaseSettings` (`extra="ignore"` — variabel lama dari era pra-cleanup diabaikan tanpa error).

### Variabel Environment

| Variabel | Wajib | Default | Deskripsi |
|---|---|---|---|
| `EXCHANGE` | Tidak | `binance` | Exchange ID (ccxt format) |
| `EXCHANGE_TESTNET` | Tidak | `true` | Gunakan sandbox/testnet |
| `EXCHANGE_API_KEY` | Ya | -- | API key exchange (**TANPA Withdraw**) |
| `EXCHANGE_API_SECRET` | Ya | -- | API secret exchange |
| `TRADING_SYMBOL` | Tidak | `BTCUSDT` | Pair yang di-trade |
| `REDIS_URL` | Tidak | `redis://localhost:6379` | Redis connection |
| `DATABASE_URL` | Tidak | `postgresql://trader:trader@localhost:5432/trading` | PostgreSQL connection |
| `TELEGRAM_BOT_TOKEN` | Tidak | -- | Bot token Telegram (notif + bot kontrol) |
| `TELEGRAM_CHAT_ID` | Tidak | -- | Chat ID terotorisasi |
| `API_SECRET_KEY` | Tidak | `dev_secret` | Bearer token untuk API auth (produksi WAJIB diganti) |
| `API_PORT` | Tidak | `8000` | Port FastAPI |
| `FUTURES_LEVERAGE` | Tidak | `3` | Leverage diminta (di-auto-fit) |
| `FUTURES_MARGIN_MODE` | Tidak | `isolated` | `isolated` atau `cross` |
| `RISK_PROFILE` | Tidak | `validation` | `validation` atau `aggressive` (nilai lain -> ValueError saat startup) |
| `RUN_MODE` | Tidak | `live` | `live` (order riil) atau `paper` (virtual broker, T3) |
| `PAPER_INITIAL_BALANCE` | Tidak | `1000.0` | Saldo awal paper broker |
| `ENTRY_ORDER_TYPE` | Tidak | `market` | `market` atau `limit_postonly` (fallback market, T5) |
| `ENTRY_LIMIT_TIMEOUT_SECONDS` | Tidak | `10.0` | Timeout post-only limit sebelum fallback market |
| `BOOK_DEPTH_MAX_FRACTION` | Tidak | `0.10` | Notional order <= fraksi ini dari depth order book (T5) |
| `BACKTEST_SLIPPAGE_BPS` | Tidak | `15.0` | Slippage per fill (basis point) di backtest (T1) |
| `BACKTEST_ENABLE_SLIPPAGE` | Tidak | `true` | Toggle friksi slippage backtest |
| `BACKTEST_ENABLE_FUNDING` | Tidak | `true` | Toggle friksi funding backtest |

> Variabel era pra-cleanup (`LLM_*`, `NVIDIA_*`, `SENTIMENT_*`, `REASONING_*`, `SUBAGENT_*`, `MIN_SIGNAL_CONFIDENCE`, `DECISION_ARM`, `NEWS_POLL_*`, `FEAR_GREED_*`, `ONCHAIN_*`, `WHALE_*`, `NEUROAPI_*`, `FRED_*`, `HYPERLIQUID_*`, `VOL_TARGET_ANNUAL`) sudah TIDAK dibaca; `extra="ignore"` membuat file `.env` lama tetap valid.

---

## 6. LangGraph Pipeline & Agent Loop

### Graph Definition (`agents/graph.py`)

| Node | Fungsi | Input | Output |
|---|---|---|---|
| `signal_node` | Panggil SignalSource aktif (default `NullSignalSource`) | `candles_1h`, `MarketContext` (funding/OI) | `trade_signal` (HOLD jika sumber None) |
| `risk_gate_node` | Validasi risiko deterministik | `trade_signal`, `account` | `risk_decision` |
| `log_node` | Log keputusan ke PostgreSQL | `trade_signal`, `risk_decision` | -- |

Edge: `START -> signal -> risk_gate -> log -> END` (linear; eksekusi di luar graph).

### Agent Loop (`main.py` -> `run_agent_loop`)

Loop berjalan setiap `TICK_INTERVAL = 300` detik. Per siklus:

1. Ambil candle 1h dari `LiveDataSource`. **Skip** jika `< 210` candle; candle basi (> 3 jam) memicu fallback REST bootstrap.
2. Fetch account state (exchange atau paper broker), cek posisi terbuka + loss streak dari Redis.
3. Fetch `funding_rate` + `open_interest`, hitung `oi_change_pct`.
4. Hitung `realized_vol` + `var_95` dari closes (Prometheus gauges; tidak masuk keputusan).
5. Bangun `AgentState`, jalankan `graph.ainvoke(state)`.
6. **APPROVE:** `execute_order()` -> `attach_sl_tp()` -> `notify_trade_opened()`. (Paper mode: fill virtual `PaperBroker`.)
7. **HALT:** `notify_halt()`. **REJECT:** increment `agent_risk_rejections_total`.

### Concurrency Model

```python
await asyncio.gather(
    run_ws_client(...),      # WebSocket streaming candle (1m, 1h)
    run_agent_loop(...),     # Loop utama (tiap 300 detik)
    monitor_position(...),   # Poll posisi tiap 20 detik
    run_bot(),               # Telegram command bot
)
```

---

## 7. Komponen Detail

### 7.1 SignalSource — Interface Sinyal Tunggal

**File:** `engines/signal_source.py` — titik masuk sinyal satu-satunya pasca-cleanup.

```python
@dataclass
class MarketContext:
    symbol: str
    funding_rate: float = 0.0
    open_interest: float = 0.0
    oi_change_pct: float = 0.0

class SignalSource(Protocol):
    def compute_signal(self, candles: list[OHLCV], state: MarketContext) -> TradeSignal | None: ...

class NullSignalSource:
    def compute_signal(self, candles, state) -> None:  # selalu no-signal
        return None
```

- **Kontrak:** deterministik, bebas side-effect, return `TradeSignal` (LONG/SHORT + level) atau `None` (HOLD). Risk gate di hilir tetap non-bypassable apa pun outputnya.
- **Registrasi:** `agents.nodes.set_signal_source(source)`. Default `NullSignalSource` — repo **paused by design** sampai detector stack (EMA 13/21, fib golden pocket, deviation, liquidity sweep, engulfing) tervalidasi dan di-plug-in (task berikutnya, dengan spec + pre-registration sendiri).

### 7.2 Agents -- State & Graph

#### `agents/state.py`

```python
@dataclass
class TradeSignal:
    action: str          # "LONG" | "SHORT" | "HOLD"
    entry: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0
    reasoning: str = ""

@dataclass
class AccountState:
    total_equity_usdt: float
    available_balance_usdt: float
    daily_pnl_pct: float
    open_positions: int
    exchange_min_notional: float
    consecutive_losses: int = 0   # losing streak dari Redis agent:loss_streak

@dataclass
class AgentState:
    symbol: str
    candles_1m: list[OHLCV]
    candles_1h: list[OHLCV]
    trade_signal: TradeSignal | None
    risk_decision: RiskDecision | None
    account: AccountState | None
    funding_rate: float = 0.0
    open_interest: float = 0.0
    oi_change_pct: float = 0.0
    run_mode: str = "live"       # "live" | "paper" | "backtest"
```

Semua field era lapisan-lama (news, ta/sentiment/onchain/whale/neuro signal, macro_flag, fear_greed, hl_*, macro_regime, decision_audit, sentiment_cache) sudah dihapus.

### 7.3 Indicators — Helper Murni

**File:** `engines/indicators.py` — building block deterministik untuk detector stack masa depan; **tanpa** logika sinyal/vote/bias.

| Fungsi | Deskripsi |
|---|---|
| `to_dataframe(candles)` | OHLCV dataclass -> DataFrame open/high/low/close/volume |
| `ema(closes, length)` | EMA (span=length, adjust=False — gaya TradingView) |
| `true_range(df)` | max(H-L, \|H-prev C\|, \|L-prev C\|) |
| `atr(df, length=14)` | ATR smoothing Wilder (RMA, alpha=1/length) |
| `swing_levels(df, window=20)` | (support terdekat di bawah, resistance terdekat di atas) dari rolling extremes trailing — tanpa lookahead |
| `last_value(series, default)` | Nilai terakhir dengan guard NaN/empty |

`engines/types.py` (Bias/TASignal) berstatus **LEGACY** — hanya di-import skrip studi beku `scripts/session_*`.

### 7.4 Risk Gate

**File:** `risk/risk_gate.py` -- **NON-BYPASSABLE**, deterministik. Konstanta dari `RiskProfile` di `config.py` — tidak pernah dari sumber sinyal. **Tidak berubah dalam cleanup.**

#### Risk Profiles

Profil dipilih lewat env `RISK_PROFILE` (default `validation`):

| Parameter | `validation` (default) | `aggressive` | Deskripsi |
|---|---|---|---|
| `max_loss_per_trade` | `0.01` (1%) | `0.10` (10%) | Maks rugi per trade dari equity |
| `max_daily_drawdown` | `0.05` (5%) | `0.20` (20%) | Circuit-breaker harian -> HALT |
| `max_leverage` | `3` | `10` | Plafon leverage |
| `min_risk_reward` | `2.0` | `2.0` | TP >= 2x jarak SL |
| `min_notional_buffer` | `1.05` | `1.05` | Order >= 5% di atas minimum exchange |
| `max_open_positions` | `1` | `1` | Satu posisi terbuka maksimal |
| `liq_buffer` | `2.0` | `2.0` | Likuidasi minimal 2x jarak SL dari entry |
| `max_consecutive_losses` | `4` | `4` | Breaker beruntun-rugi -> HALT |

#### Alur Validasi (`validate`)

1. HOLD -> reject.
2. Daily drawdown -> HALT.
3. Loss streak -> HALT.
4. Max open positions -> reject.
5. SL wajib, entry > 0, stop_distance != 0.
6. R:R check -> reject jika TP/SL < min_risk_reward.
7. **Loss-oriented sizing**: `position_size = (equity * max_loss_per_trade) / stop_distance`.
8. **Auto-safe leverage**: `safe_leverage = 1 / (liq_buffer * stop_pct)`.
9. Notional minimum -> REJECT (tidak gelembungkan risiko).
10. Margin + fee check -> reject jika `required > available * 0.90`.

#### `risk/volatility.py` *(advisory)*

`realized_volatility`, `parametric_var`, `historical_var`, `vol_target_fraction` -- hanya untuk Prometheus gauges, tidak mengubah limit keras gate. Backend QuantLib jika tersedia, stdlib jika tidak.

### 7.5 Execution -- Order Executor & SL/TP Manager

**Tidak berubah dalam cleanup** kecuali penghapusan penulisan kolom legacy.

#### `execution/order_executor.py`

Kill switch, stale-price guard (3%), leverage auto-fit, size cap (90% free), order-book depth guard. `ENTRY_ORDER_TYPE=market` (default) atau `limit_postonly` dengan fallback market.

**Burst-fill guard** (fix race condition SESSION A/A2): (a) Redis NX lock `lock:execute:{symbol}` (TTL 60s) mencegah dua instance agent mengeksekusi order bersamaan; (b) placeholder posisi yang ditulis sebelum `execute_order()` dibersihkan jika order gagal / return `None`.

#### `execution/sl_tp_manager.py`

**Native Binance Algo SL/TP** (`POST /fapi/v1/algoOrder`, migrasi 2025-12-09) + software stop backup.

- `attach_sl_tp` -- anchor SL/TP ke harga FILL (bukan signal.entry).
- `monitor_position` -- poll 20 detik; native -> biarkan Binance; else software stop.
- `_record_closed_trade` -- INSERT ke `trades` (net-funding PnL). Kolom `decision_arm` dan insert `signal_attribution` sudah TIDAK ditulis (lihat catatan kolom legacy di `store/postgres.py`).

#### `execution/paper_broker.py` (T3)

`RUN_MODE=paper` -- fill virtual, tanpa menyentuh exchange. Notifikasi diberi awalan `[PAPER]`.

### 7.6 Ingestion -- WebSocket & Data Sources

#### `ingestion/ws_client.py`
Binance WebSocket, auto-reconnect tahan silent-drop (`asyncio.wait_for(timeout=120s)`), exponential backoff 5->60s.

#### `ingestion/bootstrap.py`
Pre-load OHLCV historis saat startup (>= 250 candle), stale-refetch jika down.

#### `ingestion/live_source.py`
`LiveDataSource.get_candles()` — baca rolling window candle dari Redis.

#### `ingestion/types.py`
`OHLCV` dataclass + `DataSource` protocol (`get_candles` saja — `NewsItem`/`get_news` dihapus bersama pipeline berita).

### 7.7 API Layer -- FastAPI, Telegram Notif, Telegram Bot, Kill Switch

#### `api/telegram_bot.py` -- Bot kontrol INBOUND

| Command | Aksi |
|---|---|
| `/status` | Status agent (halted/running) + balance + posisi |
| `/positions` | Detail posisi: entry/SL/TP, NATIVE vs SOFTWARE protection |
| `/halt` | Set kill switch ON |
| `/resume` | Kill switch OFF + reset loss streak |
| `/close confirm` | Market-close semua posisi |
| `/performance` | Edge metrics 7/30 hari |
| `/attribution [hari]` | Slicing edge per direction |
| `/help` | Daftar perintah |

(`/check` dihapus — dibangun di atas stack TA+sentiment yang sudah tidak ada.)

### 7.8 Store -- Redis & PostgreSQL

#### Redis Key Convention

| Key | Tipe | TTL | Deskripsi |
|---|---|---|---|
| `ohlcv:{symbol}:{timeframe}` | List | -- | Rolling window OHLCV |
| `position:{symbol}` | String | -- | JSON posisi terbuka |
| `agent:kill_switch` | String | -- | Ada = halted |
| `market:prev_oi` | String | -- | OI siklus sebelumnya |
| `agent:loss_streak` | String | -- | Counter loss berurutan |
| `lock:execute:{symbol}` | String | 60s | NX lock burst-fill guard (cegah eksekusi konkuren) |
| `telegram:last_restart` | String | 300s | Cooldown notifikasi restart |
| `telegram:bot_offset` | String | -- | Offset `getUpdates` |

#### PostgreSQL Tables

1. **`ohlcv`** -- OHLCV historis.
2. **`trades`** -- symbol, direction, entry/exit, SL/TP, pnl_usdt (net funding), pnl_pct, run_mode, funding_usdt, exit_reason.
3. **`agent_decisions`** -- log per siklus: trade_action, signal_confidence, risk_decision, risk_reason, run_mode.
4. **`backtest_results`** -- equity_curve, trade_log, + alpha/slippage/funding/fold columns.
5. **`funding_history`** -- historical funding rates untuk backtest.

**Kolom & tabel LEGACY** (dipertahankan untuk baris historis, TIDAK ditulis lagi — didokumentasikan di `store/postgres.py`): `decision_audit` (tabel), `sentiment_cache` (tabel), `signal_attribution` (tabel), `agent_decisions.ta_bias`, `agent_decisions.sentiment_score`, kolom `decision_arm` di `trades`/`agent_decisions`/`decision_audit` (NOT NULL + DEFAULT-nya di-drop supaya baris baru NULL, bukan nilai palsu).

### 7.9 Monitoring -- Prometheus, Edge Metrics, Attribution

#### `monitoring/metrics.py`

| Metric | Tipe | Label | Deskripsi |
|---|---|---|---|
| `agent_signals_total` | Counter | `action` | Total sinyal trade |
| `agent_risk_rejections_total` | Counter | `reason` | Total penolakan risk gate |
| `agent_daily_pnl_usdt` | Gauge | -- | PnL harian |
| `agent_equity_usdt` | Gauge | -- | Total equity |
| `agent_open_position` | Gauge | -- | 1 jika ada posisi |
| `agent_graph_latency_seconds` | Histogram | -- | Latensi graph |
| `agent_edge_expectancy_usdt` | Gauge | `run_mode` | Expectancy per trade (T7) |
| `agent_edge_profit_factor` | Gauge | `run_mode` | Profit factor |
| `agent_edge_win_rate` | Gauge | `run_mode` | Win rate |
| `agent_edge_avg_r` | Gauge | `run_mode` | Rata-rata R-multiple |
| `agent_edge_total_trades` | Gauge | `run_mode` | Jumlah trade tertutup |
| `agent_realized_vol_annual` | Gauge | -- | Realized vol annualised (1h closes) |
| `agent_var_95` | Gauge | -- | 95% parametric VaR (loss fraction per-1h) |

#### `monitoring/edge.py` -- Edge observability (T7)

`compute_edge_metrics(trades)` -- murni: `expectancy_usdt`, `profit_factor`, `win_rate`, `avg_r`, `sharpe`, `sortino`, `total_trades`, `statistically_meaningful` (false sampai >= 30 trade).

#### `monitoring/attribution.py` -- Trade slicing

| Fungsi | Deskripsi |
|---|---|
| `filter_recent(trades, now, days)` | Saring trades N hari terakhir (berdasarkan exit_time) |
| `attribution_by(trades, key)` | Group by kolom (mis. direction), hitung edge per group |
| `rank_buckets(attribution, metric)` | Sort groups by metric (default expectancy_usdt) |

### 7.10 Backtesting Engine

**Package:** `backtest/` -- replay historis melalui LangGraph yang **sama** dengan live. No look-ahead, slippage, funding, walk-forward OOS.

- **`runner.py`** -- fee 0.1%/sisi, slippage `apply_entry/exit_slippage`, funding debit per timestamp, fill di open bar BERIKUTNYA (no same-bar look-ahead).
- **`friction.py`** -- fungsi murni deterministik: slippage, funding, profit_factor, expectancy, alpha.
- **`walkforward.py`** (T2) -- expanding-window OOS folds, regime tagging (trending_up/down/chop).
- **`data_collector.py`** -- CLI OHLCV + funding history.

> Catatan: dengan `NullSignalSource`, backtest menghasilkan 0 trade — engine dipertahankan untuk memvalidasi detector stack berikutnya lewat jalur yang sama dengan live.

---

## 8. Operational Scripts

### Operational (dijalankan manual via docker exec)

| Script | Fungsi |
|---|---|
| `scripts/check_positions.py` | Balance, SL/TP Redis, posisi exchange, open orders |
| `scripts/protect_position.py` | Tulis record posisi ke Redis (aktifkan software stop manual) |
| `scripts/close_positions.py` | Market-close semua posisi + hapus record Redis |
| `scripts/preflight_resume.py` | Read-only sanity check sebelum resume agent pasca pause VM |

### Diagnosis & Riset (read-only, beku; hasil di `docs/` dan `scripts/*.json`)

| Script | Fungsi |
|---|---|
| `scripts/diagnose_pull_ledger.py` | Tarik trade ledger otoritatif dari exchange (task D1) |
| `scripts/diagnose_mae_mfe.py` | Diagnostik MAE/MFE per trade dari Postgres + REST publik (task D2) |
| `scripts/funding_feasibility.py` | Studi kelayakan strategi funding HYPEUSDT (kesimpulan: NO-GO) |
| `scripts/session_b_walkforward.py` | SESSION B: walk-forward backtest TA-only |
| `scripts/session_c_simulate.py` | SESSION C1: grid simulasi fix F2/F6/F7 pada 6-fold OOS |
| `scripts/session_c1b_simulate.py` | SESSION C1b: re-simulasi pre-registered 180d / 12-fold OOS |
| `scripts/session_c1b2_arm_comparison.py` | SESSION C1b.2: perbandingan arm ta_plus_llm vs ta_only |
| `scripts/session_option_a_simulate.py` | SESSION Option A: simulasi strategi maker-fill pre-registered (NO-GO) |
| `scripts/xander_parse_signals.py` | Xander Phase 0a: parser sinyal -> `docs/xander/signals_canonical.csv` |
| `scripts/xander_mine_recaps.py` | Xander Phase 0b: recap-claims + outcome-update miner |
| `scripts/xander_reconstruct_outcomes.py` | Xander Phase 0b: rekonstruksi outcome OHLCV + laporan GO/NO-GO (hasil: NO-GO) |

> Skrip `session_*` beku sebagai bukti evaluasi; beberapa masih meng-import modul yang sudah dihapus (mis. `ta_engine`) dan tidak bisa dijalankan ulang tanpa checkout commit lama — memang tidak dimaksudkan untuk dijalankan ulang.

---

## 9. API Endpoints

### Public

| Method | Path | Deskripsi |
|---|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/metrics` | Prometheus metrics |

### Protected (Bearer Token = `API_SECRET_KEY`)

| Method | Path | Deskripsi |
|---|---|---|
| `POST` | `/agent/halt` | Set kill switch |
| `POST` | `/agent/resume` | Hapus kill switch + reset loss streak |
| `GET` | `/agent/status` | Status (halted/running, symbol, open_position) |
| `GET` | `/agent/performance` | Edge metrics per run_mode + `statistically_meaningful` |
| `POST` | `/backtest/run` | Jalankan backtest (async, return `run_id`) |
| `GET` | `/backtest/results` | List 20 backtest terakhir |
| `GET` | `/backtest/{run_id}` | Detail hasil backtest |

(`POST /agent/macro-flag` dihapus — tidak ada konsumen pasca-cleanup.)

---

## 10. Testing

```bash
pytest              # semua test
pytest tests/risk tests/execution   # subset
```

| File | Apa yang di-test |
|---|---|
| `tests/agents/test_graph.py` | Null-source HOLD end-to-end + stub source melewati risk gate |
| `tests/api/test_endpoints.py` | Health, auth, halt, validasi API_SECRET_KEY produksi |
| `tests/backtest/test_runner.py` | BacktestDataSource windowing + funding_between |
| `tests/backtest/test_friction.py` | Slippage, funding, profit_factor, expectancy, alpha (T1) |
| `tests/backtest/test_walkforward.py` | Expanding-window OOS folds, regime tagging (T2) |
| `tests/engines/test_indicators.py` | EMA, true range/ATR Wilder, swing levels, NaN guard |
| `tests/monitoring/test_edge.py` | compute_edge_metrics, statistically_meaningful |
| `tests/monitoring/test_attribution.py` | filter_recent, attribution_by, rank_buckets |
| `tests/risk/test_risk_gate.py` | Semua jalur validasi (approve/reject/halt) |
| `tests/risk/test_volatility.py` | realized_vol, VaR |
| `tests/execution/test_sl_tp_manager.py` | Breach/exit-reason + record trade robustness |
| `tests/execution/test_orderbook.py` | Depth guard, cap_notional_to_depth |
| `tests/execution/test_burst_fill_guard.py` | Redis NX execution lock + cleanup placeholder posisi |
| `tests/test_paper_broker.py` | Paper fill, settle, funding |
| `tests/scripts/test_xander_*.py` | Parser/miner/rekonstruksi studi Xander Phase 0 |

---

## 11. Deployment

```bash
# Production
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

### Production Checklist

- [ ] Ganti `API_SECRET_KEY` dengan nilai kuat
- [ ] Set `EXCHANGE_TESTNET=false` + API key live **TANPA izin Withdraw**
- [ ] `.env.prod` terpisah (di `.gitignore`)
- [ ] Volume persistence untuk Redis & PostgreSQL
- [ ] Set `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`
- [ ] Alert Prometheus untuk drawdown
- [ ] Test kill switch sebelum live
- [ ] **Ingat:** dengan `NullSignalSource` agent tidak akan pernah trade — deployment live baru berarti setelah detector stack tervalidasi di-plug-in

---

## 12. Development Guide

### Menambahkan Signal Source Baru

1. Implement class dengan method `compute_signal(candles, state) -> TradeSignal | None` (lihat `engines/signal_source.py`).
2. **Deterministik & bebas side-effect** — tidak ada HTTP call, tidak ada state tersembunyi.
3. Pakai helper `engines/indicators.py` untuk EMA/ATR/swing levels.
4. Registrasi: `agents.nodes.set_signal_source(MySource())` di `main.py`.
5. **Validasi dulu**: backtest walk-forward OOS + paper trading melewati gate yang sama sebelum live. Pre-registration ala `TASK_REPO_CLEANUP.md`/`Task_xander_phase0.md` — tulis spec, jalankan sekali, terima hasil.

### Aturan Keamanan

1. **Signal source never touches executor** -- semua sinyal lewat `risk_gate.py`.
2. **API key TANPA Withdraw** -- jangan pernah centang Enable Withdrawals.
3. **Kill switch wajib** -- test sebelum live trading.
4. **Testnet dulu** -- jangan API key live saat development.
5. **Native SL/TP + software backup** -- pasang segera setelah posisi terbuka.
6. **Auto-safe leverage** -- likuidasi dijaga >= 2x jarak SL.
7. **Circuit breaker** -- HALT otomatis jika drawdown harian > threshold / loss streak.
8. **.env jangan di-commit** -- berisi API key nyata.

### Troubleshooting

| Masalah | Penyebab | Solusi |
|---|---|---|
| Agent tidak pernah trade | `NullSignalSource` (by design) | Normal — plug in detector stack tervalidasi |
| `-2019 Margin is insufficient` | set_leverage ditolak diam-diam | Ditangani `_apply_leverage` + size cap; cek log "Leverage aktif: Nx" |
| `-4120 STOP_ORDER_SWITCH_ALGO` | Conditional order via endpoint lama | Sudah pakai endpoint Algo baru `/fapi/v1/algoOrder` |
| Posisi langsung close setelah open | Candle stale -> entry/SL/TP melenceng | Stale-price guard + anchor SL/TP ke fill |
| `fetch_account_state failed` | API key salah / testnet down | Verifikasi `.env`, koneksi exchange |
| Redis/Postgres connection error | Container tidak running | `docker compose up -d redis postgres` |
| Tidak ada keputusan di log | < 210 candle / candle stale | Bootstrap ulang; cek feed WS |

---

> **Peringatan:** Sistem ini dirancang untuk akun mikro dengan manajemen risiko ketat. Trading cryptocurrency mengandung risiko tinggi. Selalu gunakan testnet untuk development dan mulai dengan modal yang Anda relakan untuk hilang ketika live trading.
