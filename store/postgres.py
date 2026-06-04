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

CREATE TABLE IF NOT EXISTS decision_audit (
    id BIGSERIAL PRIMARY KEY,
    symbol VARCHAR(20) NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    prompt_hash VARCHAR(64),
    prompt TEXT,
    raw_response TEXT,
    model VARCHAR(120),
    trade_action VARCHAR(20),
    entry NUMERIC,
    stop_loss NUMERIC,
    take_profit NUMERIC,
    signal_confidence NUMERIC,
    risk_decision VARCHAR(20),
    risk_reason TEXT,
    position_size NUMERIC,
    leverage INTEGER,
    decision_arm VARCHAR(20) NOT NULL DEFAULT 'ta_plus_llm',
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
