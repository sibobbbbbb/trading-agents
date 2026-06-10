"""Specialized sub-agent reasoning (OPP-5, Nevron-inspired).

The monolithic reasoning_node does five jobs in one LLM call. This module splits the
domain interpretation into small, independently testable sub-agents, each scoped to one
signal, plus a final synthesizer that combines their scores into a TradeSignal:

    [ta_interpreter]        -> SubAgentScore(-3..+3)   (LLM)
    [sentiment_interpreter] -> SubAgentScore(-2..+2)   (LLM)
    [onchain_subscore]      -> SubAgentScore(-3..+3)   (deterministic passthrough)
    [whale_subscore]        -> SubAgentScore(-2..+2)   (deterministic passthrough)
                 |
    [decision_synthesizer]  -> TradeSignal (LONG/SHORT/HOLD + confidence)

Benefits: shorter per-agent prompts (cheaper), independent auditing/testing, and a
deterministic gate that returns HOLD WITHOUT an LLM call when conviction is clearly weak
(|net| < threshold) — the synthesizer only burns a token when the signal is actionable.

This path is opt-in (config reasoning_mode="subagent"); the monolithic path remains the
default so existing behaviour is unchanged. The LLM client is imported lazily / injected
(complete_fn) so the pure logic stays testable without the litellm dependency.
"""
from __future__ import annotations

from dataclasses import dataclass

from agents.state import TradeSignal


@dataclass
class SubAgentScore:
    source: str            # "ta" | "sentiment" | "onchain" | "whale"
    score: int             # clamped to the source's range
    reasoning: str = ""


@dataclass
class _LLMScore:
    score: float
    reasoning: str = ""


@dataclass
class _SynthOut:
    action: str
    confidence: float
    reasoning: str = ""


def clamp(value: float, lo: int, hi: int) -> int:
    """Round and bound a (possibly out-of-range) model score to [lo, hi]."""
    return max(lo, min(hi, int(round(value))))


def aggregate_net(scores: list[SubAgentScore]) -> int:
    """Sum the sub-agent scores into the NET directional score."""
    return sum(s.score for s in scores)


def _resolve_complete(complete_fn):
    """Return the injected completion fn, or lazily import the real one. The lazy import
    keeps llm.client (and litellm) off the import path for tests, which always inject."""
    if complete_fn is not None:
        return complete_fn
    from llm.client import complete
    return complete


# ── Deterministic sub-agents (no LLM) ───────────────────────────────────────────

def onchain_subscore(signal) -> SubAgentScore:
    """On-chain cascade score is already deterministic (OPP-3) — pass it through."""
    score = signal.score if signal else 0
    detail = signal.cascade_side if signal else "NONE"
    return SubAgentScore("onchain", clamp(score, -3, 3), f"cascade {detail}")


def whale_subscore(signal) -> SubAgentScore:
    """Whale flow score is already deterministic (OPP-1) — pass it through."""
    score = signal.score if signal else 0
    detail = f"long {signal.long_pct*100:.0f}%" if signal else "no whales"
    return SubAgentScore("whale", clamp(score, -2, 2), detail)


# ── LLM sub-agents ──────────────────────────────────────────────────────────────

_TA_PROMPT = (
    "You are a TA interpreter sub-agent. Score ONLY the technical setup for HYPE perps as "
    "an integer -3..+3 (positive = long-side). +3 strong aligned uptrend (price>EMA200, "
    "EMA9>EMA21, ADX>=25, MACD up); -3 the mirror downtrend; 0 chop (ADX<20). Treat RSI>78 "
    "/ RSI<22 as exhaustion and halve or flip. Output score + one-line reasoning.\n\n"
)

_SENT_PROMPT = (
    "You are a sentiment interpreter sub-agent. Score ONLY news/social sentiment for HYPE "
    "as an integer -2..+2 (positive = bullish). Use the Fear & Greed extreme as a contrarian "
    "cap: don't add to a long on EXTREME_GREED, nor to a short on EXTREME_FEAR. Output score "
    "+ one-line reasoning.\n\n"
)


