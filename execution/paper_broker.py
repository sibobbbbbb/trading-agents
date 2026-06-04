"""Virtual broker for paper-trading mode (T3).

Runs the full live decision path (real data + news + LLM + risk gate) but simulates
fills against a virtual balance instead of touching the exchange. Fills carry slippage
and fees; funding is applied like live; SL/TP are tracked virtually via _breached() in
monitor_position. It deliberately holds NO exchange handle, so no real order endpoint
can ever be called in paper mode.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from agents.state import AccountState, TradeSignal
from backtest.friction import apply_entry_slippage, apply_exit_slippage, funding_payment
from config import settings

BALANCE_KEY = "paper:balance"
PAPER_FEE_RATE = 0.0004  # taker fee per side (futures)


class PaperBroker:
    def __init__(self, redis, slip_frac: float, initial_balance: float):
        self.redis = redis
        self.slip = slip_frac
        self.initial_balance = initial_balance

    async def balance(self) -> float:
        raw = await self.redis.get(BALANCE_KEY)
        if raw is None:
            await self.redis.set(BALANCE_KEY, self.initial_balance)
            return self.initial_balance
        return float(raw)

    async def _set_balance(self, value: float) -> None:
        await self.redis.set(BALANCE_KEY, value)

    async def open(self, signal: TradeSignal, size: float, mark_price: float) -> dict:
        """Simulate an entry fill at mark + slippage, re-anchor SL/TP to the fill (like
        live attach_sl_tp), deduct the entry fee, and persist a virtual position."""
        fill = apply_entry_slippage(mark_price, signal.action, self.slip)
        sl_frac = abs(signal.entry - signal.stop_loss) / signal.entry if signal.entry else 0.0
        tp_frac = abs(signal.take_profit - signal.entry) / signal.entry if signal.entry else 0.0
        if signal.action == "LONG":
            sl, tp = fill * (1 - sl_frac), fill * (1 + tp_frac)
        else:
            sl, tp = fill * (1 + sl_frac), fill * (1 - tp_frac)

        bal = await self.balance()
        await self._set_balance(bal - fill * size * PAPER_FEE_RATE)

        pos = {
            "symbol": settings.trading_symbol,
            "action": signal.action,
            "entry": fill,
            "stop_loss": sl,
            "take_profit": tp,
            "size": size,
            "entry_time": datetime.now(timezone.utc).isoformat(),
            "native_protected": False,
            "paper": True,
        }
        await self.redis.set(f"position:{settings.trading_symbol}", json.dumps(pos))
        return pos

    async def apply_funding(self, pos: dict, mark_price: float, funding_rate: float) -> float:
        """Debit/credit one funding interval on the open virtual position."""
        f = funding_payment(pos["size"], mark_price, funding_rate, pos["action"])
        bal = await self.balance()
        await self._set_balance(bal - f)
        return f

    async def settle(self, pos: dict, exit_level: float) -> float:
        """Close the virtual position at exit_level (+exit slippage), credit PnL net of
        the exit fee to the virtual balance, and return realised PnL."""
        exit_price = apply_exit_slippage(exit_level, pos["action"], self.slip)
        size, entry = pos["size"], pos["entry"]
        gross = ((exit_price - entry) * size if pos["action"] == "LONG"
                 else (entry - exit_price) * size)
        fee = exit_price * size * PAPER_FEE_RATE
        pnl = gross - fee
        bal = await self.balance()
        await self._set_balance(bal + pnl)
        return pnl

    async def account_state(self, open_positions: int, min_notional: float = 5.0,
                            daily_pnl_pct: float = 0.0, consecutive_losses: int = 0) -> AccountState:
        bal = await self.balance()
        return AccountState(
            total_equity_usdt=bal, available_balance_usdt=bal,
            daily_pnl_pct=daily_pnl_pct, open_positions=open_positions,
            exchange_min_notional=min_notional, consecutive_losses=consecutive_losses,
        )
