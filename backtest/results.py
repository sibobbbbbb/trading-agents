import json
import math
import statistics
from datetime import datetime

from backtest.friction import alpha, expectancy, profit_factor
from store.postgres import get_pool


def _safe(v: float) -> float:
    return 0.0 if (math.isnan(v) or math.isinf(v)) else v

INITIAL_EQUITY = 1000.0


def _max_drawdown(equity_curve: list[dict]) -> float:
    peak, max_dd = 0.0, 0.0
    for p in equity_curve:
        eq = p["equity"]
        peak = max(peak, eq)
        dd = (peak - eq) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
    return max_dd


def _sharpe(equity_curve: list[dict]) -> float:
    if len(equity_curve) < 2:
        return 0.0
    returns = [(equity_curve[i]["equity"] - equity_curve[i-1]["equity"]) / equity_curve[i-1]["equity"]
               for i in range(1, len(equity_curve)) if equity_curve[i-1]["equity"] > 0]
    if not returns:
        return 0.0
    mean = statistics.mean(returns)
    stdev = statistics.stdev(returns) if len(returns) > 1 else 0.0
    return (mean / stdev * (252 ** 0.5)) if stdev > 0 else 0.0


async def save_results(
    run_id: str, symbol: str, timeframe: str,
    start: datetime, end: datetime,
    equity_curve: list[dict], trade_log: list[dict],
    total_funding: float = 0.0,
    total_slippage: float = 0.0,
    buyhold_return: float = 0.0,
    fold_index: int | None = None,
    regime: str | None = None,
    is_out_of_sample: bool | None = None,
) -> str:
    final_equity = equity_curve[-1]["equity"] if equity_curve else INITIAL_EQUITY
    total_return = (final_equity - INITIAL_EQUITY) / INITIAL_EQUITY
    pnls = [t.get("pnl", 0.0) for t in trade_log]
    wins = [p for p in pnls if p > 0]
    win_rate = len(wins) / len(trade_log) if trade_log else 0.0
    total_fees = sum(t.get("fee", 0) + t.get("entry_fee", 0) for t in trade_log)
    pf = profit_factor(pnls)
    exp = expectancy(pnls)
    a = alpha(total_return, buyhold_return)

    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO backtest_results
               (id, symbol, timeframe, start_date, end_date,
                total_return_pct, win_rate, max_drawdown_pct, sharpe_ratio,
                total_fees_usdt, total_trades, equity_curve, trade_log,
                buyhold_return_pct, alpha_pct, total_funding_usdt, total_slippage_usdt,
                profit_factor, expectancy_usdt, fold_index, regime, is_out_of_sample)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22)""",
            run_id, symbol, timeframe, start, end,
            _safe(total_return), _safe(win_rate), _safe(_max_drawdown(equity_curve)), _safe(_sharpe(equity_curve)),
            _safe(total_fees), len(trade_log),
            json.dumps(equity_curve), json.dumps(trade_log),
            _safe(buyhold_return), _safe(a), _safe(total_funding), _safe(total_slippage),
            _safe(pf), _safe(exp), fold_index, regime, is_out_of_sample,
        )
    return run_id
