# Crypto Trading Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a complete autonomous crypto trading agent: data ingestion → TA + sentiment analysis → LangGraph orchestration → risk gate → order execution → monitoring, with backtesting mode.

**Architecture:** Modular monolith — one Python/FastAPI process with strict internal package boundaries. LangGraph runs the agent graph in-process. All subsystems communicate only through `AgentState` and well-defined function signatures. The same graph runs live (WebSocket data) and in backtest (PostgreSQL historical data) by swapping the injected `DataSource`.

**Tech Stack:** Python 3.12, FastAPI, LangGraph 0.2+, DSPy, LiteLLM, pandas-ta, ccxt.pro, python-binance, asyncpg, redis[asyncio], pydantic-settings, httpx, prometheus-client, pytest, pytest-asyncio

---

## File Map

```
crypto-agents/
├── config.py
├── main.py
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── docker-compose.override.yml
├── docker-compose.prod.yml
├── prometheus.yml
├── .env.example
├── ingestion/
│   ├── __init__.py
│   ├── types.py          # OHLCV, NewsItem, DataSource protocol
│   ├── ws_client.py      # Binance WebSocket → Redis
│   ├── news_poller.py    # CryptoPanic poller
│   └── live_source.py    # LiveDataSource implementation
├── llm/
│   ├── __init__.py
│   └── client.py         # LiteLLM wrapper
├── engines/
│   ├── __init__.py
│   ├── types.py          # TASignal, SentimentSignal
│   ├── ta_engine.py
│   └── sentiment_engine.py
├── agents/
│   ├── __init__.py
│   ├── state.py          # AgentState, TradeSignal, RiskDecision, AccountState
│   ├── nodes.py          # LangGraph node functions
│   └── graph.py          # Graph definition
├── risk/
│   ├── __init__.py
│   └── risk_gate.py      # validate()
├── execution/
│   ├── __init__.py
│   ├── order_executor.py
│   └── sl_tp_manager.py
├── store/
│   ├── __init__.py
│   ├── redis_client.py
│   └── postgres.py
├── api/
│   ├── __init__.py
│   ├── telegram.py
│   └── main.py
├── monitoring/
│   ├── __init__.py
│   └── metrics.py
├── backtest/
│   ├── __init__.py
│   ├── data_collector.py
│   ├── source.py         # BacktestDataSource
│   ├── runner.py
│   └── results.py
└── tests/
    ├── conftest.py
    ├── engines/
    │   ├── test_ta_engine.py
    │   └── test_sentiment_engine.py
    ├── risk/
    │   └── test_risk_gate.py
    ├── agents/
    │   └── test_graph.py
    ├── api/
    │   └── test_endpoints.py
    └── backtest/
        └── test_runner.py
```

---

## Phase 1: Foundation

### Task 1: Project Scaffold

**Files:**
- Create: `requirements.txt`
- Create: `Dockerfile`
- Create: `.env.example`
- Create: `docker-compose.yml`
- Create: `docker-compose.override.yml`
- Create: `docker-compose.prod.yml`
- Create: `prometheus.yml`

- [ ] **Step 1: Create requirements.txt**

```
fastapi==0.115.0
uvicorn[standard]==0.30.0
langgraph==0.2.28
dspy-ai==2.5.17
litellm==1.45.0
pandas==2.2.0
pandas-ta==0.3.14b
python-binance==1.0.19
ccxt==4.3.89
redis[asyncio]==5.0.8
asyncpg==0.29.0
pydantic-settings==2.5.0
httpx==0.27.0
prometheus-client==0.21.0
pytest==8.3.0
pytest-asyncio==0.24.0
```

- [ ] **Step 2: Create Dockerfile**

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- [ ] **Step 3: Create .env.example**

```
EXCHANGE=binance
EXCHANGE_TESTNET=true
EXCHANGE_API_KEY=your_key
EXCHANGE_API_SECRET=your_secret
TRADING_SYMBOL=BTCUSDT

LLM_MODEL=claude-sonnet-4-20250514
LLM_API_KEY=sk-ant-...
MIN_SIGNAL_CONFIDENCE=0.6

REDIS_URL=redis://redis:6379
DATABASE_URL=postgresql://trader:trader@postgres:5432/trading

TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=987654321

API_SECRET_KEY=change_me_in_prod
API_PORT=8000

NEWS_POLL_INTERVAL_SECONDS=300
CRYPTOPANIC_API_KEY=free
```

- [ ] **Step 4: Create docker-compose.yml**

```yaml
services:
  agent:
    build: .
    env_file: .env
    ports:
      - "${API_PORT:-8000}:8000"
    depends_on:
      - redis
      - postgres
    restart: always

  redis:
    image: redis:7-alpine
    volumes:
      - redis_data:/data
    restart: always

  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: trader
      POSTGRES_PASSWORD: trader
      POSTGRES_DB: trading
    volumes:
      - postgres_data:/var/lib/postgresql/data
    restart: always

  prometheus:
    image: prom/prometheus:v2.53.0
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml
    ports:
      - "9090:9090"
    restart: always

  grafana:
    image: grafana/grafana:11.0.0
    ports:
      - "3000:3000"
    volumes:
      - grafana_data:/var/lib/grafana
    restart: always

volumes:
  redis_data:
  postgres_data:
  grafana_data:
```

- [ ] **Step 5: Create docker-compose.override.yml**

```yaml
services:
  agent:
    volumes:
      - .:/app
    command: uvicorn api.main:app --host 0.0.0.0 --port 8000 --reload
    env_file: .env.local
```

- [ ] **Step 6: Create docker-compose.prod.yml**

```yaml
services:
  agent:
    env_file: .env.prod
    restart: always
```

- [ ] **Step 7: Create prometheus.yml**

```yaml
global:
  scrape_interval: 15s

scrape_configs:
  - job_name: trading_agent
    static_configs:
      - targets: ['agent:8000']
    metrics_path: /metrics
```

- [ ] **Step 8: Create all package directories and __init__.py files**

```bash
mkdir -p ingestion llm engines agents risk execution store api monitoring backtest
mkdir -p tests/engines tests/risk tests/agents tests/api tests/backtest
touch ingestion/__init__.py llm/__init__.py engines/__init__.py agents/__init__.py
touch risk/__init__.py execution/__init__.py store/__init__.py api/__init__.py
touch monitoring/__init__.py backtest/__init__.py tests/__init__.py
touch tests/engines/__init__.py tests/risk/__init__.py tests/agents/__init__.py
touch tests/api/__init__.py tests/backtest/__init__.py
```

- [ ] **Step 9: Commit**

```bash
git init
git add .
git commit -m "feat: project scaffold"
```

---

### Task 2: Config

**Files:**
- Create: `config.py`

- [ ] **Step 1: Create config.py**

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    exchange: str = "binance"
    exchange_testnet: bool = True
    exchange_api_key: str = ""
    exchange_api_secret: str = ""
    trading_symbol: str = "BTCUSDT"

    llm_model: str = "claude-sonnet-4-20250514"
    llm_api_key: str = ""
    min_signal_confidence: float = 0.6

    redis_url: str = "redis://localhost:6379"
    database_url: str = "postgresql://trader:trader@localhost:5432/trading"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    api_secret_key: str = "dev_secret"
    api_port: int = 8000

    news_poll_interval_seconds: int = 300
    cryptopanic_api_key: str = "free"


settings = Settings()
```

- [ ] **Step 2: Verify**

```bash
python -c "from config import settings; print(settings.trading_symbol)"
```

Expected: `BTCUSDT`

- [ ] **Step 3: Commit**

```bash
git add config.py
git commit -m "feat: pydantic-settings config"
```

---

### Task 3: Store (Redis + PostgreSQL)

**Files:**
- Create: `store/redis_client.py`
- Create: `store/postgres.py`

- [ ] **Step 1: Create store/redis_client.py**

```python
import redis.asyncio as aioredis
from config import settings

_client: aioredis.Redis | None = None


async def get_redis() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _client


async def close_redis() -> None:
    global _client
    if _client:
        await _client.aclose()
        _client = None
```

- [ ] **Step 2: Create store/postgres.py**

```python
import asyncpg
from config import settings

