import logging
import uuid
from datetime import datetime, timezone

from agents.graph import build_graph
from agents.state import AgentState, AccountState, RiskDecisionStatus
from backtest.source import BacktestDataSource
from backtest.results import save_results, INITIAL_EQUITY
from backtest.friction import (
    apply_entry_slippage, apply_exit_slippage, funding_payment, bps_to_frac,
)
from backtest.sentiment_cache import PostgresSentimentCache
from config import settings

logger = logging.getLogger(__name__)

FEE_RATE = 0.001


async def run(
    symbol: str, start: str, end: str, timeframe: str = "1h", run_id: str | None = None,
    slippage_bps: float | None = None,
    enable_slippage: bool | None = None,
    enable_funding: bool | None = None,
    fold_index: int | None = None,
    regime: str | None = None,
    is_out_of_sample: bool | None = None,
) -> str:
    run_id = run_id or str(uuid.uuid4())
    start_dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end_dt = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)

    # Friction config (T1) — overridable per-run so fragility can be measured.
    enable_slippage = settings.backtest_enable_slippage if enable_slippage is None else enable_slippage
    enable_funding = settings.backtest_enable_funding if enable_funding is None else enable_funding
    slip_bps = settings.backtest_slippage_bps if slippage_bps is None else slippage_bps
    slip = bps_to_frac(slip_bps) if enable_slippage else 0.0

    source = BacktestDataSource(symbol, start_dt, end_dt)
    await source.load(timeframe)
    if enable_funding:
        await source.load_funding()
    cache = PostgresSentimentCache()

    graph = build_graph()
    equity = INITIAL_EQUITY
    equity_curve: list[dict] = []
    trade_log: list[dict] = []
    open_trade: dict | None = None
    pending: dict | None = None      # signal awaiting next-bar-open fill (no look-ahead)
    day_start_equity = INITIAL_EQUITY
    current_day = None
    total_slippage = 0.0
    total_funding = 0.0
    last_funding_time = None
    first_price: float | None = None
    last_price: float | None = None
    news_warned = False

    while source.has_next():
        candle = source.advance()
        if not candle:
            break

        candle_day = candle.open_time.date()
        if current_day is None or candle_day != current_day:
            current_day = candle_day
            day_start_equity = equity
        daily_pnl_pct = (equity - day_start_equity) / day_start_equity if day_start_equity > 0 else 0.0

        # 1) Fill a pending entry at THIS bar's open (+slippage). Signals are computed on
        #    the previous closed bar, so the fill never uses information from its own bar.
        if pending and open_trade is None:
            sig = pending
            pending = None
            fill = apply_entry_slippage(candle.open, sig["action"], slip)
            total_slippage += abs(fill - candle.open) * sig["size"]
            # Re-anchor SL/TP to the actual fill (mirrors live attach_sl_tp).
            sl_frac = abs(sig["entry"] - sig["stop_loss"]) / sig["entry"] if sig["entry"] else 0.0
            tp_frac = abs(sig["take_profit"] - sig["entry"]) / sig["entry"] if sig["entry"] else 0.0
            if sig["action"] == "LONG":
                sl, tp = fill * (1 - sl_frac), fill * (1 + tp_frac)
            else:
                sl, tp = fill * (1 + sl_frac), fill * (1 - tp_frac)
            entry_fee = fill * sig["size"] * FEE_RATE
            equity -= entry_fee
            open_trade = {
                "action": sig["action"], "entry": fill, "stop_loss": sl, "take_profit": tp,
                "size": sig["size"], "time": candle.open_time.isoformat(), "entry_fee": entry_fee,
            }
            last_funding_time = candle.open_time

        # 2) Funding: debit/credit for any funding timestamp crossed while the position is open.
        if open_trade and enable_funding:
            for ftime, frate in source.funding_between(last_funding_time, candle.open_time):
                f = funding_payment(open_trade["size"], candle.close, frate, open_trade["action"])
                equity -= f
                total_funding += f
            last_funding_time = candle.open_time

        # 3) SL/TP check on this bar (exit fills worsened by slippage).
        if open_trade:
            level = None
            if open_trade["action"] == "LONG":
                if candle.low <= open_trade["stop_loss"]:
                    level = open_trade["stop_loss"]
                elif candle.high >= open_trade["take_profit"]:
                    level = open_trade["take_profit"]
            else:
                if candle.high >= open_trade["stop_loss"]:
                    level = open_trade["stop_loss"]
                elif candle.low <= open_trade["take_profit"]:
                    level = open_trade["take_profit"]

            if level is not None:
                exit_price = apply_exit_slippage(level, open_trade["action"], slip)
                total_slippage += abs(exit_price - level) * open_trade["size"]
                pnl = ((exit_price - open_trade["entry"]) * open_trade["size"]
                       if open_trade["action"] == "LONG"
                       else (open_trade["entry"] - exit_price) * open_trade["size"])
                fee = exit_price * open_trade["size"] * FEE_RATE
                equity += pnl - fee
                trade_log.append({**open_trade, "exit": exit_price, "pnl": pnl - fee, "fee": fee})
                open_trade = None

        candles = await source.get_candles(symbol, timeframe, 250)
        equity_curve.append({"time": candle.open_time.isoformat(), "equity": equity})
        if len(candles) < 210:
            continue

        # Track buy-and-hold over the evaluated window (T1 baseline).
        if first_price is None:
            first_price = candle.close
        last_price = candle.close

        news = await source.get_news(symbol)
        if not news and not news_warned:
            logger.info("No historical news archive — sentiment=NEUTRAL for all cycles "
                        "(sentiment-enabled backtest is a separate, explicitly-flagged mode)")
            news_warned = True

        state = AgentState(
            symbol=symbol,
            candles_1h=candles,
            news=news,
            account=AccountState(equity, equity, daily_pnl_pct, 1 if (open_trade or pending) else 0, 5.0),
            run_mode="backtest",
            sentiment_cache=cache,
        )
        result = await graph.ainvoke(state)

        # LangGraph 0.2.x may return dict or dataclass — normalize
        risk_decision = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision
        trade_signal = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal

        if (risk_decision and
                risk_decision.status == RiskDecisionStatus.APPROVE and
                open_trade is None and pending is None):
            sig = trade_signal
            # Defer the fill to the NEXT bar's open (no same-bar look-ahead).
            pending = {
                "action": sig.action, "entry": sig.entry,
                "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
                "size": risk_decision.position_size,
            }

    buyhold_return = ((last_price - first_price) / first_price
                      if first_price and last_price and first_price > 0 else 0.0)

    return await save_results(
        run_id, symbol, timeframe, start_dt, end_dt, equity_curve, trade_log,
        total_funding=total_funding, total_slippage=total_slippage,
        buyhold_return=buyhold_return,
        fold_index=fold_index, regime=regime, is_out_of_sample=is_out_of_sample,
    )
