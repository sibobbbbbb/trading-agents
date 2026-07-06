from dataclasses import dataclass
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


@runtime_checkable
class DataSource(Protocol):
    async def get_candles(self, symbol: str, timeframe: str, limit: int) -> list[OHLCV]: ...
