import json
import logging
from datetime import datetime, timezone

import ccxt.async_support as ccxt_async

from config import settings
from store.redis_client import get_redis

logger = logging.getLogger(__name__)
OHLCV_WINDOW = 500


async def bootstrap_ohlcv(symbol: str, timeframes: list[str], limit: int = 250) -> None:
    """Pre-load historical candles into Redis so agent can start trading immediately."""
    exchange_class = getattr(ccxt_async, settings.exchange)
    exchange = exchange_class({})
    redis = await get_redis()
    try:
        for tf in timeframes:
            key = f"ohlcv:{symbol}:{tf}"
            existing = await redis.llen(key)
            if existing >= limit:
                logger.info("Bootstrap %s %s: already %d candles, skipping", symbol, tf, existing)
                continue
            logger.info("Bootstrap %s %s: fetching %d candles...", symbol, tf, limit)
            rows = await exchange.fetch_ohlcv(symbol, tf, limit=limit)
            await redis.delete(key)
            for ts, o, h, l, c, v in rows:
                payload = json.dumps({
                    "symbol": symbol,
                    "timeframe": tf,
                    "open_time": datetime.fromtimestamp(ts / 1000, tz=timezone.utc).isoformat(),
                    "open": o, "high": h, "low": l, "close": c, "volume": v,
                })
                await redis.rpush(key, payload)
            await redis.ltrim(key, -OHLCV_WINDOW, -1)
            logger.info("Bootstrap %s %s: loaded %d candles", symbol, tf, len(rows))
    finally:
        await exchange.close()
