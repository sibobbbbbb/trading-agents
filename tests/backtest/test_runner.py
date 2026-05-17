import pytest
from datetime import datetime, timezone
from ingestion.types import OHLCV
from backtest.source import BacktestDataSource


@pytest.mark.asyncio
async def test_backtest_source_windowed_candles():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    source._candles = [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24), 50000, 50100, 49900, 50050, 1.0)
        for i in range(300)
    ]
    source._cursor = 250
    candles = await source.get_candles("BTCUSDT", "1h", 200)
    assert len(candles) == 200
    assert candles[-1] == source._candles[249]


@pytest.mark.asyncio
async def test_backtest_source_news_is_empty():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    assert await source.get_news("BTCUSDT") == []


def test_backtest_source_has_next_false_when_exhausted():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    source._candles = []
    assert not source.has_next()
