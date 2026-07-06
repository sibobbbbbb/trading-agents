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
from ingestion.bootstrap import bootstrap_ohlcv
from ingestion.live_source import LiveDataSource
from ingestion.ws_client import run_ws_client
from monitoring.metrics import (signals_total, risk_rejections_total,
                                 open_position, equity_usdt, graph_latency_seconds,
                                 realized_vol_gauge, var_95_gauge)
from risk.volatility import log_returns, parametric_var, realized_volatility
from store.postgres import create_tables
from store.redis_client import get_redis

TICK_INTERVAL = 300  # seconds; 1h candles don't change meaningfully per-minute


def _paper_slip() -> float:
    return bps_to_frac(settings.backtest_slippage_bps) if settings.backtest_enable_slippage else 0.0


async def run_agent_loop(source: LiveDataSource) -> None:
    graph = build_graph()
    redis = await get_redis()

    while True:
        await asyncio.sleep(TICK_INTERVAL)

        candles_1h = await source.get_candles(settings.trading_symbol, "1h", 250)
        if len(candles_1h) < 210:
            continue

        # Skip kalau candle terbaru sudah basi (>3 jam) — feed WS mungkin putus.
        # Mencegah signal source menganalisa harga lama lalu order dengan
        # entry/SL/TP melenceng.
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

        # Realised vol / VaR from the 1h closes — derived from candles only,
        # surfaced for Grafana. Advisory metrics; never gate an order.
        closes = [c.close for c in candles_1h]
        realized_vol_gauge.set(realized_volatility(closes))
        var_95_gauge.set(parametric_var(log_returns(closes), confidence=0.95))

        state = AgentState(
            symbol=settings.trading_symbol,
            candles_1h=candles_1h,
            account=account,
            funding_rate=mkt["funding_rate"],
            open_interest=mkt["open_interest"],
            oi_change_pct=oi_change_pct,
            run_mode=settings.run_mode,
        )

        with graph_latency_seconds.time():
            result = await graph.ainvoke(state)

        # LangGraph 0.2.x may return dict or dataclass — normalize
        trade_signal = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal
        risk_decision = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision

        if trade_signal:
            signals_total.labels(action=trade_signal.action).inc()
            logger.info(
                "cycle: action=%s confidence=%.0f%% risk=%s reason=%s",
                trade_signal.action,
                (trade_signal.confidence or 0) * 100,
                risk_decision.status if risk_decision else "N/A",
                risk_decision.reason[:50] if risk_decision else "N/A",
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
        "Run mode: %s | Risk profile: %s "
        "(max_loss=%.0f%%/trade, max_lev=%dx, max_daily_dd=%.0f%%, loss_streak_halt=%d) | "
        "Signal source: NullSignalSource (paused by design — no validated source)",
        settings.run_mode.upper(), settings.risk_profile,
        p.max_loss_per_trade * 100, p.max_leverage,
        p.max_daily_drawdown * 100, p.max_consecutive_losses,
    )
    await create_tables()
    await bootstrap_ohlcv(settings.trading_symbol, ["1h", "1m"], limit=250)
    await notify_restart()
    source = LiveDataSource()
    await asyncio.gather(
        run_ws_client(settings.trading_symbol, testnet=settings.exchange_testnet),
        run_agent_loop(source),
        monitor_position(on_position_close),
        run_bot(),
    )


if __name__ == "__main__":
    asyncio.run(main())
