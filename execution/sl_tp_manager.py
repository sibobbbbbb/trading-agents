import asyncio
import json
import logging
from datetime import datetime, timezone

from agents.state import TradeSignal
from config import settings
from execution.order_executor import get_exchange
from store.postgres import get_pool
from store.redis_client import get_redis

logger = logging.getLogger(__name__)

POSITION_KEY_PREFIX = "position"
POLL_INTERVAL = 30


async def attach_sl_tp(signal: TradeSignal, filled_size: float, entry_price: float) -> None:
    """Pasang Stop Loss dan Take Profit terpisah sebagai STOP_MARKET + TAKE_PROFIT_MARKET."""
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
    # Sisi close: kalau LONG → sell untuk tutup, kalau SHORT → buy untuk tutup
    close_side = "sell" if signal.action == "LONG" else "buy"

    try:
        await exchange.create_order(
            settings.trading_symbol, "STOP_MARKET", close_side, filled_size,
            params={"stopPrice": signal.stop_loss, "reduceOnly": True},
        )
    except Exception as e:
        logger.error("Gagal pasang Stop Loss: %s", e)

    try:
        await exchange.create_order(
            settings.trading_symbol, "TAKE_PROFIT_MARKET", close_side, filled_size,
            params={"stopPrice": signal.take_profit, "reduceOnly": True},
        )
    except Exception as e:
        logger.error("Gagal pasang Take Profit: %s", e)


async def monitor_position(on_close_callback) -> None:
    """Poll posisi setiap 30 detik. Kalau posisi sudah tutup, cancel order sisa + callback."""
    redis = await get_redis()
    while True:
        raw = await redis.get(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
        if raw:
            pos = json.loads(raw)
            exchange = await get_exchange()
            try:
                positions = await exchange.fetch_positions([settings.trading_symbol])
                is_open = any(
                    abs(float(p.get("contracts", 0) or 0)) > 0
                    for p in positions
                    if p.get("symbol") == settings.trading_symbol
                )
                if not is_open:
                    # Posisi sudah tutup — cancel order SL/TP yang tersisa
                    try:
                        await exchange.cancel_all_orders(settings.trading_symbol)
                    except Exception:
                        pass
                    ticker = await exchange.fetch_ticker(settings.trading_symbol)
                    exit_price = float(ticker["last"])
                    await _record_closed_trade(pos, exit_price)
                    await redis.delete(f"{POSITION_KEY_PREFIX}:{settings.trading_symbol}")
                    await on_close_callback(pos, exit_price)
            except Exception as e:
                logger.warning("monitor_position error: %s", e)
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
