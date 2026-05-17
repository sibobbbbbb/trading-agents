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
