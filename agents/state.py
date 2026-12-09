from __future__ import annotations

from dataclasses import dataclass, field

from ingestion.types import OHLCV


@dataclass
class TradeSignal:
    action: str  # "LONG" | "SHORT" | "HOLD"
    entry: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0
    reasoning: str = ""


class RiskDecisionStatus:
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    HALT = "HALT"


@dataclass
class RiskDecision:
    status: str
    reason: str
    position_size: float = 0.0
    leverage: int = 1

    @classmethod
    def approve(cls, position_size: float, leverage: int = 1) -> RiskDecision:
        return cls(status=RiskDecisionStatus.APPROVE, reason="",
                   position_size=position_size, leverage=leverage)

    @classmethod
    def reject(cls, reason: str) -> RiskDecision:
        return cls(status=RiskDecisionStatus.REJECT, reason=reason)

    @classmethod
    def halt(cls, reason: str) -> RiskDecision:
        return cls(status=RiskDecisionStatus.HALT, reason=reason)


@dataclass
class AccountState:
    total_equity_usdt: float
    available_balance_usdt: float
    daily_pnl_pct: float
    open_positions: int
    exchange_min_notional: float
    consecutive_losses: int = 0   # current losing streak (from Redis agent:loss_streak)


@dataclass
class AgentState:
    """Graph state after the signal-stack cleanup (TASK_REPO_CLEANUP.md):
    candles + exchange-native context in, trade_signal/risk_decision out.
    All removed-layer fields (LLM, sentiment, advisory engines) are gone."""
    symbol: str
    candles_1m: list[OHLCV] = field(default_factory=list)
    candles_1h: list[OHLCV] = field(default_factory=list)
    trade_signal: TradeSignal | None = None
    risk_decision: RiskDecision | None = None
    account: AccountState | None = None
    funding_rate: float = 0.0    # current perp funding rate, e.g. 0.0001 = 0.01%/interval
    open_interest: float = 0.0   # current open interest (contracts / base units)
    oi_change_pct: float = 0.0   # % change in OI vs previous cycle
    run_mode: str = "live"       # "live" | "paper" | "backtest"
