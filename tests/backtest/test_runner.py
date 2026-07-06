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


def test_backtest_source_has_next_false_when_exhausted():
    source = BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )
    source._candles = []
    assert not source.has_next()


def _src() -> BacktestDataSource:
    return BacktestDataSource(
        "BTCUSDT",
        datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 2, 1, tzinfo=timezone.utc),
    )


def test_funding_between_selects_half_open_window():
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    source = _src()
    source._funding = [
        (base.replace(hour=0), 0.0001),
        (base.replace(hour=8), 0.0002),
        (base.replace(hour=16), -0.0001),
    ]
    # (lo, hi] => hour 8 and 16, but NOT hour 0
    got = source.funding_between(base.replace(hour=0), base.replace(hour=16))
    assert [t.hour for t, _ in got] == [8, 16]


def test_funding_between_from_start_includes_first():
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    source = _src()
    source._funding = [(base.replace(hour=0), 0.0001), (base.replace(hour=8), 0.0002)]
    got = source.funding_between(None, base.replace(hour=8))
    assert len(got) == 2
