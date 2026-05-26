import dataclasses
import logging
from datetime import datetime, timezone

from agents.state import AgentState, TradeSignal, RiskDecision, RiskDecisionStatus
from engines.sentiment_engine import compute_sentiment_signal, update_macro_flag
from engines.ta_engine import compute_ta_signal
from llm.client import complete
from risk.risk_gate import validate
from store.postgres import get_pool
from config import settings

logger = logging.getLogger(__name__)


async def ta_node(state: AgentState) -> dict:
    if len(state.candles_1h) >= 210:
        return {"ta_signal": compute_ta_signal(state.candles_1h)}
    return {}


async def sentiment_node(state: AgentState) -> dict:
    sentiment = await compute_sentiment_signal(state.news, state.macro_flag)
    return {
        "sentiment_signal": sentiment,
        "macro_flag": update_macro_flag(state.macro_flag, sentiment.score),
    }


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

    candles = state.candles_1h
    last = candles[-1]
    recent_24 = candles[-24:]
    range_24h = max(c.high for c in recent_24) - min(c.low for c in recent_24)
    sma_5 = sum(c.close for c in candles[-5:]) / 5
    sma_20 = sum(c.close for c in candles[-20:]) / 20
    trend = "uptrend" if sma_5 > sma_20 else "downtrend"
    pct_from_sma20 = (last.close - sma_20) / sma_20 * 100
    daily_dd = state.account.daily_pnl_pct * 100 if state.account else 0.0

    prompt = (
        f"You are a disciplined crypto trader. Only enter trades with high-confidence setups.\n\n"
        f"=== MARKET CONTEXT ===\n"
        f"Current price: {last.close:.2f}\n"
        f"24h range: {range_24h:.2f} ({range_24h/last.close*100:.2f}% volatility)\n"
        f"Trend: {trend} (SMA5={sma_5:.2f}, SMA20={sma_20:.2f}, price {pct_from_sma20:+.2f}% vs SMA20)\n\n"
        f"=== TA SIGNAL ===\n"
        f"Bias: {state.ta_signal.bias.value}\n"
        f"Entry={state.ta_signal.entry:.2f}, SL={state.ta_signal.stop_loss:.2f}, TP={state.ta_signal.take_profit:.2f}\n\n"
        f"=== SENTIMENT & RISK ===\n"
        f"Sentiment score: {state.sentiment_signal.score:.2f} ({state.sentiment_signal.item_count} items)\n"
        f"Macro flag: {state.macro_flag}\n"
        f"Daily PnL: {daily_dd:+.2f}%\n\n"
        f"=== DECISION RULES ===\n"
        f"1. action: LONG, SHORT, or HOLD\n"
        f"2. confidence: 0.0-1.0. Use HIGH (>0.75) only when TA bias aligns with trend AND sentiment doesn't contradict.\n"
        f"3. If macro_flag is HIGH_RISK, prefer HOLD.\n"
        f"4. If daily PnL is below -3%, prefer HOLD to preserve capital.\n"
        f"5. TA bias against trend = LOW confidence (<0.6) unless reversal pattern is strong.\n"
        f"6. If HOLD, set entry/stop_loss/take_profit to 0.\n"
        f"7. Use TA's entry/SL/TP values when LONG/SHORT.\n"
    )

    try:
        result = await complete(
            prompt, _Output,
            model=settings.reasoning_llm_model or None,
        )
        state.trade_signal = TradeSignal(
            action=result.action,
            entry=result.entry,
            stop_loss=result.stop_loss,
            take_profit=result.take_profit,
            confidence=result.confidence,
            reasoning=result.reasoning,
        )
    except Exception as e:
        logger.warning("reasoning_node LLM call failed: %s — defaulting to HOLD", e)
        state.trade_signal = TradeSignal(action="HOLD", reasoning=f"LLM error: {type(e).__name__}")
        return state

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
