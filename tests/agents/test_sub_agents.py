import asyncio

import pytest

from agents.sub_agents import (
    SubAgentScore,
    clamp,
    aggregate_net,
    onchain_subscore,
    whale_subscore,
    ta_interpreter,
    sentiment_interpreter,
    decision_synthesizer,
)
from engines.types import OnChainSignal, WhaleSignal


class FakeLLM:
    """Stand-in for llm.client.complete: returns a preset object, counts calls."""

    def __init__(self, result):
        self.result = result
        self.calls = 0

    async def __call__(self, prompt, dataclass, role=None, **kwargs):
        self.calls += 1
        return self.result


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _onchain(score):
    return OnChainSignal(premium_skew=0.0, flow_imbalance=0.0, cascade_side="NONE", score=score, trade_count=0)


def _whale(score):
    return WhaleSignal(long_pct=0.5, short_pct=0.5, net_flow_usd=0.0, conviction=0.0, score=score, whale_count=0)


def test_clamp_bounds_value():
    assert clamp(7, -3, 3) == 3
    assert clamp(-9, -2, 2) == -2
    assert clamp(1, -3, 3) == 1


def test_aggregate_net_sums_subagent_scores():
    scores = [SubAgentScore("ta", 3), SubAgentScore("sentiment", -1), SubAgentScore("whale", 2)]
    assert aggregate_net(scores) == 4


def test_onchain_subscore_is_deterministic_passthrough():
    s = onchain_subscore(_onchain(1))
    assert isinstance(s, SubAgentScore)
    assert s.source == "onchain" and s.score == 1


def test_whale_subscore_clamps_to_range():
    assert whale_subscore(_whale(5)).score == 2
    assert whale_subscore(_whale(-5)).score == -2


def test_ta_interpreter_clamps_llm_score():
    fake = FakeLLM(_Obj(score=7, reasoning="strong uptrend"))
    out = asyncio.run(ta_interpreter("TA TEXT", complete_fn=fake))
    assert out.source == "ta"
    assert out.score == 3            # clamped from 7 to the -3..+3 range
    assert fake.calls == 1


def test_sentiment_interpreter_clamps_llm_score():
    fake = FakeLLM(_Obj(score=-5, reasoning="panic"))
    out = asyncio.run(sentiment_interpreter("SENT TEXT", complete_fn=fake))
    assert out.source == "sentiment"
    assert out.score == -2


def test_decision_synthesizer_holds_below_threshold_without_calling_llm():
    fake = FakeLLM(_Obj(action="LONG", confidence=0.9, reasoning="x"))
    scores = [SubAgentScore("ta", 1), SubAgentScore("sentiment", 0)]   # net = 1
    sig = asyncio.run(decision_synthesizer(scores, "ctx", complete_fn=fake, hold_threshold=2))
    assert sig.action == "HOLD"
    assert sig.confidence == pytest.approx(0.20)
    assert fake.calls == 0            # deterministic gate saved the LLM call


def test_decision_synthesizer_calls_llm_above_threshold():
    fake = FakeLLM(_Obj(action="LONG", confidence=0.82, reasoning="aligned"))
    scores = [SubAgentScore("ta", 3), SubAgentScore("whale", 2)]       # net = 5
    sig = asyncio.run(decision_synthesizer(scores, "ctx", complete_fn=fake, hold_threshold=2))
    assert fake.calls == 1
    assert sig.action == "LONG"
    assert sig.confidence == pytest.approx(0.82)
