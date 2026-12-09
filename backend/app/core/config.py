from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["local", "test", "production"] = "local"
    log_level: str = "INFO"
    database_url: str
    redis_url: str
    secret_key: SecretStr
    jwt_issuer: str = "stockpilot"
    jwt_audience: str = "stockpilot-api"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14
    rate_limit_enabled: bool = True
    cors_origins: str = "http://localhost:5173"

    @model_validator(mode="after")
    def _production_guards(self) -> "Settings":
        if self.environment == "production" and len(self.secret_key.get_secret_value()) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