_pool: asyncpg.Pool | None = None

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS ohlcv (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    open_time TIMESTAMPTZ NOT NULL,
    open NUMERIC NOT NULL,
    high NUMERIC NOT NULL,
    low NUMERIC NOT NULL,
    close NUMERIC NOT NULL,
    volume NUMERIC NOT NULL,
    UNIQUE (symbol, timeframe, open_time)
);

CREATE TABLE IF NOT EXISTS trades (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    direction VARCHAR(10) NOT NULL,
    entry_price NUMERIC NOT NULL,
    exit_price NUMERIC,
    stop_loss NUMERIC NOT NULL,
    take_profit NUMERIC NOT NULL,
    position_size NUMERIC NOT NULL,
    pnl_usdt NUMERIC,
    pnl_pct NUMERIC,
    entry_time TIMESTAMPTZ NOT NULL,
    exit_time TIMESTAMPTZ,
    exit_reason VARCHAR(50),
    signal_confidence NUMERIC,
    risk_reason TEXT,
    run_mode VARCHAR(20) NOT NULL DEFAULT 'live'
);

CREATE TABLE IF NOT EXISTS agent_decisions (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    ta_bias VARCHAR(20),
    sentiment_score NUMERIC,
    trade_action VARCHAR(20),
    signal_confidence NUMERIC,
    risk_decision VARCHAR(20),
    risk_reason TEXT,
    run_mode VARCHAR(20) NOT NULL DEFAULT 'live'
);

CREATE TABLE IF NOT EXISTS backtest_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    symbol VARCHAR(20) NOT NULL,
    timeframe VARCHAR(10) NOT NULL,
    start_date TIMESTAMPTZ NOT NULL,
    end_date TIMESTAMPTZ NOT NULL,
    total_return_pct NUMERIC,
    win_rate NUMERIC,
    max_drawdown_pct NUMERIC,
    sharpe_ratio NUMERIC,
    total_fees_usdt NUMERIC,
    total_trades INTEGER,
    equity_curve JSONB,
    trade_log JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(settings.database_url)
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


async def create_tables() -> None:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(CREATE_TABLES_SQL)
```

- [ ] **Step 3: Commit**

```bash
git add store/redis_client.py store/postgres.py
git commit -m "feat: redis and postgres clients with schema"
```

---

## Phase 2: Data Layer

### Task 4: Ingestion Types & DataSource Protocol

**Files:**
- Create: `ingestion/types.py`
- Create: `tests/conftest.py`

- [ ] **Step 1: Create ingestion/types.py**

```python
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass
class OHLCV:
    symbol: str
    timeframe: str
    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class NewsItem:
    id: str
    title: str
    url: str
    published_at: datetime
    currencies: list[str] = field(default_factory=list)


@runtime_checkable
class DataSource(Protocol):
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]: ...
    async def get_news(self, symbol: str) -> list[NewsItem]: ...
```

- [ ] **Step 2: Create tests/conftest.py**

```python
from datetime import datetime, timezone
from ingestion.types import OHLCV


def make_candles(n: int, close_price: float = 50000.0, symbol: str = "BTCUSDT") -> list[OHLCV]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        OHLCV(
            symbol=symbol,
            timeframe="1h",
            open_time=base.replace(hour=i % 24),
            open=close_price - 100,
            high=close_price + 200,
            low=close_price - 300,
            close=close_price,
            volume=10.0,
        )
        for i in range(n)
    ]
```

- [ ] **Step 3: Commit**

```bash
git add ingestion/types.py tests/conftest.py
git commit -m "feat: ingestion types and DataSource protocol"
```

---

### Task 5: Binance WebSocket Client

**Files:**
- Create: `ingestion/ws_client.py`

- [ ] **Step 1: Create ingestion/ws_client.py**

```python
import asyncio
import json
from datetime import datetime, timezone

from binance import AsyncClient, BinanceSocketManager

from ingestion.types import OHLCV
from store.redis_client import get_redis

OHLCV_WINDOW = 500


async def _store_candle(candle: OHLCV) -> None:
    redis = await get_redis()
    key = f"ohlcv:{candle.symbol}:{candle.timeframe}"
    payload = json.dumps({
        "symbol": candle.symbol,
        "timeframe": candle.timeframe,
        "open_time": candle.open_time.isoformat(),
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
    })
    await redis.rpush(key, payload)
    await redis.ltrim(key, -OHLCV_WINDOW, -1)


def _parse_kline(msg: dict) -> OHLCV | None:
    k = msg.get("k", {})
    if not k.get("x"):  # only process closed candles
        return None
    return OHLCV(
        symbol=k["s"],
        timeframe=k["i"],
        open_time=datetime.fromtimestamp(k["t"] / 1000, tz=timezone.utc),
        open=float(k["o"]),
        high=float(k["h"]),
        low=float(k["l"]),
        close=float(k["c"]),
        volume=float(k["v"]),
    )


async def run_ws_client(symbol: str, testnet: bool = True) -> None:
    client = await AsyncClient.create(tld="com", testnet=testnet)
    bm = BinanceSocketManager(client)
    symbol_lower = symbol.lower()

    streams = [f"{symbol_lower}@kline_1m", f"{symbol_lower}@kline_1h"]
    async with bm.multiplex_socket(streams) as stream:
        while True:
            msg = await stream.recv()
            data = msg.get("data", {})
            candle = _parse_kline(data)
            if candle:
                await _store_candle(candle)

    await client.close_connection()
```

- [ ] **Step 2: Commit**

```bash
git add ingestion/ws_client.py
git commit -m "feat: binance websocket client"
```

---

### Task 6: News Poller & LiveDataSource

**Files:**
- Create: `ingestion/news_poller.py`
- Create: `ingestion/live_source.py`

- [ ] **Step 1: Create ingestion/news_poller.py**

```python
import asyncio
import json
from datetime import datetime, timezone

import httpx

from config import settings
from ingestion.types import NewsItem
from store.redis_client import get_redis

CRYPTOPANIC_URL = "https://cryptopanic.com/api/v1/posts/"
DEDUP_TTL = 86400


async def _fetch_news(symbol: str) -> list[NewsItem]:
    currency = symbol.replace("USDT", "").replace("BUSD", "")
    params = {"auth_token": settings.cryptopanic_api_key, "currencies": currency, "kind": "news"}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(CRYPTOPANIC_URL, params=params)
        resp.raise_for_status()
    items = []
    for post in resp.json().get("results", []):
        currencies = [c["code"] for c in post.get("currencies", [])]
        items.append(NewsItem(
            id=str(post["id"]),
            title=post["title"],
            url=post["url"],
            published_at=datetime.fromisoformat(post["published_at"].replace("Z", "+00:00")),
            currencies=currencies,
        ))
    return items


async def poll_news(symbol: str, queue: asyncio.Queue) -> None:
    redis = await get_redis()
    while True:
        try:
            items = await _fetch_news(symbol)
            for item in items:
                dedup_key = f"news:seen:{item.id}"
                if not await redis.exists(dedup_key):
                    await redis.setex(dedup_key, DEDUP_TTL, "1")
                    await queue.put(item)
        except Exception:
            pass  # transient errors are non-fatal
        await asyncio.sleep(settings.news_poll_interval_seconds)
```

- [ ] **Step 2: Create ingestion/live_source.py**

```python
import json
from datetime import datetime

from ingestion.types import OHLCV, NewsItem
from store.redis_client import get_redis


class LiveDataSource:
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]:
        redis = await get_redis()
        key = f"ohlcv:{symbol}:{timeframe}"
        raw = await redis.lrange(key, -limit, -1)
        candles = []
        for r in raw:
            d = json.loads(r)
            candles.append(OHLCV(
                symbol=d["symbol"],
                timeframe=d["timeframe"],
                open_time=datetime.fromisoformat(d["open_time"]),
                open=float(d["open"]),
                high=float(d["high"]),
                low=float(d["low"]),
                close=float(d["close"]),
                volume=float(d["volume"]),
            ))
        return candles

    async def get_news(self, symbol: str) -> list[NewsItem]:
        redis = await get_redis()
        key = f"news:queue:{symbol}"
        raw = await redis.lrange(key, 0, 19)
        items = []
        for r in raw:
            d = json.loads(r)
            items.append(NewsItem(
                id=d["id"], title=d["title"], url=d["url"],
                published_at=datetime.fromisoformat(d["published_at"]),
                currencies=d.get("currencies", []),
            ))
        return items
