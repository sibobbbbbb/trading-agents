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
