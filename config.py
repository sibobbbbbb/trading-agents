from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class RiskProfile(BaseModel):
    """Deterministic risk constants consumed by the (non-bypassable) risk gate.

    These are intentionally NOT LLM-controllable: the gate reads a frozen profile
    constructed from config, never any model-derived value.
    """
    max_loss_per_trade: float        # fraction of equity lost if SL is hit
    max_daily_drawdown: float        # halt for the day past this loss
    max_leverage: int                # hard cap on auto-sized leverage
    min_risk_reward: float           # TP distance must be >= this * SL distance
    min_notional_buffer: float = 1.05
    max_open_positions: int = 1
    liq_buffer: float = 2.0          # liquidation must sit >= this * SL distance from entry
    max_consecutive_losses: int = 4  # consecutive-loss circuit breaker -> HALT until /resume


# Named profiles. `validation` is the conservative default used while the system's
# edge is still unproven; `aggressive` preserves the original hard-coded values and
# must be selected explicitly via RISK_PROFILE=aggressive.
# Only these two profiles are valid. Any other value raises ValueError at startup.
RISK_PROFILES: dict[str, "RiskProfile"] = {
    "validation": RiskProfile(
        max_loss_per_trade=0.01,
        max_daily_drawdown=0.05,
        max_leverage=3,
        min_risk_reward=2.0,
    ),
    "aggressive": RiskProfile(
        max_loss_per_trade=0.10,
        max_daily_drawdown=0.20,
        max_leverage=10,
        min_risk_reward=2.0,
    ),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    exchange: str = "binance"
    exchange_testnet: bool = True
    exchange_api_key: str = ""
    exchange_api_secret: str = ""
    trading_symbol: str = "BTCUSDT"

    redis_url: str = "redis://localhost:6379"
    database_url: str = "postgresql://trader:trader@localhost:5432/trading"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    api_secret_key: str = "dev_secret"
    api_port: int = 8000

    futures_leverage: int = 3
    futures_margin_mode: str = "isolated"  # "isolated" | "cross"

    # Risk profile selector: "validation" (conservative default) | "aggressive".
    # Any other value raises ValueError at startup — no silent fallbacks.
    risk_profile: str = "validation"

    # Backtest realism (T1). Toggles let the impact of each friction be measured.
    backtest_slippage_bps: float = 15.0     # per-fill slippage in basis points (1 bp = 0.01%)
    backtest_enable_slippage: bool = True
    backtest_enable_funding: bool = True

    # Run mode (T3): "live" (real orders) | "paper" (virtual broker, real decision path).
    run_mode: str = "live"
    paper_initial_balance: float = 1000.0

    # Live execution friction (T5).
    book_depth_max_fraction: float = 0.10   # order notional <= this fraction of book depth within MAX_ENTRY_DEVIATION
    entry_order_type: str = "market"         # "market" | "limit_postonly" (maker entry, falls back to market)
    entry_limit_timeout_seconds: float = 10.0  # post-only limit wait before market fallback

    @property
    def active_risk_profile(self) -> RiskProfile:
        if self.risk_profile not in RISK_PROFILES:
            raise ValueError(
                f"Unknown RISK_PROFILE={self.risk_profile!r}. "
                f"Valid values: {list(RISK_PROFILES)}"
            )
        return RISK_PROFILES[self.risk_profile]


settings = Settings()