```

- [ ] **Step 3: Commit**

```bash
git add ingestion/news_poller.py ingestion/live_source.py
git commit -m "feat: news poller and live data source"
```

---

## Phase 3: LLM & Engines

### Task 7: LLM Abstraction

**Files:**
- Create: `llm/client.py`

- [ ] **Step 1: Create llm/client.py**

```python
import dataclasses
import json
from typing import TypeVar, Type

import litellm
from config import settings

T = TypeVar("T")


async def complete(prompt: str, response_format: Type[T]) -> T:
    """Call the configured LLM; parse JSON response into response_format dataclass."""
    schema_fields = {f.name: str(f.type) for f in dataclasses.fields(response_format)}
    full_prompt = (
        f"{prompt}\n\n"
        f"Respond with ONLY a JSON object matching this schema: {json.dumps(schema_fields)}"
    )
    response = await litellm.acompletion(
        model=settings.llm_model,
        messages=[{"role": "user", "content": full_prompt}],
        api_key=settings.llm_api_key,
    )
    text = response.choices[0].message.content.strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text.strip())
    return response_format(**{k: data[k] for k in schema_fields})
```

- [ ] **Step 2: Commit**

```bash
git add llm/client.py
git commit -m "feat: litellm abstraction layer"
```

---

### Task 8: Engine Types & Agent State

**Files:**
- Create: `engines/types.py`
- Create: `agents/state.py`

- [ ] **Step 1: Create engines/types.py**

```python
from dataclasses import dataclass
from enum import Enum


class Bias(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


@dataclass
class TASignal:
    bias: Bias
    entry: float
    stop_loss: float
    take_profit: float
    support: float
    resistance: float
    ema9: float
    ema21: float
    ema200: float


@dataclass
class SentimentSignal:
    score: float  # -1.0 to 1.0
    item_count: int
```

- [ ] **Step 2: Create agents/state.py**

```python
from __future__ import annotations
from dataclasses import dataclass, field
from engines.types import TASignal, SentimentSignal
from ingestion.types import OHLCV, NewsItem


@dataclass
class TradeSignal:
    action: str  # "LONG" | "SHORT" | "HOLD"
    entry: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0
    reasoning: str = ""


class RiskDecisionStatus:
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    HALT = "HALT"


@dataclass
class RiskDecision:
    status: str
    reason: str
    position_size: float = 0.0

    @classmethod
    def approve(cls, position_size: float) -> RiskDecision:
        return cls(status=RiskDecisionStatus.APPROVE, reason="", position_size=position_size)

    @classmethod
    def reject(cls, reason: str) -> RiskDecision:
        return cls(status=RiskDecisionStatus.REJECT, reason=reason)

    @classmethod
    def halt(cls, reason: str) -> RiskDecision:
        return cls(status=RiskDecisionStatus.HALT, reason=reason)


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
    candles_1m: list[OHLCV] = field(default_factory=list)
    candles_1h: list[OHLCV] = field(default_factory=list)
    news: list[NewsItem] = field(default_factory=list)
    ta_signal: TASignal | None = None
    sentiment_signal: SentimentSignal | None = None
    trade_signal: TradeSignal | None = None
    risk_decision: RiskDecision | None = None
    account: AccountState | None = None
    macro_flag: str = "NORMAL"   # "NORMAL" | "HIGH_RISK"
    run_mode: str = "live"        # "live" | "backtest"
```

- [ ] **Step 3: Commit**

```bash
git add engines/types.py agents/state.py
git commit -m "feat: engine types and agent state"
```

---

### Task 9: TA Engine (TDD)

**Files:**
- Create: `engines/ta_engine.py`
- Create: `tests/engines/test_ta_engine.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/engines/test_ta_engine.py
import pytest
from datetime import datetime, timezone
from ingestion.types import OHLCV
from engines.types import Bias
from engines.ta_engine import compute_ta_signal


def _candles(prices: list[float]) -> list[OHLCV]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24), p - 10, p + 10, p - 20, p, 1.0)
        for i, p in enumerate(prices)
    ]


def test_bullish_when_price_above_all_emas():
    prices = [40000 + i * 60 for i in range(250)]
    assert compute_ta_signal(_candles(prices)).bias == Bias.BULLISH


def test_bearish_when_price_below_all_emas():
    prices = [55000 - i * 60 for i in range(250)]
    assert compute_ta_signal(_candles(prices)).bias == Bias.BEARISH


def test_requires_minimum_candles():
    with pytest.raises(ValueError, match="at least 210"):
        compute_ta_signal(_candles([50000] * 10))


def test_risk_reward_at_least_two():
    prices = [40000 + i * 60 for i in range(250)]
    sig = compute_ta_signal(_candles(prices))
    if sig.action != "HOLD":
        reward = abs(sig.take_profit - sig.entry)
        risk = abs(sig.stop_loss - sig.entry)
        assert reward >= risk * 2
```

- [ ] **Step 2: Run to confirm FAIL**

```bash
pytest tests/engines/test_ta_engine.py -v
```

Expected: `ImportError`

- [ ] **Step 3: Implement engines/ta_engine.py**

```python
import pandas as pd
import pandas_ta as ta

from engines.types import Bias, TASignal
from ingestion.types import OHLCV


def _find_support_resistance(df: pd.DataFrame, window: int = 20) -> tuple[float, float]:
    highs = df["high"].rolling(window, center=True).max()
    lows = df["low"].rolling(window, center=True).min()
    price = df["close"].iloc[-1]
    resistances = sorted([h for h in highs.dropna() if h > price])
    supports = sorted([l for l in lows.dropna() if l < price], reverse=True)
    return (
        supports[0] if supports else price * 0.98,
        resistances[0] if resistances else price * 1.02,
    )


def compute_ta_signal(candles: list[OHLCV]) -> TASignal:
    if len(candles) < 210:
        raise ValueError("compute_ta_signal requires at least 210 candles for EMA-200")

    df = pd.DataFrame([
        {"open": c.open, "high": c.high, "low": c.low, "close": c.close, "volume": c.volume}
        for c in candles
    ])
    df["ema9"] = ta.ema(df["close"], length=9)
    df["ema21"] = ta.ema(df["close"], length=21)
    df["ema200"] = ta.ema(df["close"], length=200)

    row = df.iloc[-1]
    price = row["close"]
    ema9, ema21, ema200 = float(row["ema9"]), float(row["ema21"]), float(row["ema200"])
    support, resistance = _find_support_resistance(df)

    near_support = (price - support) / price < 0.02
    near_resistance = (resistance - price) / price < 0.02

    if price > ema200 and ema9 > ema21 and near_support:
        bias = Bias.BULLISH
        entry, stop_loss = price, support * 0.995
        take_profit = entry + abs(entry - stop_loss) * 2.1
    elif price < ema200 and ema9 < ema21 and near_resistance:
        bias = Bias.BEARISH
        entry, stop_loss = price, resistance * 1.005
        take_profit = entry - abs(stop_loss - entry) * 2.1
    else:
        bias = Bias.NEUTRAL
        entry, stop_loss, take_profit = price, support * 0.995, resistance * 1.005

    return TASignal(
        bias=bias, entry=entry, stop_loss=stop_loss, take_profit=take_profit,
        support=support, resistance=resistance, ema9=ema9, ema21=ema21, ema200=ema200,
    )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/engines/test_ta_engine.py -v
```

Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add engines/ta_engine.py tests/engines/test_ta_engine.py
git commit -m "feat: TA engine with EMA and S/R detection"
```

---

### Task 10: Sentiment Engine (TDD)

