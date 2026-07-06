import json
from datetime import datetime

from ingestion.types import OHLCV
from store.redis_client import get_redis


class LiveDataSource:
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]:
        redis = await get_redis()
        key = f"ohlcv:{symbol}:{timeframe}"
        raw = await redis.lrange(key, -limit, -1)
        candles = []
        for r in raw:
            d = json.loads(r)
            candles.append(OHLCV(
                symbol=d["symbol"],
                timeframe=d["timeframe"],
                open_time=datetime.fromisoformat(d["open_time"]),
                open=float(d["open"]),
                high=float(d["high"]),
                low=float(d["low"]),
                close=float(d["close"]),
                volume=float(d["volume"]),
            ))
        return candles
