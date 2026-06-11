import asyncio
import json
import logging
from datetime import datetime, timezone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

from agents.graph import build_graph
from agents.state import AgentState, RiskDecisionStatus
from api.telegram import (notify_restart, notify_trade_opened,
                           notify_trade_closed, notify_halt, notify_decision,
                           notify_error)
from api.telegram_bot import run_bot
from config import settings
from execution.order_executor import execute_order, fetch_account_state, fetch_market_context
from execution.paper_broker import PaperBroker
from execution.sl_tp_manager import attach_sl_tp, monitor_position
from backtest.friction import bps_to_frac
from engines.onchain_engine import build_onchain_signal, neutral_onchain_signal
from engines.neuroapi_engine import fetch_neuro_signal
from engines.whale_engine import build_whale_signal, neutral_whale_signal
from ingestion.bootstrap import bootstrap_ohlcv
from ingestion.fear_greed import classify_fear_greed, fetch_fear_greed
from ingestion.fred import fetch_macro_regime
from ingestion.hyperliquid import coin_from_symbol, fetch_hyperliquid_context, funding_spread
from ingestion.live_source import LiveDataSource
from ingestion.news_poller import poll_news
from ingestion.ws_client import run_ws_client
from monitoring.attribution import ta_bias_to_score
from monitoring.metrics import (signals_total, risk_rejections_total,
                                 open_position, equity_usdt, graph_latency_seconds,
                                 hl_funding_spread_gauge, hl_open_interest_gauge,
                                 realized_vol_gauge, var_95_gauge, fear_greed_gauge,
                                 onchain_flow_imbalance_gauge, onchain_cascade_score_gauge,
                                 whale_score_gauge, whale_net_flow_gauge)
from risk.volatility import log_returns, parametric_var, realized_volatility
from store.postgres import create_tables
from store.redis_client import get_redis

TICK_INTERVAL = 300  # seconds; 1h candles don't change meaningfully per-minute


def _paper_slip() -> float:
    return bps_to_frac(settings.backtest_slippage_bps) if settings.backtest_enable_slippage else 0.0


async def _get_macro_regime(redis) -> str:
    """FRED macro regime, cached in Redis (FRED data is daily so we refresh every
    settings.fred_refresh_seconds). Degrades to NEUTRAL on any failure / no API key."""
    cached = await redis.get("market:macro_regime")
    if cached:
        return cached
    regime = "NEUTRAL"
    try:
        res = await fetch_macro_regime(settings.fred_api_key)
        regime = res.get("regime", "NEUTRAL")
    except Exception as e:
        logger.warning("macro regime fetch failed: %s — NEUTRAL", e)
    await redis.setex("market:macro_regime", settings.fred_refresh_seconds, regime)
    return regime


async def _get_fear_greed(redis) -> tuple[int, str]:
    """Crypto Fear & Greed Index, cached in Redis (index updates ~daily so we refresh
    every settings.fear_greed_refresh_seconds). Degrades to (50, 'NEUTRAL') on any
    failure / when disabled — never blocks a cycle."""
    if not settings.fear_greed_enabled:
        return 50, "NEUTRAL"
    cached = await redis.get("market:fear_greed")
    if cached:
        try:
            value = int(cached)
            return value, classify_fear_greed(value)
        except (TypeError, ValueError):
            pass
    fng = await fetch_fear_greed()
    if not fng:
        return 50, "NEUTRAL"
    value = fng["value"]
    await redis.setex("market:fear_greed", settings.fear_greed_refresh_seconds, str(value))
    return value, classify_fear_greed(value)


async def _store_attribution(redis, symbol, ta_signal, sentiment_signal, onchain, whale,
                             fear_greed_value, trade_signal=None) -> None:
    """Persist the component scores present at entry to Redis (OPP-6) so the close path
    (_record_closed_trade) can link them to the realised trade via signal_attribution.
    net_score is the deterministic component sum (the LLM's exact NET is not exported);
    llm_confidence/trade_action capture the decision the model actually produced (GATE 4).
    Degrade-safe — never blocks an open."""
    try:
        ta_bias = ta_signal.bias.value if ta_signal else None
        ta_score = ta_bias_to_score(ta_bias)
        sent = sentiment_signal.score if sentiment_signal else 0.0
        whale_score = whale.score if whale else 0
        onchain_score = onchain.score if onchain else 0
        payload = {
            "ta_bias": ta_bias,
            "ta_score": ta_score,
            "sentiment_score": sent,
            "whale_score": whale_score,
            "onchain_score": onchain_score,
            "fear_greed_value": fear_greed_value,
            "net_score": ta_score + int(round(sent * 2)) + whale_score + onchain_score,
            "llm_confidence": trade_signal.confidence if trade_signal else None,
            "trade_action": trade_signal.action if trade_signal else None,
            "decision_arm": settings.decision_arm,
        }
        await redis.set(f"attribution:{symbol}", json.dumps(payload))
    except Exception as e:
        logger.warning("store attribution failed: %s", e)