**Files:**
- Create: `engines/sentiment_engine.py`
- Create: `tests/engines/test_sentiment_engine.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/engines/test_sentiment_engine.py
import pytest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from ingestion.types import NewsItem
from engines.sentiment_engine import compute_sentiment_signal, _LLMScore


def _news(n: int) -> list[NewsItem]:
    return [
        NewsItem(id=str(i), title=f"News {i}", url="http://x.com",
                 published_at=datetime.now(timezone.utc))
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_empty_news_returns_neutral():
    sig = await compute_sentiment_signal([], "NORMAL")
    assert sig.score == 0.0 and sig.item_count == 0


@pytest.mark.asyncio
async def test_high_risk_flag_overrides_to_neutral():
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.return_value = _LLMScore(score=0.9, relevance=1.0)
        sig = await compute_sentiment_signal(_news(3), "HIGH_RISK")
    assert sig.score == 0.0


@pytest.mark.asyncio
async def test_aggregates_weighted_by_relevance():
    with patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock:
        mock.side_effect = [
            _LLMScore(score=1.0, relevance=1.0),
            _LLMScore(score=-1.0, relevance=0.0),
        ]
        sig = await compute_sentiment_signal(_news(2), "NORMAL")
    assert sig.score == pytest.approx(1.0)
```

- [ ] **Step 2: Run to confirm FAIL**

```bash
pytest tests/engines/test_sentiment_engine.py -v
```

Expected: `ImportError`

- [ ] **Step 3: Implement engines/sentiment_engine.py**

```python
import asyncio
from dataclasses import dataclass

from engines.types import SentimentSignal
from ingestion.types import NewsItem
from llm.client import complete

HIGH_RISK_THRESHOLD = -0.7
NORMAL_THRESHOLD = -0.3
MAX_NEWS_ITEMS = 20


@dataclass
class _LLMScore:
    score: float      # -1.0 to 1.0
    relevance: float  # 0.0 to 1.0


async def _score_item(item: NewsItem) -> _LLMScore:
    prompt = (
        f"Score this crypto news headline.\n"
        f"Headline: {item.title}\n"
        f"score: float -1.0 (very bearish) to 1.0 (very bullish)\n"
        f"relevance: float 0.0 (irrelevant) to 1.0 (highly relevant to price)"
    )
    return await complete(prompt, _LLMScore)


async def compute_sentiment_signal(news: list[NewsItem], macro_flag: str) -> SentimentSignal:
    if not news:
        return SentimentSignal(score=0.0, item_count=0)
    if macro_flag == "HIGH_RISK":
        return SentimentSignal(score=0.0, item_count=len(news))

    items = news[:MAX_NEWS_ITEMS]
    scores = await asyncio.gather(*[_score_item(i) for i in items])
    total_weight = sum(s.relevance for s in scores)
    if total_weight == 0:
        return SentimentSignal(score=0.0, item_count=len(items))
    weighted = sum(s.score * s.relevance for s in scores) / total_weight
    return SentimentSignal(score=weighted, item_count=len(items))


def update_macro_flag(current_flag: str, sentiment_score: float) -> str:
    if sentiment_score < HIGH_RISK_THRESHOLD:
        return "HIGH_RISK"
    if sentiment_score > NORMAL_THRESHOLD:
        return "NORMAL"
    return current_flag
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/engines/test_sentiment_engine.py -v
```

Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add engines/sentiment_engine.py tests/engines/test_sentiment_engine.py
git commit -m "feat: sentiment engine with LLM scoring and macro flag"
```

---

## Phase 4: Agent Graph

### Task 11: Risk Gate (TDD)

**Files:**
- Create: `risk/risk_gate.py`
- Create: `tests/risk/test_risk_gate.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/risk/test_risk_gate.py
import pytest
from agents.state import AccountState, TradeSignal, RiskDecisionStatus
from risk.risk_gate import validate


def _account(**kw) -> AccountState:
    d = dict(total_equity_usdt=1000.0, available_balance_usdt=900.0,
              daily_pnl_pct=0.0, open_positions=0, exchange_min_notional=5.0)
    return AccountState(**{**d, **kw})


def _signal(**kw) -> TradeSignal:
    d = dict(action="LONG", entry=50000.0, stop_loss=49000.0, take_profit=52100.0, confidence=0.8)
    return TradeSignal(**{**d, **kw})


def test_approve_valid_long():
    d = validate(_signal(), _account())
    assert d.status == RiskDecisionStatus.APPROVE
    assert d.position_size == pytest.approx(1000 * 0.01 / 1000)


def test_reject_insufficient_rr():
    d = validate(_signal(take_profit=51500.0), _account())
    assert d.status == RiskDecisionStatus.REJECT
    assert "R:R" in d.reason


def test_reject_missing_stop_loss():
    d = validate(_signal(stop_loss=0.0), _account())
    assert d.status == RiskDecisionStatus.REJECT


def test_reject_position_already_open():
    d = validate(_signal(), _account(open_positions=1))
    assert d.status == RiskDecisionStatus.REJECT
    assert "position_already_open" in d.reason


def test_halt_on_daily_drawdown():
    d = validate(_signal(), _account(daily_pnl_pct=-0.06))
    assert d.status == RiskDecisionStatus.HALT


def test_hold_action_is_rejected():
    d = validate(_signal(action="HOLD"), _account())
    assert d.status == RiskDecisionStatus.REJECT
    assert "hold" in d.reason.lower()
```

- [ ] **Step 2: Run to confirm FAIL**

```bash
pytest tests/risk/test_risk_gate.py -v
```

Expected: `ImportError`

- [ ] **Step 3: Implement risk/risk_gate.py**

```python
from agents.state import AccountState, TradeSignal, RiskDecision

MAX_RISK_PER_TRADE = 0.01
MIN_RISK_REWARD = 2.0
MAX_DAILY_DRAWDOWN = 0.05
MIN_NOTIONAL_BUFFER = 1.20
MAX_OPEN_POSITIONS = 1


def validate(signal: TradeSignal, account: AccountState) -> RiskDecision:
    if signal.action == "HOLD":
        return RiskDecision.reject("hold signal — no trade")

    if account.daily_pnl_pct <= -MAX_DAILY_DRAWDOWN:
        return RiskDecision.halt(f"Daily drawdown limit: {account.daily_pnl_pct:.1%}")

    if account.open_positions >= MAX_OPEN_POSITIONS:
        return RiskDecision.reject("position_already_open")

    if signal.stop_loss == 0.0:
        return RiskDecision.reject("stop_loss not defined")

    stop_distance = abs(signal.entry - signal.stop_loss)
    if stop_distance == 0:
        return RiskDecision.reject("stop_loss equals entry")

    reward = abs(signal.take_profit - signal.entry)
    rr = reward / stop_distance
    if rr < MIN_RISK_REWARD:
        return RiskDecision.reject(f"R:R {rr:.2f} below minimum {MIN_RISK_REWARD}")

    equity = account.total_equity_usdt
    position_size = (equity * MAX_RISK_PER_TRADE) / stop_distance
    notional = position_size * signal.entry
    min_notional = account.exchange_min_notional * MIN_NOTIONAL_BUFFER
    if notional < min_notional:
        return RiskDecision.reject(f"Notional {notional:.2f} below min {min_notional:.2f}")

    fee_estimate = notional * 0.002
    if fee_estimate > equity * 0.005:
        return RiskDecision.reject("Fee exceeds 0.5% of equity")

    return RiskDecision.approve(position_size=position_size)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/risk/test_risk_gate.py -v
```

Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add risk/risk_gate.py tests/risk/test_risk_gate.py
git commit -m "feat: risk gate with all validation rules"
```

---

### Task 12: LangGraph Nodes & Graph

**Files:**
- Create: `agents/nodes.py`
- Create: `agents/graph.py`
- Create: `tests/agents/test_graph.py`

- [ ] **Step 1: Create agents/nodes.py**

