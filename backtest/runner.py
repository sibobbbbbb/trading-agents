import uuid
from datetime import datetime, timezone

from agents.graph import build_graph
from agents.state import AgentState, AccountState, RiskDecisionStatus
from backtest.source import BacktestDataSource
from backtest.results import save_results, INITIAL_EQUITY

FEE_RATE = 0.001


async def run(symbol: str, start: str, end: str, timeframe: str = "1h", run_id: str | None = None) -> str:
    run_id = run_id or str(uuid.uuid4())
    start_dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end_dt = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)

    source = BacktestDataSource(symbol, start_dt, end_dt)
    await source.load(timeframe)

    graph = build_graph()
    equity = INITIAL_EQUITY
    equity_curve: list[dict] = []
    trade_log: list[dict] = []
    open_trade: dict | None = None
    day_start_equity = INITIAL_EQUITY
    current_day = None

    while source.has_next():
        candle = source.advance()
        if not candle:
            break

        candle_day = candle.open_time.date()
        if current_day is None or candle_day != current_day:
            current_day = candle_day
            day_start_equity = equity
        daily_pnl_pct = (equity - day_start_equity) / day_start_equity if day_start_equity > 0 else 0.0

        if open_trade:
            exit_price = None
            if open_trade["action"] == "LONG":
                if candle.low <= open_trade["stop_loss"]:
                    exit_price = open_trade["stop_loss"]
                elif candle.high >= open_trade["take_profit"]:
                    exit_price = open_trade["take_profit"]
            else:
                if candle.high >= open_trade["stop_loss"]:
                    exit_price = open_trade["stop_loss"]
                elif candle.low <= open_trade["take_profit"]:
                    exit_price = open_trade["take_profit"]

            if exit_price:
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

        state = AgentState(
            symbol=symbol,
            candles_1h=candles,
            account=AccountState(equity, equity, daily_pnl_pct, 1 if open_trade else 0, 5.0),
            run_mode="backtest",
        )
        result = await graph.ainvoke(state)

        # LangGraph 0.2.x may return dict or dataclass — normalize
        risk_decision = result.get("risk_decision") if isinstance(result, dict) else result.risk_decision
        trade_signal = result.get("trade_signal") if isinstance(result, dict) else result.trade_signal

        if (risk_decision and
                risk_decision.status == RiskDecisionStatus.APPROVE and
                open_trade is None):
            sig = trade_signal
            size = risk_decision.position_size
            entry_fee = sig.entry * size * FEE_RATE
            equity -= entry_fee
            open_trade = {
                "action": sig.action,
                "entry": sig.entry,
                "stop_loss": sig.stop_loss,
                "take_profit": sig.take_profit,
                "size": size,
                "time": candle.open_time.isoformat(),
                "entry_fee": entry_fee,
            }

    return await save_results(run_id, symbol, timeframe, start_dt, end_dt, equity_curve, trade_log)