async def run_agent_loop(source: LiveDataSource, news_queue: asyncio.Queue) -> None:
    graph = build_graph()
    redis = await get_redis()

    while True:
        await asyncio.sleep(TICK_INTERVAL)

        candles_1h = await source.get_candles(settings.trading_symbol, "1h", 250)
        if len(candles_1h) < 210:
            continue

        # Skip kalau candle terbaru sudah basi (>3 jam) — feed WS mungkin putus.
        # Mencegah TA menganalisa harga lama lalu order dengan entry/SL/TP melenceng.
        last_age = (datetime.now(timezone.utc) - candles_1h[-1].open_time).total_seconds()
        if last_age > 3 * 3600:
            logger.warning(
                "Candle 1h stale (%.0f menit) — WS belum reconnect, coba REST bootstrap fallback",
                last_age / 60,
            )
            try:
                await bootstrap_ohlcv(settings.trading_symbol, ["1h"], limit=250)
                candles_1h = await source.get_candles(settings.trading_symbol, "1h", 250)
                if candles_1h:
                    last_age = (datetime.now(timezone.utc) - candles_1h[-1].open_time).total_seconds()
            except Exception as e:
                logger.warning("REST bootstrap fallback gagal: %s", e)
            if last_age > 3 * 3600:
                logger.warning("Candle masih stale setelah REST fallback — skip cycle")
                continue
            logger.info("REST fallback berhasil — candle segar, lanjut cycle")

        news: list = []
        while not news_queue.empty():
            news.append(await news_queue.get())

        macro_flag = await redis.get("agent:macro_flag") or "NORMAL"
        pos_raw = await redis.get(f"position:{settings.trading_symbol}")
        streak_raw = await redis.get("agent:loss_streak")
        streak = int(streak_raw) if streak_raw else 0

        if settings.run_mode == "paper":
            broker = PaperBroker(redis, _paper_slip(), settings.paper_initial_balance)
            account = await broker.account_state(
                open_positions=1 if pos_raw else 0, consecutive_losses=streak)
        else:
            try:
                account = await fetch_account_state()
            except Exception as e:
                logger.warning("fetch_account_state failed: %s — skipping cycle", e)
                continue
            if pos_raw:
                account.open_positions = 1
            account.consecutive_losses = streak

        try:
            mkt = await fetch_market_context()
        except Exception as e:
            logger.warning("fetch_market_context failed: %s — using zeros", e)
            mkt = {"funding_rate": 0.0, "open_interest": 0.0}
        oi_change_pct = 0.0
        prev_oi_raw = await redis.get("market:prev_oi")
        if prev_oi_raw:
            try:
                prev_oi = float(prev_oi_raw)
                if prev_oi > 0:
                    oi_change_pct = (mkt["open_interest"] - prev_oi) / prev_oi * 100
            except (TypeError, ValueError):
                pass
        if mkt["open_interest"] > 0:
            await redis.set("market:prev_oi", mkt["open_interest"])

        # External advisory context (FinceptTerminal-inspired): HyperLiquid venue
        # positioning, FRED macro regime, and realised vol / VaR from the 1h closes.
        # All degrade safely and only inform reasoning — they never gate an order.
        hl = {"funding_rate": 0.0, "open_interest": 0.0, "mark_price": 0.0}
        if settings.hyperliquid_enabled:
            hl = await fetch_hyperliquid_context(coin_from_symbol(settings.trading_symbol))
        hl_spread = funding_spread(hl["funding_rate"], mkt["funding_rate"])
        macro_regime = await _get_macro_regime(redis)
        closes = [c.close for c in candles_1h]
        rvol = realized_volatility(closes)
        var95 = parametric_var(log_returns(closes), confidence=0.95)
        fear_greed_value, fear_greed_class = await _get_fear_greed(redis)
        # On-chain taker flow + premium skew from HYPE's own DEX (OPP-3). Degrades to a
        # neutral signal on any failure; advisory only — never gates an order.
        onchain = neutral_onchain_signal()
        if settings.onchain_enabled:
            try:
                onchain = await build_onchain_signal(settings.trading_symbol)
            except Exception as e:
                logger.warning("build_onchain_signal failed: %s — neutral", e)
        # Whale / smart-money large prints from HYPE's own DEX (OPP-1). Degrades to a
        # neutral signal on any failure; advisory only — never gates an order.
        whale = neutral_whale_signal()
        if settings.whale_enabled:
            try:
                whale = await build_whale_signal(settings.trading_symbol, settings.whale_min_notional)
            except Exception as e:
                logger.warning("build_whale_signal failed: %s — neutral", e)
        # Optional NeuroAPI external intelligence (OPP-4) — None unless NEUROAPI_KEY set;
        # secondary advisory context only, never gates an order.
        neuro = await fetch_neuro_signal(settings.trading_symbol)
        hl_funding_spread_gauge.set(hl_spread)
        hl_open_interest_gauge.set(hl["open_interest"])
        realized_vol_gauge.set(rvol)
        var_95_gauge.set(var95)
        fear_greed_gauge.set(fear_greed_value)
        onchain_flow_imbalance_gauge.set(onchain.flow_imbalance)
        onchain_cascade_score_gauge.set(onchain.score)
        whale_score_gauge.set(whale.score)
        whale_net_flow_gauge.set(whale.net_flow_usd)

        state = AgentState(
            symbol=settings.trading_symbol,
            candles_1h=candles_1h,
            news=news,
            account=account,
            macro_flag=macro_flag,
            funding_rate=mkt["funding_rate"],
            open_interest=mkt["open_interest"],
            oi_change_pct=oi_change_pct,
            run_mode=settings.run_mode,
            hl_funding_rate=hl["funding_rate"],
            hl_open_interest=hl["open_interest"],
            hl_funding_spread=hl_spread,
            macro_regime=macro_regime,
            realized_vol=rvol,
            var_95=var95,
            fear_greed=fear_greed_value,
            fear_greed_class=fear_greed_class,
            onchain_signal=onchain,
            whale_signal=whale,
            neuro_signal=neuro,
        )

        with graph_latency_seconds.time():
            result = await graph.ainvoke(state)

        # LangGraph 0.2.x may return dict or dataclass — normalize
        trade_signal = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal
        risk_decision = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision

        ta_signal = result.get("ta_signal") if isinstance(result, dict) else getattr(result, "ta_signal", None)
        sentiment_signal = result.get("sentiment_signal") if isinstance(result, dict) else getattr(result, "sentiment_signal", None)

        if trade_signal:
            signals_total.labels(action=trade_signal.action).inc()
            logger.info(
                "cycle: action=%s confidence=%.0f%% risk=%s reason=%s | ta_bias=%s sentiment=%.2f",
                trade_signal.action,
                (trade_signal.confidence or 0) * 100,
                risk_decision.status if risk_decision else "N/A",
                risk_decision.reason[:50] if risk_decision else "N/A",
                ta_signal.bias.value if ta_signal else "N/A",
                sentiment_signal.score if sentiment_signal else 0.0,
            )

        if trade_signal and risk_decision:
            await notify_decision(
                trade_signal.action, trade_signal.confidence,
                trade_signal.reasoning,
                getattr(risk_decision.status, 'value', str(risk_decision.status)),
                risk_decision.reason,
            )

        if risk_decision:
            if risk_decision.status == RiskDecisionStatus.APPROVE:
                sig = trade_signal
                if settings.run_mode == "paper":
                    # Virtual fill — NEVER touches a real order endpoint.
                    broker = PaperBroker(redis, _paper_slip(), settings.paper_initial_balance)
                    mark = candles_1h[-1].close
                    pos = await broker.open(sig, risk_decision.position_size, mark)
                    open_position.set(1)
                    await notify_trade_opened(
                        settings.trading_symbol, sig.action,
                        pos["entry"], pos["stop_loss"], pos["take_profit"],
                        risk_decision.position_size,
                    )
                    await _store_attribution(redis, settings.trading_symbol, ta_signal,
                                             sentiment_signal, onchain, whale, fear_greed_value, sig)
                else:
                    # Layer-b: write placeholder BEFORE sending the order so any
                    # concurrent cycle (or second container) reads open_positions=1
                    # and skips. attach_sl_tp() overwrites with real fill data on
                    # success; on failure the placeholder is deleted in the finally.
                    _pos_key = f"position:{settings.trading_symbol}"
                    await redis.set(_pos_key, json.dumps({
                        "symbol": settings.trading_symbol,
                        "action": sig.action,
                        "entry": sig.entry,
                        "stop_loss": sig.stop_loss,
                        "take_profit": sig.take_profit,
                        "size": risk_decision.position_size,
                        "entry_time": datetime.now(timezone.utc).isoformat(),
                        "native_protected": False,
                        "placeholder": True,
                    }), ex=120)
                    filled = None
                    try:
                        filled = await execute_order(sig, risk_decision.position_size, risk_decision.leverage)
                    except Exception as e:
                        logger.error("execute_order failed: %s", e)
                        await notify_error("execute_order", str(e))
                    finally:
                        if not filled:
                            await redis.delete(_pos_key)
                    if filled:
                        try:
                            await attach_sl_tp(sig, filled["filled"], filled["average"])
                        except Exception as e:
                            logger.error("attach_sl_tp failed: %s", e)
                        open_position.set(1)
                        await notify_trade_opened(
                            settings.trading_symbol, sig.action,
                            sig.entry, sig.stop_loss, sig.take_profit,
                            risk_decision.position_size,
                        )
                        await _store_attribution(redis, settings.trading_symbol, ta_signal,
                                                 sentiment_signal, onchain, whale, fear_greed_value, sig)
            elif risk_decision.status == RiskDecisionStatus.HALT:
                await notify_halt(risk_decision.reason)
            else:
                risk_rejections_total.labels(reason=risk_decision.reason[:30]).inc()

        equity_usdt.set(account.total_equity_usdt)