```python
import dataclasses
from datetime import datetime, timezone

from agents.state import AgentState, TradeSignal, RiskDecision, RiskDecisionStatus
from engines.sentiment_engine import compute_sentiment_signal, update_macro_flag
from engines.ta_engine import compute_ta_signal
from risk.risk_gate import validate
from store.postgres import get_pool
from config import settings


async def ta_node(state: AgentState) -> AgentState:
    if len(state.candles_1h) >= 210:
        state.ta_signal = compute_ta_signal(state.candles_1h)
    return state


async def sentiment_node(state: AgentState) -> AgentState:
    state.sentiment_signal = await compute_sentiment_signal(state.news, state.macro_flag)
    state.macro_flag = update_macro_flag(state.macro_flag, state.sentiment_signal.score)
    return state


async def reasoning_node(state: AgentState) -> AgentState:
    from llm.client import complete

    if not state.ta_signal or not state.sentiment_signal:
        state.trade_signal = TradeSignal(action="HOLD", reasoning="insufficient data")
        return state

    @dataclasses.dataclass
    class _Output:
        action: str
        entry: float
        stop_loss: float
        take_profit: float
        confidence: float
        reasoning: str

    prompt = (
        f"You are a crypto trading reasoning engine. Produce a trade decision.\n"
        f"TA bias: {state.ta_signal.bias.value}\n"
        f"TA entry={state.ta_signal.entry:.2f}, SL={state.ta_signal.stop_loss:.2f}, TP={state.ta_signal.take_profit:.2f}\n"
        f"Sentiment score: {state.sentiment_signal.score:.2f} ({state.sentiment_signal.item_count} items)\n"
        f"Macro flag: {state.macro_flag}\n"
        f"action must be LONG, SHORT, or HOLD. confidence is 0.0-1.0.\n"
        f"If HOLD, set entry/stop_loss/take_profit to 0."
    )

    result = await complete(prompt, _Output)
    state.trade_signal = TradeSignal(
        action=result.action,
        entry=result.entry,
        stop_loss=result.stop_loss,
        take_profit=result.take_profit,
        confidence=result.confidence,
        reasoning=result.reasoning,
    )

    if state.trade_signal.confidence < settings.min_signal_confidence:
        state.trade_signal.action = "HOLD"
        state.trade_signal.reasoning += " [confidence below threshold]"

    return state


async def risk_gate_node(state: AgentState) -> AgentState:
    if not state.trade_signal or not state.account:
        state.risk_decision = RiskDecision.reject("missing signal or account")
        return state
    state.risk_decision = validate(state.trade_signal, state.account)
    return state


async def log_node(state: AgentState) -> AgentState:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_decisions
               (symbol, timestamp, ta_bias, sentiment_score, trade_action,
                signal_confidence, risk_decision, risk_reason, run_mode)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
            state.symbol,
            datetime.now(timezone.utc),
            state.ta_signal.bias.value if state.ta_signal else None,
            state.sentiment_signal.score if state.sentiment_signal else None,
            state.trade_signal.action if state.trade_signal else None,
            state.trade_signal.confidence if state.trade_signal else None,
            state.risk_decision.status if state.risk_decision else None,
            state.risk_decision.reason if state.risk_decision else None,
            state.run_mode,
        )
    return state


async def state_store_node(state: AgentState) -> AgentState:
    return state
```

- [ ] **Step 2: Create agents/graph.py**

```python
from langgraph.graph import StateGraph, END

from agents.state import AgentState, RiskDecisionStatus
from agents.nodes import (
    ta_node, sentiment_node, reasoning_node,
    risk_gate_node, log_node, state_store_node,
)


def _route_risk(state: AgentState) -> str:
    if state.risk_decision and state.risk_decision.status == RiskDecisionStatus.APPROVE:
        return "executor"
    return "log"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("ta", ta_node)
    g.add_node("sentiment", sentiment_node)
    g.add_node("reasoning", reasoning_node)
    g.add_node("risk_gate", risk_gate_node)
    g.add_node("log", log_node)
    g.add_node("state_store", state_store_node)

    g.set_entry_point("ta")
    g.add_edge("ta", "reasoning")
    g.add_edge("sentiment", "reasoning")
    g.add_edge("reasoning", "risk_gate")
    # executor node is wired in main.py; for graph-only runs, route to log
    g.add_conditional_edges("risk_gate", _route_risk, {"executor": "log", "log": "log"})
    g.add_edge("log", END)
    g.add_edge("state_store", END)
    return g.compile()
```

- [ ] **Step 3: Write graph integration test**

```python
# tests/agents/test_graph.py
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from datetime import datetime, timezone
from agents.state import AgentState, AccountState
from ingestion.types import OHLCV


def _state() -> AgentState:
    price = 50000.0
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    candles = [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24),
              price - 10, price + 10, price - 20, price, 1.0)
        for i in range(250)
    ]
    return AgentState(
        symbol="BTCUSDT",
        candles_1h=candles,
        account=AccountState(1000.0, 900.0, 0.0, 0, 5.0),
        run_mode="backtest",
    )


@pytest.mark.asyncio
async def test_graph_runs_to_completion():
    from agents.graph import build_graph
    from engines.sentiment_engine import _LLMScore

    graph = build_graph()
    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock()

    with patch("agents.nodes.get_pool") as mock_pool, \
         patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock_sent, \
         patch("agents.nodes.complete", new_callable=AsyncMock) as mock_reason:

        mock_pool.return_value.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_pool.return_value.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
        mock_sent.return_value = _LLMScore(score=0.0, relevance=0.0)
        mock_reason.return_value = MagicMock(
            action="HOLD", entry=0.0, stop_loss=0.0, take_profit=0.0,
            confidence=0.3, reasoning="test hold"
        )

        result = await graph.ainvoke(_state())

    assert result is not None
    assert result.trade_signal is not None
    assert result.trade_signal.action == "HOLD"
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/agents/test_graph.py -v
```

Expected: 1 passed

- [ ] **Step 5: Commit**

```bash
git add agents/nodes.py agents/graph.py tests/agents/test_graph.py
git commit -m "feat: langgraph nodes and graph"
```

---

## Phase 5: Execution

### Task 13: Order Executor & SL/TP Manager

**Files:**
- Create: `execution/order_executor.py`
- Create: `execution/sl_tp_manager.py`

- [ ] **Step 1: Create execution/order_executor.py**

```python
import asyncio
import ccxt.pro as ccxtpro

from agents.state import TradeSignal, AccountState
from config import settings
from store.redis_client import get_redis

KILL_SWITCH_KEY = "agent:kill_switch"
MAX_RETRIES = 3

_exchange: ccxtpro.Exchange | None = None


async def get_exchange() -> ccxtpro.Exchange:
    global _exchange
    if _exchange is None:
        exchange_class = getattr(ccxtpro, settings.exchange)
        _exchange = exchange_class({"apiKey": settings.exchange_api_key,
                                    "secret": settings.exchange_api_secret,
                                    "enableRateLimit": True})
        if settings.exchange_testnet:
            _exchange.set_sandbox_mode(True)
    return _exchange


async def is_halted() -> bool:
    redis = await get_redis()
    return bool(await redis.exists(KILL_SWITCH_KEY))


async def execute_order(signal: TradeSignal, position_size: float) -> dict | None:
    if await is_halted():
        return None
    exchange = await get_exchange()
    side = "buy" if signal.action == "LONG" else "sell"
    for attempt in range(MAX_RETRIES):
        try:
            order = await exchange.create_market_order(settings.trading_symbol, side, position_size)
            for _ in range(10):
                status = await exchange.fetch_order(order["id"], settings.trading_symbol)
                if status["status"] == "closed":
                    return status
                await asyncio.sleep(1)
        except Exception:
            if attempt == MAX_RETRIES - 1:
                raise
            await asyncio.sleep(2 ** attempt)
    return None


async def fetch_account_state() -> AccountState:
    exchange = await get_exchange()
    balance = await exchange.fetch_balance()
    usdt = balance["USDT"]
    return AccountState(
        total_equity_usdt=float(usdt.get("total", 0)),
        available_balance_usdt=float(usdt.get("free", 0)),
        daily_pnl_pct=0.0,
        open_positions=0,
        exchange_min_notional=5.0,
    )
```

- [ ] **Step 2: Create execution/sl_tp_manager.py**

