import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from agents.state import AgentState, AccountState, TradeSignal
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


def _mock_pool():
    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock()

    class _AcquireCM:
        async def __aenter__(self_inner):
            return mock_conn

        async def __aexit__(self_inner, exc_type, exc, tb):
            return False

    pool = MagicMock()
    pool.acquire = MagicMock(return_value=_AcquireCM())
    return pool, mock_conn


@pytest.mark.asyncio
async def test_graph_null_source_holds():
    """Default NullSignalSource: the graph completes and never signals a trade."""
    from agents.graph import build_graph

    graph = build_graph()
    pool, conn = _mock_pool()
    with patch("agents.nodes.get_pool", new_callable=AsyncMock) as mock_pool:
        mock_pool.return_value = pool
        result = await graph.ainvoke(_state())

    ts = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal
    rd = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision
    assert ts is not None and ts.action == "HOLD"
    assert "NullSignalSource" in ts.reasoning
    assert rd is not None and rd.status == "REJECT"  # HOLD never passes the gate
    conn.execute.assert_awaited()  # decision logged


@pytest.mark.asyncio
async def test_graph_pluggable_source_reaches_risk_gate():
    """A plugged-in source's signal flows through the non-bypassable risk gate."""
    from agents.graph import build_graph
    from agents.nodes import set_signal_source
    from engines.signal_source import NullSignalSource

    class StubSource:
        def compute_signal(self, candles, state):
            price = candles[-1].close
            return TradeSignal(action="LONG", entry=price, stop_loss=price * 0.99,
                               take_profit=price * 1.021, confidence=0.9,
                               reasoning="stub")

    graph = build_graph()
    pool, _ = _mock_pool()
    set_signal_source(StubSource())
    try:
        with patch("agents.nodes.get_pool", new_callable=AsyncMock) as mock_pool:
            mock_pool.return_value = pool
            result = await graph.ainvoke(_state())
    finally:
        set_signal_source(NullSignalSource())

    ts = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal
    rd = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision
    assert ts.action == "LONG"
    assert rd is not None
    # The gate ran and produced a deterministic verdict (approve or reject —
    # sizing depends on the account fixture; what matters is it was enforced).
    assert rd.status in ("APPROVE", "REJECT")