async def on_position_close(pos: dict, exit_price: float) -> None:
    entry, size = pos["entry"], pos["size"]
    pnl = (exit_price - entry) * size if pos["action"] == "LONG" else (entry - exit_price) * size
    pnl_pct = pnl / (entry * size)
    open_position.set(0)
    await notify_trade_closed(settings.trading_symbol, exit_price, pnl, pnl_pct)

    # Consecutive-loss circuit breaker: a win resets the streak; a loss extends it and,
    # once it reaches the profile threshold, sets the kill switch (manual /resume required).
    redis = await get_redis()
    if pnl < 0:
        streak = await redis.incr("agent:loss_streak")
        max_losses = settings.active_risk_profile.max_consecutive_losses
        if streak >= max_losses:
            await redis.set("agent:kill_switch", "1")
            logger.warning("Loss streak %d >= %d — auto-halt (kill switch ON)", streak, max_losses)
            await notify_halt(
                f"Loss streak {streak} reached — auto-halt. Send /resume to continue."
            )
    else:
        await redis.delete("agent:loss_streak")


async def main() -> None:
    p = settings.active_risk_profile
    logger.info(
        "Run mode: %s | Decision arm: %s | Risk profile: %s "
        "(max_loss=%.0f%%/trade, max_lev=%dx, max_daily_dd=%.0f%%, loss_streak_halt=%d)",
        settings.run_mode.upper(), settings.decision_arm, settings.risk_profile,
        p.max_loss_per_trade * 100, p.max_leverage,
        p.max_daily_drawdown * 100, p.max_consecutive_losses,
    )
    await create_tables()
    await bootstrap_ohlcv(settings.trading_symbol, ["1h", "1m"], limit=250)
    await notify_restart()
    news_queue: asyncio.Queue = asyncio.Queue()
    source = LiveDataSource()
    await asyncio.gather(
        run_ws_client(settings.trading_symbol, testnet=settings.exchange_testnet),
        poll_news(settings.trading_symbol, news_queue),
        run_agent_loop(source, news_queue),
        monitor_position(on_position_close),
        run_bot(),
    )


if __name__ == "__main__":
    asyncio.run(main())
