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
    # For accounts < $20: risk% raised so position clears exchange min-notional,
    # leverage kept at 3x (same as validation — no extra liquidation risk).
    # max_daily_drawdown=0.50 reflects user's explicit acceptance of total loss.
    "micro": RiskProfile(
        max_loss_per_trade=0.15,
        max_daily_drawdown=0.50,
        max_leverage=3,
        min_risk_reward=2.0,
        max_consecutive_losses=3,
    ),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    exchange: str = "binance"
    exchange_testnet: bool = True
    exchange_api_key: str = ""
    exchange_api_secret: str = ""
    trading_symbol: str = "BTCUSDT"

    # LLM provider: "openrouter" | "nvidia"
    llm_provider: str = "openrouter"

    # OpenRouter
    llm_api_key: str = ""
    sentiment_llm_model: str = "openrouter/deepseek/deepseek-v4-flash"
    reasoning_llm_model: str = "openrouter/deepseek/deepseek-v4-pro"

    # NVIDIA NIM (free tier — https://integrate.api.nvidia.com/v1)
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_reasoning_model: str = "deepseek-ai/deepseek-v4-pro"
    nvidia_sentiment_model: str = "deepseek-ai/deepseek-v4-pro"

    min_signal_confidence: float = 0.60

    redis_url: str = "redis://localhost:6379"
    database_url: str = "postgresql://trader:trader@localhost:5432/trading"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    api_secret_key: str = "dev_secret"
    api_port: int = 8000

    news_poll_interval_seconds: int = 300

    futures_leverage: int = 3
    futures_margin_mode: str = "isolated"  # "isolated" | "cross"

    # Risk profile selector: "validation" (conservative default) | "aggressive".
    # Switching is explicit (env RISK_PROFILE=...) and logged at startup.
    risk_profile: str = "validation"

    # Backtest realism (T1). Toggles let the impact of each friction be measured.
    backtest_slippage_bps: float = 15.0     # per-fill slippage in basis points (1 bp = 0.01%)
    backtest_enable_slippage: bool = True
    backtest_enable_funding: bool = True

    # A/B attribution arm (T7): "ta_plus_llm" (LLM reasoning) | "ta_only" (deterministic
    # TA-bias decision, no LLM). Lets us measure whether the LLM layer earns its tokens.
    decision_arm: str = "ta_plus_llm"

    # Reasoning architecture (OPP-5): "monolithic" (single reasoning_node LLM call,
    # default) | "subagent" (specialized per-domain interpreters + synthesizer with a
    # deterministic HOLD gate). Opt-in so default behaviour is unchanged.
    reasoning_mode: str = "monolithic"
    subagent_hold_threshold: int = 2         # |net| below this -> HOLD without an LLM synth call

    # Run mode (T3): "live" (real orders) | "paper" (virtual broker, real decision path).
    run_mode: str = "live"
    paper_initial_balance: float = 1000.0

    # Live execution friction (T5).
    book_depth_max_fraction: float = 0.10   # order notional <= this fraction of book depth within MAX_ENTRY_DEVIATION
    entry_order_type: str = "market"         # "market" | "limit_postonly" (maker entry, falls back to market)
    entry_limit_timeout_seconds: float = 10.0  # post-only limit wait before market fallback

    # External context signals (FinceptTerminal-inspired). All advisory — fed into the
    # reasoning prompt and metrics, never gating an order on their own.
    hyperliquid_enabled: bool = True         # pull HYPE funding/OI from HyperLiquid's own DEX
    fred_api_key: str = ""                    # free key from https://fred.stlouisfed.org/docs/api/api_key.html ("" = skip)
    fred_refresh_seconds: int = 21600        # macro regime cache TTL (FRED data is daily; 6h)
    vol_target_annual: float = 0.80          # vol-targeting reference (annualised) for advisory sizing fraction

    # Crypto Fear & Greed Index (OPP-2) — free, no key. Contrarian macro-sentiment read
    # for the reasoning prompt + metrics. Advisory only; never gates an order.
    fear_greed_enabled: bool = True
    fear_greed_refresh_seconds: int = 3600   # index updates ~daily; cache hourly

    # Hyperliquid on-chain analytics (OPP-3) — free, no key. Taker order-flow imbalance
    # + premium skew from HYPE's own DEX. Advisory only; never gates an order.
    onchain_enabled: bool = True

    # Whale / smart-money tracking (OPP-1) — free, no key. Large taker prints from HYPE's
    # own DEX. Advisory only; never gates an order.
    whale_enabled: bool = True
    whale_min_notional: float = 50000.0      # USD notional above which a print is whale-sized

    # NeuroAPI external intelligence (OPP-4) — OPTIONAL / opt-in. Empty key = fully off
    # (no HTTP call). Secondary advisory context only; never a scoring component.
    neuroapi_key: str = ""
    neuroapi_base: str = "https://api.neurobro.ai"

    @property
    def active_risk_profile(self) -> RiskProfile:
        return RISK_PROFILES.get(self.risk_profile, RISK_PROFILES["validation"])


settings = Settings()
