import asyncio
import json
from datetime import datetime, timezone

from binance import AsyncClient, BinanceSocketManager

from ingestion.types import OHLCV
from store.redis_client import get_redis

OHLCV_WINDOW = 500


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


def _parse_kline(msg: dict) -> OHLCV | None:
    k = msg.get("k", {})
    if not k.get("x"):  # only process closed candles
        return None
    return OHLCV(
        symbol=k["s"],
        timeframe=k["i"],
        open_time=datetime.fromtimestamp(k["t"] / 1000, tz=timezone.utc),
        open=float(k["o"]),
        high=float(k["h"]),
        low=float(k["l"]),
        close=float(k["c"]),
        volume=float(k["v"]),
    )


async def run_ws_client(symbol: str, testnet: bool = True) -> None:
    client = await AsyncClient.create(tld="com", testnet=testnet)
    bm = BinanceSocketManager(client)
    symbol_lower = symbol.lower()

    streams = [f"{symbol_lower}@kline_1m", f"{symbol_lower}@kline_1h"]
    async with bm.multiplex_socket(streams) as stream:
        while True:
            msg = await stream.recv()
            data = msg.get("data", {})
            candle = _parse_kline(data)
            if candle:
                await _store_candle(candle)

    await client.close_connection()
