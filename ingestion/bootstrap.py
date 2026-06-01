import json
import logging
from datetime import datetime, timezone

import ccxt.async_support as ccxt_async

from config import settings
from store.redis_client import get_redis

logger = logging.getLogger(__name__)
OHLCV_WINDOW = 500

# Berapa detik 1 candle per-timeframe (untuk cek kesegaran data).
_TF_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}


async def _is_stale(redis, key: str, tf: str) -> bool:
    """True kalau candle terbaru di Redis lebih tua dari 3x durasi timeframe."""
    raw = await redis.lindex(key, -1)
    if not raw:
        return True
    try:
        last = json.loads(raw)
        last_time = datetime.fromisoformat(last["open_time"])
        age = (datetime.now(timezone.utc) - last_time).total_seconds()
        return age > 3 * _TF_SECONDS.get(tf, 3600)
    except Exception:
        return True


async def bootstrap_ohlcv(symbol: str, timeframes: list[str], limit: int = 250) -> None:
    """Pre-load historical candles into Redis so agent can start trading immediately.
    Refetch kalau data sudah ada tapi STALE (candle terbaru ketinggalan) supaya TA
    tidak menganalisa harga basi."""
    exchange_class = getattr(ccxt_async, settings.exchange)
    exchange = exchange_class({})
    redis = await get_redis()
    try:
        for tf in timeframes:
            key = f"ohlcv:{symbol}:{tf}"
            existing = await redis.llen(key)
            if existing >= limit and not await _is_stale(redis, key, tf):
                logger.info("Bootstrap %s %s: already %d candles (fresh), skipping", symbol, tf, existing)
                continue
            if existing >= limit:
                logger.warning("Bootstrap %s %s: %d candles tapi STALE — refetch", symbol, tf, existing)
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
