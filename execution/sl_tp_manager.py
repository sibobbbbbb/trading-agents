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
