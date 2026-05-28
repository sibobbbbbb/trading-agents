from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    exchange: str = "binance"
    exchange_testnet: bool = True
    exchange_api_key: str = ""
    exchange_api_secret: str = ""
    trading_symbol: str = "BTCUSDT"

    llm_model: str = "claude-sonnet-4-20250514"
    llm_api_key: str = ""
    sentiment_llm_model: str = ""  # falls back to llm_model if not set
    reasoning_llm_model: str = ""  # falls back to llm_model if not set
    min_signal_confidence: float = 0.75

    redis_url: str = "redis://localhost:6379"
    database_url: str = "postgresql://trader:trader@localhost:5432/trading"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    api_secret_key: str = "dev_secret"
    api_port: int = 8000

    news_poll_interval_seconds: int = 300

    futures_leverage: int = 3
    futures_margin_mode: str = "isolated"  # "isolated" | "cross"


settings = Settings()
