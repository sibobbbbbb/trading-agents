from datetime import datetime
from ingestion.types import OHLCV, NewsItem
from store.postgres import get_pool


class BacktestDataSource:
    def __init__(self, symbol: str, start: datetime, end: datetime):
        self.symbol = symbol
        self.start = start
        self.end = end
        self._candles: list[OHLCV] = []
        self._cursor = 0

    async def load(self, timeframe: str, warmup: int = 210) -> None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            warmup_rows = await conn.fetch(
                """SELECT open_time, open, high, low, close, volume FROM ohlcv
                   WHERE symbol=$1 AND timeframe=$2 AND open_time < $3
                   ORDER BY open_time DESC LIMIT $4""",
                self.symbol, timeframe, self.start, warmup,
            )
            live_rows = await conn.fetch(
                """SELECT open_time, open, high, low, close, volume FROM ohlcv
                   WHERE symbol=$1 AND timeframe=$2 AND open_time >= $3 AND open_time <= $4
                   ORDER BY open_time""",
                self.symbol, timeframe, self.start, self.end,
            )
        all_rows = list(reversed(warmup_rows)) + list(live_rows)
        self._candles = [
            OHLCV(symbol=self.symbol, timeframe=timeframe,
                  open_time=r["open_time"],
                  open=float(r["open"]), high=float(r["high"]),
                  low=float(r["low"]), close=float(r["close"]),
                  volume=float(r["volume"]))
            for r in all_rows
        ]

    def has_next(self) -> bool:
        return self._cursor < len(self._candles)

    def advance(self) -> OHLCV | None:
        if not self.has_next():
            return None
        candle = self._candles[self._cursor]
        self._cursor += 1
        return candle

    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]:
        start = max(0, self._cursor - limit)
        return self._candles[start:self._cursor]

    async def get_news(self, symbol: str) -> list[NewsItem]:
        return []
