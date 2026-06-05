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

# watch_ohlcv fires on every tick (open candle updates too), so 2 min silence = dead connection.
_WATCH_TIMEOUT = 120
_BACKOFF_CAP = 60  # max seconds between reconnect attempts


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


async def _watch_timeframe(symbol: str, timeframe: str) -> None:
    """Watch one timeframe, auto-reconnecting on timeout or error.

    Creates a fresh exchange instance on every reconnect so stale ccxt.pro
    internal WebSocket state never blocks recovery. Uses asyncio.wait_for so
    a silent TCP drop (no close frame) is caught within _WATCH_TIMEOUT seconds
    rather than hanging forever.
    """
    backoff = 5
    while True:
        exchange: ccxtpro.Exchange | None = None
        try:
            exchange_class = getattr(ccxtpro, settings.exchange)
            exchange = exchange_class({})
            last_ts: int | None = None
            logger.info("WS %s %s: connected", symbol, timeframe)
            backoff = 5  # reset on successful connect
            while True:
                candles = await asyncio.wait_for(
                    exchange.watch_ohlcv(symbol, timeframe),
                    timeout=_WATCH_TIMEOUT,
                )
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
        except asyncio.TimeoutError:
            # Silent TCP drop — ccxt raises no exception, data just stops.
            logger.warning("WS %s %s: no data for %ds — reconnecting now", symbol, timeframe, _WATCH_TIMEOUT)
        except Exception as e:
            logger.warning("WS %s %s: %s — reconnecting in %ds", symbol, timeframe, e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _BACKOFF_CAP)
        finally:
            if exchange is not None:
                try:
                    await exchange.close()
                except Exception:
                    pass


async def run_ws_client(symbol: str, testnet: bool | None = None) -> None:
    if testnet is None:
        testnet = settings.exchange_testnet

    logger.info("WS client starting: exchange=%s symbol=%s testnet=%s", settings.exchange, symbol, testnet)
    await asyncio.gather(*[
        _watch_timeframe(symbol, tf)
        for tf in TIMEFRAMES
    ])
