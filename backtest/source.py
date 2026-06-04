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
        self._news: list[NewsItem] = []                    # historical news archive (empty if none)
        self._funding: list[tuple[datetime, float]] = []   # (funding_time, rate) sorted ascending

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

    async def load_funding(self) -> None:
        """Load historical funding rates (ascending) covering the backtest window."""
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT funding_time, funding_rate FROM funding_history
                   WHERE symbol=$1 AND funding_time >= $2 AND funding_time <= $3
                   ORDER BY funding_time""",
                self.symbol, self.start, self.end,
            )
        self._funding = [(r["funding_time"], float(r["funding_rate"])) for r in rows]

    def has_next(self) -> bool:
        return self._cursor < len(self._candles)

    @property
    def current_time(self) -> datetime | None:
        """open_time of the most recently advanced (closed) candle."""
        if self._cursor == 0:
            return None
        return self._candles[self._cursor - 1].open_time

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
        # No look-ahead: only news published at or before the current bar is visible.
        now = self.current_time
        if now is None:
            return []
        return [n for n in self._news if n.published_at <= now]

    def funding_between(self, lo: datetime | None, hi: datetime) -> list[tuple[datetime, float]]:
        """Funding events with lo < funding_time <= hi (lo=None means from the start)."""
        return [(t, r) for t, r in self._funding if (lo is None or t > lo) and t <= hi]
