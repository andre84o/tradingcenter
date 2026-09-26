from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.models import ExecutionMode


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: str = "development"

    supabase_url: str = ""
    supabase_secret_key: str = ""

    execution_mode: ExecutionMode = ExecutionMode.PAPER
    day_max_hold_minutes: int = 1080
    swing_max_hold_minutes: int = 4320

    exchange_provider: str = "paper"
    live_trading_enabled: bool = False
    live_trading_confirmation: str = ""

    @model_validator(mode="after")
    def validate_live_mode(self) -> "Settings":
        if self.day_max_hold_minutes <= 0 or self.swing_max_hold_minutes <= 0:
            raise ValueError("Maximum holding time must be greater than zero")

        if self.execution_mode == ExecutionMode.LIVE:
            if not self.live_trading_enabled:
                raise ValueError(
                    "LIVE mode requires LIVE_TRADING_ENABLED=true"
                )
            if self.live_trading_confirmation != "ENABLE_REAL_MONEY":
                raise ValueError(
                    "LIVE mode requires LIVE_TRADING_CONFIRMATION=ENABLE_REAL_MONEY"
                )
            if self.exchange_provider.lower() == "paper":
                raise ValueError("LIVE mode cannot use the paper exchange provider")

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
