"""SignalSource — the single pluggable entry point for trade signals.

After the cleanup (TASK_REPO_CLEANUP.md) every unvalidated signal layer is gone.
A future deterministic detector stack (EMA 13/21, fib golden pocket, deviation,
liquidity sweep, engulfing) plugs in here as the ONE signal source. Until such a
source is validated and registered, the agent runs with `NullSignalSource`:
the loop executes, decisions are logged, and no trade is ever signalled —
the repo is paused by design.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from agents.state import TradeSignal
from ingestion.types import OHLCV


@dataclass
class MarketContext:
    """Exchange-native market context handed to the signal source alongside the
    candles. Deliberately minimal: only data every venue provides natively."""
    symbol: str
    funding_rate: float = 0.0    # current perp funding rate per interval
    open_interest: float = 0.0   # current open interest (contracts / base units)
    oi_change_pct: float = 0.0   # % change in OI vs previous cycle


@runtime_checkable
class SignalSource(Protocol):
    def compute_signal(
        self, candles: list[OHLCV], state: MarketContext
    ) -> TradeSignal | None:
        """Return a TradeSignal (LONG/SHORT with levels) or None for no-signal.
        Must be deterministic and side-effect free; the risk gate downstream is
        non-bypassable regardless of what this returns."""
        ...


class NullSignalSource:
    """Always no-signal. The agent loop runs, logs HOLD, and never trades."""

    def compute_signal(
        self, candles: list[OHLCV], state: MarketContext
    ) -> TradeSignal | None:
        return None
