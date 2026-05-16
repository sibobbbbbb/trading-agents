from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass
class OHLCV:
    symbol: str
    timeframe: str
    open_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class NewsItem:
    id: str
    title: str
    url: str
    published_at: datetime
    currencies: list[str] = field(default_factory=list)


@runtime_checkable
class DataSource(Protocol):
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]: ...
    async def get_news(self, symbol: str) -> list[NewsItem]: ...
