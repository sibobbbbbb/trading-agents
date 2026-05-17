import dataclasses
from datetime import datetime, timezone

from agents.state import AgentState, TradeSignal, RiskDecision, RiskDecisionStatus
from engines.sentiment_engine import compute_sentiment_signal, update_macro_flag
from engines.ta_engine import compute_ta_signal
from llm.client import complete
from risk.risk_gate import validate
from store.postgres import get_pool
from config import settings


async def ta_node(state: AgentState) -> AgentState:
    if len(state.candles_1h) >= 210:
        state.ta_signal = compute_ta_signal(state.candles_1h)
    return state


async def sentiment_node(state: AgentState) -> AgentState:
    state.sentiment_signal = await compute_sentiment_signal(state.news, state.macro_flag)
    state.macro_flag = update_macro_flag(state.macro_flag, state.sentiment_signal.score)
    return state


async def reasoning_node(state: AgentState) -> AgentState:
    if not state.ta_signal or not state.sentiment_signal:
        state.trade_signal = TradeSignal(action="HOLD", reasoning="insufficient data")
        return state

    @dataclasses.dataclass
    class _Output:
        action: str
        entry: float
        stop_loss: float
        take_profit: float
        confidence: float
        reasoning: str

    prompt = (
        f"You are a crypto trading reasoning engine. Produce a trade decision.\n"
        f"TA bias: {state.ta_signal.bias.value}\n"
        f"TA entry={state.ta_signal.entry:.2f}, SL={state.ta_signal.stop_loss:.2f}, TP={state.ta_signal.take_profit:.2f}\n"
        f"Sentiment score: {state.sentiment_signal.score:.2f} ({state.sentiment_signal.item_count} items)\n"
        f"Macro flag: {state.macro_flag}\n"
        f"action must be LONG, SHORT, or HOLD. confidence is 0.0-1.0.\n"
        f"If HOLD, set entry/stop_loss/take_profit to 0."
    )

    result = await complete(prompt, _Output)
    state.trade_signal = TradeSignal(
        action=result.action,
        entry=result.entry,
        stop_loss=result.stop_loss,
        take_profit=result.take_profit,
        confidence=result.confidence,
        reasoning=result.reasoning,
    )

    if state.trade_signal.confidence < settings.min_signal_confidence:
        state.trade_signal.action = "HOLD"
        state.trade_signal.reasoning += " [confidence below threshold]"

    return state


async def risk_gate_node(state: AgentState) -> AgentState:
    if not state.trade_signal or not state.account:
        state.risk_decision = RiskDecision.reject("missing signal or account")
        return state
    state.risk_decision = validate(state.trade_signal, state.account)
    return state


async def log_node(state: AgentState) -> AgentState:
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_decisions
               (symbol, timestamp, ta_bias, sentiment_score, trade_action,
                signal_confidence, risk_decision, risk_reason, run_mode)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
            state.symbol,
            datetime.now(timezone.utc),
            state.ta_signal.bias.value if state.ta_signal else None,
            state.sentiment_signal.score if state.sentiment_signal else None,
            state.trade_signal.action if state.trade_signal else None,
            state.trade_signal.confidence if state.trade_signal else None,
            state.risk_decision.status if state.risk_decision else None,
            state.risk_decision.reason if state.risk_decision else None,
            state.run_mode,
        )
    return state


async def state_store_node(state: AgentState) -> AgentState:
    return state