```python
import asyncio
import json
from datetime import datetime, timezone

from agents.state import TradeSignal
from config import settings
from execution.order_executor import get_exchange
from store.postgres import get_pool
from store.redis_client import get_redis

POSITION_KEY_PREFIX = "position"
POLL_INTERVAL = 30


async def attach_oco(signal: TradeSignal, filled_size: float, entry_price: float) -> None:
    redis = await get_redis()
    pos_data = json.dumps({
        "symbol": settings.trading_symbol,
        "action": signal.action,
        "entry": entry_price,
        "stop_loss": signal.stop_loss,
        "take_profit": signal.take_profit,
        "size": filled_size,
        "entry_time": datetime.now(timezone.utc).isoformat(),
    })
    await redis.set(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}", pos_data)

    exchange = await get_exchange()
    side = "sell" if signal.action == "LONG" else "buy"
    await exchange.create_order(
        settings.trading_symbol, "oco", side, filled_size, signal.take_profit,
        {"stopPrice": signal.stop_loss, "stopLimitPrice": signal.stop_loss * 0.999},
    )


async def monitor_position(on_close_callback) -> None:
    redis = await get_redis()
    while True:
        raw = await redis.get(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
        if raw:
            pos = json.loads(raw)
            exchange = await get_exchange()
            try:
                open_orders = await exchange.fetch_open_orders(settings.trading_symbol)
                if not open_orders:
                    ticker = await exchange.fetch_ticker(settings.trading_symbol)
                    exit_price = ticker["last"]
                    await _record_closed_trade(pos, exit_price)
                    await redis.delete(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
                    await on_close_callback(pos, exit_price)
            except Exception:
                pass
        await asyncio.sleep(POLL_INTERVAL)


async def _record_closed_trade(pos: dict, exit_price: float) -> None:
    entry, size = pos["entry"], pos["size"]
    pnl = (exit_price - entry) * size if pos["action"] == "LONG" else (entry - exit_price) * size
    pnl_pct = pnl / (entry * size)
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO trades
               (symbol, direction, entry_price, exit_price, stop_loss, take_profit,
                position_size, pnl_usdt, pnl_pct, entry_time, exit_time, run_mode)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
            settings.trading_symbol, pos["action"],
            entry, exit_price, pos["stop_loss"], pos["take_profit"],
            size, pnl, pnl_pct,
            datetime.fromisoformat(pos["entry_time"]),
            datetime.now(timezone.utc), "live",
        )
```

- [ ] **Step 3: Commit**

```bash
git add execution/order_executor.py execution/sl_tp_manager.py
git commit -m "feat: order executor and sl/tp manager"
```

---

## Phase 6: API & Notifications

### Task 14: Telegram & FastAPI

**Files:**
- Create: `api/telegram.py`
- Create: `api/main.py`
- Create: `tests/api/test_endpoints.py`

- [ ] **Step 1: Create api/telegram.py**

```python
import httpx
from config import settings

_BASE = f"https://api.telegram.org/bot{settings.telegram_bot_token}"


async def send(text: str) -> None:
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return
    async with httpx.AsyncClient(timeout=5) as client:
        await client.post(f"{_BASE}/sendMessage",
                          json={"chat_id": settings.telegram_chat_id, "text": text, "parse_mode": "HTML"})


async def notify_trade_opened(symbol: str, action: str, entry: float, sl: float, tp: float, size: float) -> None:
    await send(f"<b>Trade Opened</b>\n{symbol} {action}\nEntry: {entry:.2f} | SL: {sl:.2f} | TP: {tp:.2f}\nSize: {size:.6f}")


async def notify_trade_closed(symbol: str, exit_price: float, pnl_usdt: float, pnl_pct: float) -> None:
    sign = "+" if pnl_usdt >= 0 else ""
    await send(f"<b>Trade Closed</b>\n{symbol} @ {exit_price:.2f}\nPnL: {sign}{pnl_usdt:.4f} USDT ({sign}{pnl_pct:.2%})")


async def notify_halt(reason: str) -> None:
    await send(f"<b>Agent HALTED</b>\n{reason}")


async def notify_risk_reject(reason: str) -> None:
    await send(f"<b>Risk Reject</b>: {reason}")


async def notify_restart() -> None:
    await send("<b>Agent restarted</b>")


async def notify_backtest_complete(symbol: str, total_return: float, win_rate: float, max_dd: float) -> None:
    await send(f"<b>Backtest Complete</b> — {symbol}\nReturn: {total_return:+.2%} | Win: {win_rate:.1%} | MaxDD: {max_dd:.2%}")
```

- [ ] **Step 2: Write failing tests**

```python
# tests/api/test_endpoints.py
import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    with patch("store.redis_client.get_redis", new_callable=AsyncMock), \
         patch("store.postgres.get_pool", new_callable=AsyncMock), \
         patch("store.postgres.create_tables", new_callable=AsyncMock):
        from api.main import app
        return TestClient(app)


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_halt_requires_auth(client):
    assert client.post("/agent/halt").status_code == 403


def test_halt_with_auth(client):
    with patch("api.main.get_redis") as mock:
        mock.return_value = AsyncMock()
        resp = client.post("/agent/halt", headers={"Authorization": "Bearer dev_secret"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "halted"
```

- [ ] **Step 3: Run to confirm FAIL**

```bash
pytest tests/api/test_endpoints.py -v
```

Expected: `ImportError`

- [ ] **Step 4: Create api/main.py**

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel

from config import settings
from store.redis_client import get_redis, close_redis
from store.postgres import get_pool, close_pool, create_tables
from monitoring.metrics import metrics_app

security = HTTPBearer(auto_error=False)
KILL_SWITCH_KEY = "agent:kill_switch"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await create_tables()
    yield
    await close_redis()
    await close_pool()


app = FastAPI(title="Crypto Trading Agent", lifespan=lifespan)
app.mount("/metrics", metrics_app)