async def ta_interpreter(ta_text: str, *, complete_fn=None) -> SubAgentScore:
    fn = _resolve_complete(complete_fn)
    result = await fn(_TA_PROMPT + ta_text, _LLMScore, role="sentiment")
    return SubAgentScore("ta", clamp(result.score, -3, 3), getattr(result, "reasoning", ""))


async def sentiment_interpreter(sentiment_text: str, *, complete_fn=None) -> SubAgentScore:
    fn = _resolve_complete(complete_fn)
    result = await fn(_SENT_PROMPT + sentiment_text, _LLMScore, role="sentiment")
    return SubAgentScore("sentiment", clamp(result.score, -2, 2), getattr(result, "reasoning", ""))


# ── Synthesizer ─────────────────────────────────────────────────────────────────

def _synth_prompt(scores: list[SubAgentScore], net: int, context_text: str) -> str:
    breakdown = "\n".join(f"  {s.source}: {s.score:+d} ({s.reasoning})" for s in scores)
    return (
        "You are the decision synthesizer. The specialist sub-agents scored each domain:\n"
        f"{breakdown}\n"
        f"NET = {net}.\n"
        f"{context_text}\n"
        "Decide the trade: NET >= +4 -> LONG, NET <= -4 -> SHORT, otherwise HOLD. "
        "confidence = min(0.95, 0.50 + 0.06*abs(NET)); on HOLD confidence=0.30. "
        "Output action (LONG/SHORT/HOLD), confidence, and a one-line reasoning that names "
        "the decisive sub-agent(s)."
    )


async def decision_synthesizer(
    scores: list[SubAgentScore], context_text: str = "", *, complete_fn=None, hold_threshold: int = 2
) -> TradeSignal:
    """Combine sub-agent scores into a TradeSignal. Deterministic gate first: if |net| is
    below threshold the outcome is clearly HOLD, so return it WITHOUT an LLM call."""
    net = aggregate_net(scores)
    if abs(net) < hold_threshold:
        return TradeSignal(action="HOLD", confidence=0.20,
                           reasoning=f"sub-agent net={net} below threshold — HOLD (no LLM)")
    fn = _resolve_complete(complete_fn)
    result = await fn(_synth_prompt(scores, net, context_text), _SynthOut, role="reasoning")
    return TradeSignal(action=result.action, confidence=result.confidence,
                       reasoning=getattr(result, "reasoning", ""))


async def run_subagent_pipeline(state, levels: dict, *, complete_fn=None, hold_threshold: int = 2) -> TradeSignal:
    """Orchestrate the sub-agents end-to-end for reasoning_node. `levels` carries the
    precomputed ATR-sized order levels as {"long": (entry, sl, tp), "short": (...)} so the
    synthesizer only decides direction/confidence while levels stay deterministic."""
    import asyncio

    ta = state.ta_signal
    sent = state.sentiment_signal
    ta_text = (
        f"bias={ta.bias.value} EMA9={ta.ema9:.4f} EMA21={ta.ema21:.4f} EMA200={ta.ema200:.4f} "
        f"RSI={ta.rsi:.1f} MACD_hist={ta.macd_hist:+.5f} ADX={ta.adx:.1f}"
    )
    sent_text = (
        f"news sentiment={sent.score:+.2f} ({sent.item_count} items) | "
        f"Fear&Greed={state.fear_greed}/100 ({state.fear_greed_class})"
    )
    ta_score, sent_score = await asyncio.gather(
        ta_interpreter(ta_text, complete_fn=complete_fn),
        sentiment_interpreter(sent_text, complete_fn=complete_fn),
    )
    scores = [ta_score, sent_score, onchain_subscore(state.onchain_signal), whale_subscore(state.whale_signal)]
    context_text = (
        f"funding={state.funding_rate*100:+.4f}% OI_change={state.oi_change_pct:+.2f}% "
        f"macro={state.macro_flag}/{state.macro_regime}"
    )
    decision = await decision_synthesizer(scores, context_text, complete_fn=complete_fn, hold_threshold=hold_threshold)
    if decision.action == "LONG":
        decision.entry, decision.stop_loss, decision.take_profit = levels["long"]
    elif decision.action == "SHORT":
        decision.entry, decision.stop_loss, decision.take_profit = levels["short"]
    return decision
