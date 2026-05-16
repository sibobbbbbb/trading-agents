from datetime import datetime, timezone
from ingestion.types import OHLCV


def make_candles(n: int, close_price: float = 50000.0, symbol: str = "BTCUSDT") -> list[OHLCV]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        OHLCV(
            symbol=symbol,
            timeframe="1h",
            open_time=base.replace(hour=i % 24),
            open=close_price - 100,
            high=close_price + 200,
            low=close_price - 300,
            close=close_price,
            volume=10.0,
        )
        for i in range(n)
    ]