async def require_auth(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not credentials or credentials.credentials != settings.api_secret_key:
        raise HTTPException(status_code=403, detail="Invalid token")
    return credentials


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/agent/halt", dependencies=[Depends(require_auth)])
async def halt():
    redis = await get_redis()
    await redis.set(KILL_SWITCH_KEY, "1")
    return {"status": "halted"}


@app.post("/agent/resume", dependencies=[Depends(require_auth)])
async def resume():
    redis = await get_redis()
    await redis.delete(KILL_SWITCH_KEY)
    return {"status": "running"}


@app.get("/agent/status", dependencies=[Depends(require_auth)])
async def status():
    redis = await get_redis()
    halted = bool(await redis.exists(KILL_SWITCH_KEY))
    pos_raw = await redis.get(f"position:{settings.trading_symbol}")
    return {"status": "halted" if halted else "running",
            "symbol": settings.trading_symbol,
            "open_position": bool(pos_raw)}


class MacroFlagBody(BaseModel):
    flag: str


@app.post("/agent/macro-flag", dependencies=[Depends(require_auth)])
async def set_macro_flag(body: MacroFlagBody):
    if body.flag not in ("NORMAL", "HIGH_RISK"):
        raise HTTPException(status_code=422, detail="flag must be NORMAL or HIGH_RISK")
    redis = await get_redis()
    await redis.set("agent:macro_flag", body.flag)
    return {"macro_flag": body.flag}


class BacktestParams(BaseModel):
    symbol: str
    start: str
    end: str
    timeframe: str = "1h"


@app.post("/backtest/run", dependencies=[Depends(require_auth)])
async def run_backtest(params: BacktestParams):
    import asyncio
    from backtest.runner import run as backtest_run
    asyncio.create_task(backtest_run(params.symbol, params.start, params.end, params.timeframe))
    return {"status": "started"}


@app.get("/backtest/{run_id}", dependencies=[Depends(require_auth)])
async def get_backtest_result(run_id: str):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM backtest_results WHERE id=$1", run_id)
    if not row:
        raise HTTPException(status_code=404)
    return dict(row)
```

- [ ] **Step 5: Create monitoring/metrics.py**

```python
from prometheus_client import Counter, Gauge, Histogram, make_asgi_app

signals_total = Counter("agent_signals_total", "Trade signals generated", ["action"])
risk_rejections_total = Counter("agent_risk_rejections_total", "Risk rejections", ["reason"])
daily_pnl_usdt = Gauge("agent_daily_pnl_usdt", "Current day PnL USDT")
equity_usdt = Gauge("agent_equity_usdt", "Total account equity USDT")
open_position = Gauge("agent_open_position", "1 if position open")
graph_latency_seconds = Histogram(
    "agent_graph_latency_seconds", "Graph execution latency",
    buckets=[0.5, 1, 2, 5, 10, 30],
)

metrics_app = make_asgi_app()
```

- [ ] **Step 6: Run tests**

```bash
pytest tests/api/test_endpoints.py -v
```

Expected: 3 passed

- [ ] **Step 7: Commit**

```bash
git add api/telegram.py api/main.py monitoring/metrics.py tests/api/test_endpoints.py
git commit -m "feat: fastapi endpoints, telegram notifier, prometheus metrics"
```

---

## Phase 7: Backtesting

### Task 15: Backtest Data Collector

**Files:**
- Create: `backtest/data_collector.py`

- [ ] **Step 1: Create backtest/data_collector.py**

```python
"""Usage: python -m backtest.data_collector --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-12-31"""
import argparse
import asyncio
from datetime import datetime, timezone

import ccxt.async_support as ccxt

from store.postgres import create_tables, get_pool


async def collect(symbol: str, timeframe: str, start: str, end: str) -> None:
    await create_tables()
    pool = await get_pool()
    exchange = ccxt.binance()
    since = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000)
    end_ts = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp() * 1000)

    while since < end_ts:
        rows = await exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
        if not rows:
            break
        async with pool.acquire() as conn:
            await conn.executemany(
                """INSERT INTO ohlcv (symbol, timeframe, open_time, open, high, low, close, volume)
                   VALUES ($1,$2,to_timestamp($3/1000.0) AT TIME ZONE 'UTC',$4,$5,$6,$7,$8)
                   ON CONFLICT (symbol, timeframe, open_time) DO NOTHING""",
                [(symbol, timeframe, r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows],
            )
        since = rows[-1][0] + 1
        print(f"Collected up to {datetime.fromtimestamp(since/1000, tz=timezone.utc)}")
        await asyncio.sleep(0.5)

    await exchange.close()
    print("Done.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--timeframe", default="1h")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    args = p.parse_args()
    asyncio.run(collect(args.symbol, args.timeframe, args.start, args.end))
```

- [ ] **Step 2: Commit**

```bash
git add backtest/data_collector.py
git commit -m "feat: historical OHLCV data collector"
```

---

### Task 16: BacktestDataSource, Runner & Results

**Files:**
- Create: `backtest/source.py`
- Create: `backtest/results.py`
- Create: `backtest/runner.py`
- Create: `tests/backtest/test_runner.py`

- [ ] **Step 1: Create backtest/source.py**

```python
from datetime import datetime
from ingestion.types import OHLCV, NewsItem
from store.postgres import get_pool


class BacktestDataSource:
    def __init__(self, symbol: str, start: datetime, end: datetime):
        self.symbol = symbol
        self.start = start
        self.end = end
        self._candles: list[OHLCV] = []
        self._cursor = 0

    async def load(self, timeframe: str) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT open_time, open, high, low, close, volume FROM ohlcv
                   WHERE symbol=$1 AND timeframe=$2 AND open_time >= $3 AND open_time <= $4
                   ORDER BY open_time""",
                self.symbol, timeframe, self.start, self.end,
            )
        self._candles = [
            OHLCV(symbol=self.symbol, timeframe=timeframe,
                  open_time=r["open_time"],
                  open=float(r["open"]), high=float(r["high"]),
                  low=float(r["low"]), close=float(r["close"]),
                  volume=float(r["volume"]))
            for r in rows
        ]

    def has_next(self) -> bool:
        return self._cursor < len(self._candles)

    def advance(self) -> OHLCV | None:
        if not self.has_next():
            return None
        candle = self._candles[self._cursor]
        self._cursor += 1
        return candle

    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]:
        start = max(0, self._cursor - limit)
        return self._candles[start:self._cursor]

    async def get_news(self, symbol: str) -> list[NewsItem]:
        return []
```

- [ ] **Step 2: Create backtest/results.py**

```python
import json
import statistics
from datetime import datetime

from store.postgres import get_pool

INITIAL_EQUITY = 1000.0


def _max_drawdown(equity_curve: list[dict]) -> float:
    peak, max_dd = 0.0, 0.0
    for p in equity_curve:
        eq = p["equity"]
        peak = max(peak, eq)
        dd = (peak - eq) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
    return max_dd


def _sharpe(equity_curve: list[dict]) -> float:
    if len(equity_curve) < 2:
        return 0.0
    returns = [(equity_curve[i]["equity"] - equity_curve[i-1]["equity"]) / equity_curve[i-1]["equity"]
               for i in range(1, len(equity_curve)) if equity_curve[i-1]["equity"] > 0]
    if not returns:
        return 0.0
    mean = statistics.mean(returns)
    stdev = statistics.stdev(returns) if len(returns) > 1 else 0.0
    return (mean / stdev * (252 ** 0.5)) if stdev > 0 else 0.0


async def save_results(
    run_id: str, symbol: str, timeframe: str,
    start: datetime, end: datetime,
    equity_curve: list[dict], trade_log: list[dict],
) -> str:
    final_equity = equity_curve[-1]["equity"] if equity_curve else INITIAL_EQUITY
    total_return = (final_equity - INITIAL_EQUITY) / INITIAL_EQUITY
    wins = [t for t in trade_log if t.get("pnl", 0) > 0]
    win_rate = len(wins) / len(trade_log) if trade_log else 0.0

    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO backtest_results
               (id, symbol, timeframe, start_date, end_date,
                total_return_pct, win_rate, max_drawdown_pct, sharpe_ratio,
                total_fees_usdt, total_trades, equity_curve, trade_log)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)""",
            run_id, symbol, timeframe, start, end,
            total_return, win_rate, _max_drawdown(equity_curve), _sharpe(equity_curve),
            0.0, len(trade_log),
            json.dumps(equity_curve), json.dumps(trade_log),
        )
    return run_id
```

- [ ] **Step 3: Create backtest/runner.py**

```python
import uuid
from datetime import datetime, timezone

from agents.graph import build_graph
from agents.state import AgentState, AccountState, RiskDecisionStatus
from backtest.source import BacktestDataSource
from backtest.results import save_results, INITIAL_EQUITY

FEE_RATE = 0.001


async def run(symbol: str, start: str, end: str, timeframe: str = "1h") -> str:
    run_id = str(uuid.uuid4())
    start_dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end_dt = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)

    source = BacktestDataSource(symbol, start_dt, end_dt)
    await source.load(timeframe)

    graph = build_graph()
    equity = INITIAL_EQUITY
    equity_curve: list[dict] = []
    trade_log: list[dict] = []
    open_trade: dict | None = None

    while source.has_next():
        candle = source.advance()
        if not candle:
            break

        if open_trade:
            exit_price = None
            if open_trade["action"] == "LONG":
                if candle.low <= open_trade["stop_loss"]:
                    exit_price = open_trade["stop_loss"]
                elif candle.high >= open_trade["take_profit"]:
                    exit_price = open_trade["take_profit"]
            else:
                if candle.high >= open_trade["stop_loss"]:
                    exit_price = open_trade["stop_loss"]
                elif candle.low <= open_trade["take_profit"]:
                    exit_price = open_trade["take_profit"]

            if exit_price:
                pnl = ((exit_price - open_trade["entry"]) * open_trade["size"]
                       if open_trade["action"] == "LONG"
                       else (open_trade["entry"] - exit_price) * open_trade["size"])
                fee = exit_price * open_trade["size"] * FEE_RATE
                equity += pnl - fee
                trade_log.append({**open_trade, "exit": exit_price, "pnl": pnl - fee})
                open_trade = None

        candles = await source.get_candles(symbol, timeframe, 250)
        equity_curve.append({"time": candle.open_time.isoformat(), "equity": equity})
        if len(candles) < 210:
            continue

        state = AgentState(
            symbol=symbol,
            candles_1h=candles,
            account=AccountState(equity, equity, 0.0, 1 if open_trade else 0, 5.0),
            run_mode="backtest",
        )
        result = await graph.ainvoke(state)

        if (result.risk_decision and
                result.risk_decision.status == RiskDecisionStatus.APPROVE and
                open_trade is None):
            sig = result.trade_signal
            size = result.risk_decision.position_size
            equity -= sig.entry * size * FEE_RATE
            open_trade = {
                "action": sig.action,
                "entry": sig.entry,
                "stop_loss": sig.stop_loss,
                "take_profit": sig.take_profit,
                "size": size,
                "time": candle.open_time.isoformat(),
            }

    return await save_results(run_id, symbol, timeframe, start_dt, end_dt, equity_curve, trade_log)
