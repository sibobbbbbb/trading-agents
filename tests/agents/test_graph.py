import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from datetime import datetime, timezone
from agents.state import AgentState, AccountState
from ingestion.types import OHLCV


def _state() -> AgentState:
    price = 50000.0
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    candles = [
        OHLCV("BTCUSDT", "1h", base.replace(hour=i % 24),
              price - 10, price + 10, price - 20, price, 1.0)
        for i in range(250)
    ]
    return AgentState(
        symbol="BTCUSDT",
        candles_1h=candles,
        account=AccountState(1000.0, 900.0, 0.0, 0, 5.0),
        run_mode="backtest",
    )


@pytest.mark.asyncio
async def test_graph_runs_to_completion():
    from agents.graph import build_graph
    from engines.sentiment_engine import _LLMScore

    graph = build_graph()
    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock()

    class _AcquireCM:
        async def __aenter__(self_inner):
            return mock_conn

        async def __aexit__(self_inner, exc_type, exc, tb):
            return False

    mock_pool_obj = MagicMock()
    mock_pool_obj.acquire = MagicMock(return_value=_AcquireCM())

    with patch("agents.nodes.get_pool", new_callable=AsyncMock) as mock_pool, \
         patch("engines.sentiment_engine.complete", new_callable=AsyncMock) as mock_sent, \
         patch("agents.nodes.complete", new_callable=AsyncMock) as mock_reason:

        mock_pool.return_value = mock_pool_obj
        mock_sent.return_value = _LLMScore(score=0.0, relevance=0.0)
        mock_reason.return_value = MagicMock(
            action="HOLD", entry=0.0, stop_loss=0.0, take_profit=0.0,
            confidence=0.3, reasoning="test hold"
        )

        result = await graph.ainvoke(_state())

    assert result is not None
    if isinstance(result, dict):
        ts = result.get("trade_signal")
    else:
        ts = result.trade_signal
    assert ts is not None
    assert ts.action == "HOLD"
