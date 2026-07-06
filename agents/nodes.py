import logging
from datetime import datetime, timezone

from agents.state import AgentState, TradeSignal, RiskDecision
from engines.signal_source import MarketContext, NullSignalSource, SignalSource
from risk.risk_gate import validate
from store.postgres import get_pool

logger = logging.getLogger(__name__)

# The single pluggable signal source (TASK_REPO_CLEANUP.md §3). Defaults to
# NullSignalSource: the loop runs and logs, but no trade is ever signalled.
# A future validated detector stack is registered via set_signal_source().
_signal_source: SignalSource = NullSignalSource()


def set_signal_source(source: SignalSource) -> None:
    global _signal_source
    _signal_source = source


def get_signal_source() -> SignalSource:
    return _signal_source


async def signal_node(state: AgentState) -> dict:
    context = MarketContext(
        symbol=state.symbol,
        funding_rate=state.funding_rate,
        open_interest=state.open_interest,
        oi_change_pct=state.oi_change_pct,
    )
    signal = _signal_source.compute_signal(state.candles_1h, context)
    if signal is None:
        signal = TradeSignal(
            action="HOLD", confidence=0.0,
            reasoning=f"no signal ({type(_signal_source).__name__})",
        )
    return {"trade_signal": signal}


async def risk_gate_node(state: AgentState) -> AgentState:
    if not state.trade_signal or not state.account:
        state.risk_decision = RiskDecision.reject("missing signal or account")
        return state
    state.risk_decision = validate(state.trade_signal, state.account)
    return state


async def log_node(state: AgentState) -> AgentState:
    # Legacy columns (ta_bias, sentiment_score, decision_arm) are no longer
    # written — see store/postgres.py for the column-retention note.
    pool = await get_pool()
    sig = state.trade_signal
    rd = state.risk_decision
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_decisions
               (symbol, timestamp, trade_action, signal_confidence,
                risk_decision, risk_reason, run_mode)
               VALUES ($1,$2,$3,$4,$5,$6,$7)""",
            state.symbol,
            datetime.now(timezone.utc),
            sig.action if sig else None,
            sig.confidence if sig else None,
            rd.status if rd else None,
            rd.reason if rd else None,
            state.run_mode,
        )
    return state
