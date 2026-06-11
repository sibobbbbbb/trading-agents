import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel

from config import settings
from store.redis_client import get_redis, close_redis
from store.postgres import get_pool, close_pool, create_tables
from monitoring.metrics import metrics_app

logger = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task] = set()

security = HTTPBearer(auto_error=False)
KILL_SWITCH_KEY = "agent:kill_switch"

_INSECURE_KEYS = ("", "dev_secret", "change_me_in_prod")


def _validate_production_secret(cfg) -> None:
    """Raise at startup if running in production with an insecure API key.

    Only enforced when EXCHANGE_TESTNET=false so development/testnet/paper
    workflows are not blocked by this check.
    """
    if not cfg.exchange_testnet and cfg.api_secret_key in _INSECURE_KEYS:
        raise RuntimeError(
            "API_SECRET_KEY is empty or uses an insecure default value "
            f"({cfg.api_secret_key!r}). Set a strong secret before deploying "
            "to production (EXCHANGE_TESTNET=false)."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _validate_production_secret(settings)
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
    await redis.delete("agent:loss_streak")  # clear consecutive-loss breaker
    return {"status": "running"}


@app.get("/agent/status", dependencies=[Depends(require_auth)])
async def status():
    redis = await get_redis()
    halted = bool(await redis.exists(KILL_SWITCH_KEY))
    pos_raw = await redis.get(f"position:{settings.trading_symbol}")
    return {"status": "halted" if halted else "running",
            "symbol": settings.trading_symbol,
            "open_position": bool(pos_raw)}


@app.get("/agent/performance", dependencies=[Depends(require_auth)])
async def performance():
    """Strategy-edge metrics per decision arm + run_mode (T7). Below 30 trades the
    numbers are noise, flagged by statistically_meaningful=false."""
    from monitoring.edge import compute_edge_metrics, MIN_MEANINGFUL_TRADES
    from monitoring.metrics import (edge_expectancy_usdt, edge_profit_factor,
                                    edge_win_rate, edge_avg_r, edge_total_trades)
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT pnl_usdt, entry_price, stop_loss, position_size, "
            "run_mode, COALESCE(decision_arm, 'ta_plus_llm') AS decision_arm "
            "FROM trades WHERE exit_price IS NOT NULL"
        )

    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["run_mode"], r["decision_arm"]), []).append(dict(r))

    import math

    def _json_safe(v):
        return None if isinstance(v, float) and (math.isinf(v) or math.isnan(v)) else v

    out = []
    for (run_mode, arm), trades in groups.items():
        m = compute_edge_metrics(trades)
        edge_expectancy_usdt.labels(arm=arm, run_mode=run_mode).set(m["expectancy_usdt"])
        pf = m["profit_factor"]
        edge_profit_factor.labels(arm=arm, run_mode=run_mode).set(pf if pf != float("inf") else 0.0)
        edge_win_rate.labels(arm=arm, run_mode=run_mode).set(m["win_rate"])
        edge_avg_r.labels(arm=arm, run_mode=run_mode).set(m["avg_r"])
        edge_total_trades.labels(arm=arm, run_mode=run_mode).set(m["total_trades"])
        out.append({"run_mode": run_mode, "decision_arm": arm,
                    **{k: _json_safe(v) for k, v in m.items()}})

    return {
        "min_meaningful_trades": MIN_MEANINGFUL_TRADES,
        "note": f"metrics below {MIN_MEANINGFUL_TRADES} trades are statistical noise",
        "groups": out,
    }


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
    from backtest.runner import run as backtest_run
    run_id = str(uuid.uuid4())

    async def _run():
        try:
            logger.info("Backtest %s starting: %s %s→%s", run_id, params.symbol, params.start, params.end)
            await backtest_run(params.symbol, params.start, params.end, params.timeframe, run_id)
            logger.info("Backtest %s complete", run_id)
        except Exception:
            logger.exception("Backtest %s failed", run_id)

    task = asyncio.create_task(_run())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"status": "started", "run_id": run_id}


@app.get("/backtest/results", dependencies=[Depends(require_auth)])
async def list_backtest_results():
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, symbol, timeframe, start_date, end_date, "
            "total_return_pct, win_rate, max_drawdown_pct, sharpe_ratio, "
            "total_fees_usdt, total_trades "
            "FROM backtest_results ORDER BY end_date DESC LIMIT 20"
        )
    return [dict(r) for r in rows]


@app.get("/backtest/{run_id}", dependencies=[Depends(require_auth)])
async def get_backtest_result(run_id: str):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM backtest_results WHERE id=$1", run_id)
    if not row:
        raise HTTPException(status_code=404)
    return dict(row)