```

- [ ] **Step 4: Write backtest tests**

```python
# tests/backtest/test_runner.py
import pytest
from datetime import datetime, timezone
from ingestion.types import OHLCV
from backtest.source import BacktestDataSource


@pytest.mark.asyncio
async def test_backtest_source_windowed_candles():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    source._candles = [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24), 50000, 50100, 49900, 50050, 1.0)
        for i in range(300)
    ]
    source._cursor = 250
    candles = await source.get_candles("BTCUSDT", "1h", 200)
    assert len(candles) == 200
    assert candles[-1] == source._candles[249]


@pytest.mark.asyncio
async def test_backtest_source_news_is_empty():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    assert await source.get_news("BTCUSDT") == []


def test_backtest_source_has_next_false_when_exhausted():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    source._candles = []
    assert not source.has_next()
```

- [ ] **Step 5: Run tests**

```bash
pytest tests/backtest/test_runner.py -v
```

Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
git add backtest/source.py backtest/results.py backtest/runner.py tests/backtest/test_runner.py
git commit -m "feat: backtest data source, runner, and results"
```

---

## Phase 8: Wiring

### Task 17: Main Entry Point

**Files:**
- Create: `main.py`

- [ ] **Step 1: Create main.py**

```python
import asyncio

from agents.graph import build_graph
from agents.state import AgentState, RiskDecisionStatus
from api.telegram import (notify_restart, notify_trade_opened,
                           notify_trade_closed, notify_halt, notify_risk_reject)
from config import settings
from execution.order_executor import execute_order, fetch_account_state
from execution.sl_tp_manager import attach_oco, monitor_position
from ingestion.live_source import LiveDataSource
from ingestion.news_poller import poll_news
from ingestion.ws_client import run_ws_client
from monitoring.metrics import (signals_total, risk_rejections_total,
                                 open_position, equity_usdt, graph_latency_seconds)
from store.postgres import create_tables
from store.redis_client import get_redis

TICK_INTERVAL = 60  # seconds; graph fires once per 1h candle close, poll every 60s


async def run_agent_loop(source: LiveDataSource, news_queue: asyncio.Queue) -> None:
    graph = build_graph()
    redis = await get_redis()

    while True:
        await asyncio.sleep(TICK_INTERVAL)

        candles_1h = await source.get_candles(settings.trading_symbol, "1h", 250)
        if len(candles_1h) < 210:
            continue

        news: list = []
        while not news_queue.empty():
            news.append(await news_queue.get())

        macro_flag = await redis.get("agent:macro_flag") or "NORMAL"
        account = await fetch_account_state()
        pos_raw = await redis.get(f"position:{settings.trading_symbol}")
        if pos_raw:
            account.open_positions = 1

        state = AgentState(
            symbol=settings.trading_symbol,
            candles_1h=candles_1h,
            news=news,
            account=account,
            macro_flag=macro_flag,
            run_mode="live",
        )

        with graph_latency_seconds.time():
            result = await graph.ainvoke(state)

        if result.trade_signal:
            signals_total.labels(action=result.trade_signal.action).inc()

        if result.risk_decision:
            if result.risk_decision.status == RiskDecisionStatus.APPROVE:
                sig = result.trade_signal
                filled = await execute_order(sig, result.risk_decision.position_size)
                if filled:
                    await attach_oco(sig, filled["filled"], filled["average"])
                    open_position.set(1)
                    await notify_trade_opened(
                        settings.trading_symbol, sig.action,
                        sig.entry, sig.stop_loss, sig.take_profit,
                        result.risk_decision.position_size,
                    )
            elif result.risk_decision.status == RiskDecisionStatus.HALT:
                await notify_halt(result.risk_decision.reason)
            else:
                risk_rejections_total.labels(reason=result.risk_decision.reason[:30]).inc()
                await notify_risk_reject(result.risk_decision.reason)

        equity_usdt.set(account.total_equity_usdt)


async def on_position_close(pos: dict, exit_price: float) -> None:
    entry, size = pos["entry"], pos["size"]
    pnl = (exit_price - entry) * size if pos["action"] == "LONG" else (entry - exit_price) * size
    pnl_pct = pnl / (entry * size)
    open_position.set(0)
    await notify_trade_closed(settings.trading_symbol, exit_price, pnl, pnl_pct)


async def main() -> None:
    await create_tables()
    await notify_restart()
    news_queue: asyncio.Queue = asyncio.Queue()
    source = LiveDataSource()
    await asyncio.gather(
        run_ws_client(settings.trading_symbol, testnet=settings.exchange_testnet),
        poll_news(settings.trading_symbol, news_queue),
        run_agent_loop(source, news_queue),
        monitor_position(on_position_close),
    )


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 2: Commit**

```bash
git add main.py
git commit -m "feat: main entry point wires all subsystems"
```

---

### Task 18: Full Test Suite & Smoke Test

- [ ] **Step 1: Run all tests**

```bash
pytest tests/ -v --tb=short
```

Expected: all tests pass (engines, risk, agents, api, backtest)

- [ ] **Step 2: Docker build**

```bash
docker build -t crypto-agent:latest .
```

Expected: build completes with no errors

- [ ] **Step 3: Start local dependencies**

```bash
cp .env.example .env.local
# Fill in EXCHANGE_API_KEY, EXCHANGE_API_SECRET (Binance Testnet), TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
docker compose up -d redis postgres
```

- [ ] **Step 4: Run agent locally**

```bash
python main.py
```

Expected: no Python exceptions, Telegram receives "Agent restarted" message

- [ ] **Step 5: Verify API**

```bash
curl -H "Authorization: Bearer dev_secret" http://localhost:8000/agent/status
```

Expected:
```json
{"status": "running", "symbol": "BTCUSDT", "open_position": false}
```

- [ ] **Step 6: Verify metrics**

```bash
curl http://localhost:8000/metrics | grep agent_
```

Expected: lines with `agent_equity_usdt`, `agent_open_position`, `agent_signals_total`

- [ ] **Step 7: Collect historical data**

```bash
python -m backtest.data_collector --symbol BTCUSDT --timeframe 1h --start 2024-01-01 --end 2024-03-31
```

Expected: progress lines printed, no errors

- [ ] **Step 8: Run a backtest**

```bash
curl -X POST http://localhost:8000/backtest/run \
  -H "Authorization: Bearer dev_secret" \
  -H "Content-Type: application/json" \
  -d '{"symbol":"BTCUSDT","start":"2024-01-01","end":"2024-03-31"}'
```

Expected: `{"status": "started"}`, Telegram receives backtest complete notification within a few minutes

- [ ] **Step 9: Final commit**

```bash
git add .
git commit -m "chore: smoke test verified, system complete"
```

---

## Self-Review

**Spec coverage:**
- Section 1 (Architecture) → Task 1–3
- Section 2 (Data Ingestion) → Task 4–6
- Section 3 (Engines + LLM) → Task 7–10
- Section 4 (Graph + Risk Gate) → Task 11–12
- Section 5 (Execution) → Task 13
- Section 6 (API + Telegram) → Task 14
- Section 7 (Backtesting) → Task 15–16
- Section 8 (Monitoring + Deployment) → Task 14 (metrics), Task 1 (Docker), Task 18 (smoke test)

**Type consistency:** `RiskDecisionStatus` constants used identically in `risk_gate.py`, `nodes.py`, `runner.py`, `main.py`. `AgentState` fields consistent across all node functions. `DataSource` protocol satisfied by both `LiveDataSource` and `BacktestDataSource`.

**Kill switch key:** `agent:kill_switch` used consistently in `order_executor.py` and `api/main.py`.

**Macro flag Redis key:** `agent:macro_flag` used consistently in `api/main.py` and `main.py`.

**Known limitations documented in spec:** no slippage model, neutral sentiment in backtest.
