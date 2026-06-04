import pytest
from unittest.mock import AsyncMock, patch

from agents.nodes import reasoning_node
from agents.state import AgentState
from engines.types import TASignal, Bias, SentimentSignal


def _ta(bias: Bias) -> TASignal:
    return TASignal(
        bias=bias, entry=100.0, stop_loss=99.0, take_profit=102.1,
        support=98.0, resistance=103.0, ema9=100.0, ema21=100.0, ema200=100.0,
        rsi=55.0, adx=30.0,
    )


def _state(bias: Bias) -> AgentState:
    s = AgentState(symbol="BTCUSDT")
    s.ta_signal = _ta(bias)
    s.sentiment_signal = SentimentSignal(score=0.0, item_count=0)
    return s


@pytest.mark.asyncio
async def test_ta_only_arm_skips_llm_and_uses_bias(monkeypatch):
    import config
    monkeypatch.setattr(config.settings, "decision_arm", "ta_only", raising=False)
    with patch("agents.nodes.complete", new_callable=AsyncMock) as mock:
        out = await reasoning_node(_state(Bias.BULLISH))
    mock.assert_not_called()
    assert out.trade_signal.action == "LONG"
    assert out.trade_signal.entry == 100.0


@pytest.mark.asyncio
async def test_ta_only_bearish_is_short(monkeypatch):
    import config
    monkeypatch.setattr(config.settings, "decision_arm", "ta_only", raising=False)
    with patch("agents.nodes.complete", new_callable=AsyncMock) as mock:
        out = await reasoning_node(_state(Bias.BEARISH))
    mock.assert_not_called()
    assert out.trade_signal.action == "SHORT"


@pytest.mark.asyncio
async def test_ta_only_neutral_is_hold(monkeypatch):
    import config
    monkeypatch.setattr(config.settings, "decision_arm", "ta_only", raising=False)
    with patch("agents.nodes.complete", new_callable=AsyncMock) as mock:
        out = await reasoning_node(_state(Bias.NEUTRAL))
    mock.assert_not_called()
    assert out.trade_signal.action == "HOLD"
