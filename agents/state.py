from __future__ import annotations
from dataclasses import dataclass, field
from engines.types import TASignal, SentimentSignal, OnChainSignal, WhaleSignal, NeuroSignal
from ingestion.types import OHLCV, NewsItem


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
    symbol: str
    candles_1m: list[OHLCV] = field(default_factory=list)
    candles_1h: list[OHLCV] = field(default_factory=list)
    news: list[NewsItem] = field(default_factory=list)
    ta_signal: TASignal | None = None
    sentiment_signal: SentimentSignal | None = None
    trade_signal: TradeSignal | None = None
    risk_decision: RiskDecision | None = None
    account: AccountState | None = None
    macro_flag: str = "NORMAL"   # "NORMAL" | "HIGH_RISK" | "CAUTION_GREED" (extreme-greed, OPP-2)
    funding_rate: float = 0.0    # current perp funding rate, e.g. 0.0001 = 0.01%/interval
    open_interest: float = 0.0   # current open interest (contracts / base units)
    oi_change_pct: float = 0.0   # % change in OI vs previous cycle
    run_mode: str = "live"        # "live" | "backtest"
    decision_audit: dict | None = None  # prompt + raw LLM response bundle (T6 audit trail)
    sentiment_cache: object | None = None  # optional SentimentCache for reproducible backtests (T1)
    # External advisory context (FinceptTerminal-inspired). Never gates an order; only
    # informs the reasoning prompt and metrics.
    hl_funding_rate: float = 0.0   # HYPE funding on HyperLiquid's own DEX
    hl_open_interest: float = 0.0  # HYPE open interest on HyperLiquid
    hl_funding_spread: float = 0.0 # HL funding minus Binance funding (venue positioning skew)
    macro_regime: str = "NEUTRAL"  # FRED-derived: "RISK_ON" | "RISK_OFF" | "NEUTRAL"
    realized_vol: float = 0.0      # annualised realised volatility of 1h closes
    var_95: float = 0.0            # 95% parametric VaR (per-1h loss fraction)
    fear_greed: int = 50           # Crypto Fear & Greed Index 0..100 (OPP-2); 50 = neutral default
    fear_greed_class: str = "NEUTRAL"  # band: EXTREME_FEAR..EXTREME_GREED
    onchain_signal: OnChainSignal | None = None  # Hyperliquid on-chain flow/positioning (OPP-3)
    whale_signal: WhaleSignal | None = None      # Hyperliquid large-print smart-money flow (OPP-1)
    neuro_signal: NeuroSignal | None = None      # Optional NeuroAPI external intelligence (OPP-4)
