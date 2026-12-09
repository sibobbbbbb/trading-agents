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

-- Backtest realism columns (T1). ADD ... IF NOT EXISTS keeps existing DBs migratable.
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS buyhold_return_pct NUMERIC;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS alpha_pct NUMERIC;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS total_funding_usdt NUMERIC;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS total_slippage_usdt NUMERIC;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS profit_factor NUMERIC;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS expectancy_usdt NUMERIC;

-- Walk-forward OOS columns (T2).
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS fold_index INTEGER;
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS regime VARCHAR(20);
ALTER TABLE backtest_results ADD COLUMN IF NOT EXISTS is_out_of_sample BOOLEAN;

-- A/B attribution arm (T7): which decision path produced the row.
ALTER TABLE trades ADD COLUMN IF NOT EXISTS decision_arm VARCHAR(20) NOT NULL DEFAULT 'ta_plus_llm';
ALTER TABLE agent_decisions ADD COLUMN IF NOT EXISTS decision_arm VARCHAR(20) NOT NULL DEFAULT 'ta_plus_llm';

-- LEGACY COLUMNS (signal-stack cleanup, TASK_REPO_CLEANUP.md): the LLM reasoning
-- layer, sentiment engine, and decision-arm A/B test were removed after testing
-- found them neutral-to-negative. Their columns (agent_decisions.ta_bias,
-- agent_decisions.sentiment_score, trades/agent_decisions/decision_audit
-- .decision_arm, the decision_audit table, sentiment_cache, and the
-- whale/onchain/fear_greed/sentiment columns of signal_attribution) are KEPT for
-- historical rows but are NO LONGER WRITTEN. New rows leave them NULL — hence the
-- NOT NULL/DEFAULT drop below.
ALTER TABLE trades ALTER COLUMN decision_arm DROP NOT NULL;
ALTER TABLE trades ALTER COLUMN decision_arm DROP DEFAULT;
ALTER TABLE agent_decisions ALTER COLUMN decision_arm DROP NOT NULL;
ALTER TABLE agent_decisions ALTER COLUMN decision_arm DROP DEFAULT;
ALTER TABLE decision_audit ALTER COLUMN decision_arm DROP NOT NULL;
ALTER TABLE decision_audit ALTER COLUMN decision_arm DROP DEFAULT;

-- Funding attribution on realised PnL (T5).
ALTER TABLE trades ADD COLUMN IF NOT EXISTS funding_usdt NUMERIC;

-- Historical funding rates for backtest funding accounting (T1).
CREATE TABLE IF NOT EXISTS funding_history (
    symbol VARCHAR(20) NOT NULL,
    funding_time TIMESTAMPTZ NOT NULL,
    funding_rate NUMERIC NOT NULL,
    UNIQUE (symbol, funding_time)
);

-- Sentiment score cache so backtests are reproducible and avoid re-billing the LLM (T1).
CREATE TABLE IF NOT EXISTS sentiment_cache (
    content_hash VARCHAR(64) PRIMARY KEY,
    score NUMERIC NOT NULL,
    relevance NUMERIC NOT NULL,
    model VARCHAR(120)
);

-- Per-trade signal attribution (OPP-6): the component scores present at entry, linked
-- to the realised trade so we can answer "which signal source was most profitable?".
CREATE TABLE IF NOT EXISTS signal_attribution (
    id BIGSERIAL PRIMARY KEY,
    trade_id BIGINT REFERENCES trades(id),
    symbol VARCHAR(20) NOT NULL,
    ta_bias VARCHAR(20),
    ta_score INTEGER,
    sentiment_score NUMERIC,
    whale_score INTEGER,
    onchain_score INTEGER,
    fear_greed_value INTEGER,
    net_score INTEGER,
    llm_confidence NUMERIC,
    trade_action VARCHAR(20),
    decision_arm VARCHAR(20),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Attribution completeness (GATE 4): integer TA score + LLM confidence + the action
-- taken, so a row fully reconstructs the decision. ADD ... IF NOT EXISTS migrates DBs
-- created before these columns existed.
ALTER TABLE signal_attribution ADD COLUMN IF NOT EXISTS ta_score INTEGER;
ALTER TABLE signal_attribution ADD COLUMN IF NOT EXISTS llm_confidence NUMERIC;
ALTER TABLE signal_attribution ADD COLUMN IF NOT EXISTS trade_action VARCHAR(20);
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
