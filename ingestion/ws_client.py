import asyncio
import json
import logging
from datetime import datetime, timezone

import ccxt.pro as ccxtpro

from config import settings
from ingestion.types import OHLCV
from store.redis_client import get_redis

logger = logging.getLogger(__name__)
OHLCV_WINDOW = 500
TIMEFRAMES = ["1m", "1h"]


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


async def _watch_timeframe(exchange: ccxtpro.Exchange, symbol: str, timeframe: str) -> None:
    last_ts: int | None = None
    while True:
        try:
            candles = await exchange.watch_ohlcv(symbol, timeframe)
            # candles[-1] is the current open candle; candles[-2] is the last closed one
            if len(candles) >= 2:
                ts, o, h, l, c, v = candles[-2]
                if ts != last_ts:
                    last_ts = ts
                    candle = OHLCV(
                        symbol=symbol,
                        timeframe=timeframe,
                        open_time=datetime.fromtimestamp(ts / 1000, tz=timezone.utc),
                        open=float(o),
                        high=float(h),
                        low=float(l),
                        close=float(c),
                        volume=float(v),
                    )
                    await _store_candle(candle)
                    logger.info("Stored closed candle %s %s @ %s", symbol, timeframe, candle.open_time)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("WS error %s %s: %s — reconnecting in 5s", symbol, timeframe, e)
            await asyncio.sleep(5)


async def run_ws_client(symbol: str, testnet: bool | None = None) -> None:
    if testnet is None:
        testnet = settings.exchange_testnet

    exchange_class = getattr(ccxtpro, settings.exchange)
    exchange: ccxtpro.Exchange = exchange_class({
        "apiKey": settings.exchange_api_key,
        "secret": settings.exchange_api_secret,
    })
    if testnet:
        exchange.set_sandbox_mode(True)

    logger.info("WS client starting: exchange=%s symbol=%s testnet=%s", settings.exchange, symbol, testnet)
    try:
        await asyncio.gather(*[
            _watch_timeframe(exchange, symbol, tf)
            for tf in TIMEFRAMES
        ])
    finally:
        await exchange.close()
