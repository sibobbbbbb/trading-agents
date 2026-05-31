from pydantic_settings import BaseSettings, SettingsConfigDict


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


settings = Settings()
