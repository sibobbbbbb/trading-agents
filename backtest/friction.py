"""Pure, deterministic execution-friction math for the backtest engine (T1).

Kept free of I/O so it is trivially unit-testable and re-runnable. Sign conventions
mirror live perpetual-futures behaviour:
  - Slippage always makes a fill WORSE for the taker.
  - Positive funding rate -> longs pay shorts.
"""
from __future__ import annotations


def bps_to_frac(bps: float) -> float:
    """Basis points -> fraction (15 bps -> 0.0015)."""
    return bps / 10_000.0


def apply_entry_slippage(price: float, action: str, slip_frac: float) -> float:
    """Entry fill, worsened by slippage. LONG buys higher, SHORT sells lower."""
    if action == "LONG":
        return price * (1.0 + slip_frac)
    return price * (1.0 - slip_frac)


def apply_exit_slippage(price: float, action: str, slip_frac: float) -> float:
    """Exit fill, worsened by slippage. Closing a LONG sells lower; closing a SHORT buys higher."""
    if action == "LONG":
        return price * (1.0 - slip_frac)
    return price * (1.0 + slip_frac)


def funding_payment(size: float, mark_price: float, funding_rate: float, action: str) -> float:
    """Funding paid by the position over one funding interval.

    Returns a signed USDT amount where POSITIVE means the position PAID (equity down)
    and negative means it RECEIVED. Longs pay when funding_rate > 0; shorts receive.
    """
    notional = abs(size) * mark_price
    sign = 1.0 if action == "LONG" else -1.0
    return notional * funding_rate * sign


def profit_factor(pnls: list[float]) -> float:
    """Gross profit / gross loss. inf if there are profits but no losses, 0.0 if neither."""
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = -sum(p for p in pnls if p < 0)
    if gross_loss == 0:
        return float("inf") if gross_profit > 0 else 0.0
    return gross_profit / gross_loss


def expectancy(pnls: list[float]) -> float:
    """Average PnL per trade (USDT)."""
    return sum(pnls) / len(pnls) if pnls else 0.0


def alpha(strategy_return: float, buyhold_return: float) -> float:
    """Strategy return minus buy-and-hold return over the same window."""
    return strategy_return - buyhold_return
