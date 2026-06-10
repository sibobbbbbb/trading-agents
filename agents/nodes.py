import dataclasses
import hashlib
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
    sentiment = await compute_sentiment_signal(state.news, state.macro_flag, cache=state.sentiment_cache)
    return {
        "sentiment_signal": sentiment,
        "macro_flag": update_macro_flag(state.macro_flag, sentiment.score, state.fear_greed),
    }


async def reasoning_node(state: AgentState) -> AgentState:
    if not state.ta_signal or not state.sentiment_signal:
        state.trade_signal = TradeSignal(action="HOLD", reasoning="insufficient data")
        return state

    # A/B arm (T7): ta_only derives a deterministic decision from the TA bias + its
    # ATR-sized levels — no LLM call — still passing through the deterministic risk gate.
    if settings.decision_arm == "ta_only":
        ta = state.ta_signal
        action = {"BULLISH": "LONG", "BEARISH": "SHORT"}.get(ta.bias.value, "HOLD")
        state.trade_signal = TradeSignal(
            action=action, entry=ta.entry, stop_loss=ta.stop_loss, take_profit=ta.take_profit,
            confidence=0.70 if action != "HOLD" else 0.30,
            reasoning=f"ta_only arm: bias={ta.bias.value} ADX={ta.adx:.1f}",
        )
        return state

    # Skip LLM call entirely when TA is NEUTRAL and sentiment is weak — saves ~70% of
    # reasoning cost since sideways markets produce no actionable signal anyway.
    from engines.types import Bias
    if state.ta_signal.bias == Bias.NEUTRAL and abs(state.sentiment_signal.score) < 0.4:
        state.trade_signal = TradeSignal(
            action="HOLD", confidence=0.20,
            reasoning=f"TA NEUTRAL ADX={state.ta_signal.adx:.1f} sentiment={state.sentiment_signal.score:+.2f} — skipped LLM",
        )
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
    ta = state.ta_signal

    # On-chain positioning read (OPP-3) — None-guarded so the prompt stays well-formed
    # even when the Hyperliquid fetch degraded.
    oc = state.onchain_signal
    oc_line = (
        f"On-chain (Hyperliquid): taker flow imbalance {oc.flow_imbalance:+.2f} | "
        f"premium skew {oc.premium_skew*100:+.3f}% | cascade {oc.cascade_side} "
        f"(D3 contribution {oc.score:+d})"
        if oc else "On-chain (Hyperliquid): n/a"
    )

    # Smart-money / whale flow (OPP-1) — None-guarded; 'no large prints' reads as neutral.
    wh = state.whale_signal
    wh_line = (
        f"Smart money (Hyperliquid large prints): long {wh.long_pct*100:.0f}% / short "
        f"{wh.short_pct*100:.0f}% | net flow ${wh.net_flow_usd:+,.0f} | {wh.whale_count} whale "
        f"prints (E contribution {wh.score:+d})"
        if wh and wh.whale_count else "Smart money (Hyperliquid large prints): no whale-sized prints in window"
    )

    # Optional NeuroAPI external intelligence (OPP-4) — empty unless a signal was fetched
    # (NEUROAPI_KEY set). Secondary reference only, NOT a scoring component.
    neuro = state.neuro_signal
    neuro_block = (
        "\n=== EXTERNAL INTELLIGENCE (NeuroAPI — SECONDARY reference, not a scoring "
        "component; do not let it override the framework) ===\n"
        f"Composite score: {neuro.score:.0f}/100 | Whale flow: {neuro.whale_flow} | "
        f"Narrative: {neuro.narrative[:200]}\n"
        if neuro else ""
    )

    # ATR-sized order levels (RR 2.1) — give the model the exact pair to copy per side
    sl_dist = max(ta.atr * 1.5, last.close * 0.005)
    long_sl, long_tp = last.close - sl_dist, last.close + sl_dist * 2.1
    short_sl, short_tp = last.close + sl_dist, last.close - sl_dist * 2.1

    # OPP-5: opt-in specialized sub-agent pipeline. Reuses the same deterministic ATR
    # levels; the synthesizer only decides direction/confidence (with a deterministic
    # HOLD gate that skips the LLM when conviction is weak). Monolithic path is default.
    if settings.reasoning_mode == "subagent":
        from agents.sub_agents import run_subagent_pipeline
        levels = {"long": (last.close, long_sl, long_tp), "short": (last.close, short_sl, short_tp)}
        try:
            state.trade_signal = await run_subagent_pipeline(
                state, levels, hold_threshold=settings.subagent_hold_threshold)
        except Exception as e:
            logger.warning("sub-agent pipeline failed: %s — defaulting to HOLD", e)
            state.trade_signal = TradeSignal(action="HOLD", reasoning=f"sub-agent error: {type(e).__name__}")
            return state
        if state.trade_signal.confidence < settings.min_signal_confidence:
            state.trade_signal.action = "HOLD"
            state.trade_signal.reasoning += " [confidence below threshold]"
        return state

    prompt = (
        "=== PERSONA ===\n"
        "You are a decisive, professional perpetual-futures momentum trader specializing in HYPE "
        "(Hyperliquid). Your edge is entering high-probability trend continuations EARLY. Standing "
        "flat in a clean trend is a costly mistake with negative expectancy — do not HOLD out of "
        "habit. Take the trade whenever the scoring framework clears the threshold.\n\n"
        "=== MARKET DATA ===\n"
        f"Price: {last.close:.4f} | 24h range: {range_24h/last.close*100:.2f}%\n"
        f"Trend(SMA5 vs SMA20): {trend} | price {pct_from_sma20:+.2f}% vs SMA20\n"
        f"EMA9={ta.ema9:.4f} EMA21={ta.ema21:.4f} EMA200={ta.ema200:.4f}\n"
        f"RSI14={ta.rsi:.1f} | MACD_hist={ta.macd_hist:+.5f} | ADX={ta.adx:.1f} | "
        f"ATR={ta.atr:.4f} | Vol/AvgVol={ta.volume_ratio:.2f}x\n"
        f"TA bias: {ta.bias.value} | Support={ta.support:.4f} Resistance={ta.resistance:.4f}\n\n"
        "=== SENTIMENT & POSITIONING ===\n"
        f"News sentiment: {state.sentiment_signal.score:+.2f} ({state.sentiment_signal.item_count} items)\n"
        f"Funding rate (Binance): {state.funding_rate*100:+.4f}% / interval\n"
        f"Funding rate (HyperLiquid): {state.hl_funding_rate*100:+.4f}% | HL-Binance spread: {state.hl_funding_spread*100:+.4f}%\n"
        f"Open interest (Binance): {state.open_interest:.0f} ({state.oi_change_pct:+.2f}% vs last cycle) | "
        f"HL OI: {state.hl_open_interest:.0f}\n"
        f"{oc_line}\n"
        f"{wh_line}\n"
        f"Macro flag: {state.macro_flag} | Rates regime: {state.macro_regime} | Daily PnL: {daily_dd:+.2f}%\n"
        f"Realised vol (annual): {state.realized_vol*100:.0f}% | 95% VaR (1h): {state.var_95*100:.2f}%\n"
        f"Fear & Greed Index: {state.fear_greed}/100 ({state.fear_greed_class}) — broad crypto risk appetite\n"
        f"{neuro_block}\n"
        "=== SCORING FRAMEWORK — compute a NET directional score (-10..+10) ===\n"
        "Sum five components (positive = long-side, negative = short-side):\n"
        "A) TREND (-3..+3): +3 if price>EMA200 & EMA9>EMA21 & ADX>=25; +1.5 partial alignment; "
        "0 if ADX<20 (chop). Mirror for downtrend.\n"
        "B) MOMENTUM (-3..+3): sign from MACD_hist; full magnitude when RSI agrees; if RSI>78 or "
        "RSI<22 treat as exhaustion and halve or flip.\n"
        "C) SENTIMENT (-2..+2): round(sentiment*2). Treat the Fear & Greed Index as a "
        "CONTRARIAN modifier on extremes: EXTREME_GREED = crowded, reversal/long-exhaustion "
        "risk (do not add to a long score, lean cautious); EXTREME_FEAR = capitulation, "
        "bounce risk (do not add to a short score). FEAR/GREED/NEUTRAL: no adjustment.\n"
        "D) POSITIONING (-3..+3): D1 OI rising WITH the price trend = +/-1 confirmation. D2 funding "
        ">+0.05%/interval = crowded longs (subtract from a long score, squeeze risk); negative "
        "funding in an uptrend = short-squeeze fuel (add to a long score); HL-Binance funding "
        "spread strongly positive = HyperLiquid crowd extra long (more squeeze risk for longs), "
        "strongly negative = extra squeeze fuel for longs. D3 on-chain cascade (Hyperliquid taker "
        "flow, shown above): add its D3 contribution directly — +1 short-squeeze (bullish), "
        "-1 long-cascade (bearish), 0 none.\n"
        "E) SMART MONEY (-2..+2): large-trader (whale) flow from Hyperliquid prints, shown "
        "above. Add its E contribution directly — +2 large traders net long >65%, +1 net long "
        "55-65%, 0 mixed / no whale prints, -1 net short 55-65%, -2 net short >65%.\n\n"
        "=== DECISION THRESHOLDS ===\n"
        "NET >= +4 -> LONG | NET <= -4 -> SHORT | otherwise HOLD.\n"
        "On HOLD you MUST name the single component that fell short (e.g. 'ADX 14<20, no trend').\n"
        "confidence = min(0.95, 0.50 + 0.06*abs(NET)); on HOLD set confidence=0.30.\n\n"
        "=== RISK OVERRIDES ===\n"
        "- macro_flag=HIGH_RISK = elevated volatility / extreme fear: it does NOT block SHORTs; "
        "for a LONG require NET>=+5 instead of +4.\n"
        "- macro_flag=CAUTION_GREED = extreme-greed regime (Fear & Greed > 80): reversal / "
        "long-exhaustion risk — for a LONG require NET>=+5 instead of +4; SHORTs unaffected.\n"
        "- Rates regime=RISK_OFF (policy tightening, risk-off backdrop): for a LONG require NET>=+5; "
        "SHORTs unaffected. RISK_ON / NEUTRAL: no change.\n"
        "- If 95% VaR(1h) exceeds the stop-distance %, the stop sits inside one-bar noise — only "
        "trade if abs(NET)>=6 (whipsaw risk).\n"
        "- Daily PnL <= -3%: only trade if abs(NET)>=6.\n\n"
        "=== ORDER LEVELS (copy the pair matching your action) ===\n"
        f"LONG : entry={last.close:.4f} stop_loss={long_sl:.4f} take_profit={long_tp:.4f}\n"
        f"SHORT: entry={last.close:.4f} stop_loss={short_sl:.4f} take_profit={short_tp:.4f}\n"
        "HOLD : entry=0 stop_loss=0 take_profit=0\n\n"
        "Reason step by step through A,B,C,D, sum to NET, then output the decision."
    )

    audit: dict = {}
    try:
        result = await complete(prompt, _Output, role="reasoning", audit=audit)
        state.trade_signal = TradeSignal(
            action=result.action,
            entry=result.entry,
            stop_loss=result.stop_loss,
            take_profit=result.take_profit,
            confidence=result.confidence,
            reasoning=result.reasoning,
        )
        state.decision_audit = {
            "prompt": prompt,
            "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
            "raw_response": audit.get("raw_response"),
            "model": audit.get("model"),
        }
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
    now = datetime.now(timezone.utc)
    sig = state.trade_signal
    rd = state.risk_decision
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_decisions
               (symbol, timestamp, ta_bias, sentiment_score, trade_action,
                signal_confidence, risk_decision, risk_reason, run_mode, decision_arm)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
            state.symbol,
            now,
            state.ta_signal.bias.value if state.ta_signal else None,
            state.sentiment_signal.score if state.sentiment_signal else None,
            sig.action if sig else None,
            sig.confidence if sig else None,
            rd.status if rd else None,
            rd.reason if rd else None,
            state.run_mode,
            settings.decision_arm,
        )
        # Replayable audit trail (T6): exact prompt + raw LLM response + parsed signal
        # + resulting risk decision. Only written when the LLM reasoning path ran.
        if state.decision_audit:
            a = state.decision_audit
            await conn.execute(
                """INSERT INTO decision_audit
                   (symbol, timestamp, prompt_hash, prompt, raw_response, model,
                    trade_action, entry, stop_loss, take_profit, signal_confidence,
                    risk_decision, risk_reason, position_size, leverage, decision_arm, run_mode)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17)""",
                state.symbol, now,
                a.get("prompt_hash"), a.get("prompt"), a.get("raw_response"), a.get("model"),
                sig.action if sig else None,
                sig.entry if sig else None,
                sig.stop_loss if sig else None,
                sig.take_profit if sig else None,
                sig.confidence if sig else None,
                rd.status if rd else None,
                rd.reason if rd else None,
                rd.position_size if rd else None,
                rd.leverage if rd else None,
                settings.decision_arm,
                state.run_mode,
            )
    return state


async def state_store_node(state: AgentState) -> AgentState:
    return state
