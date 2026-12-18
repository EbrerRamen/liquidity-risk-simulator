"""Settings from environment variables and `.env` (TECHNICAL_PLAN §1.4)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: The `.env.example` value. Fine for development, refused in production.
#: At least 32 bytes: HS256 keys shorter than that are weak (RFC 7518 §3.2).
DEV_JWT_SECRET = "dev-only-change-me-not-for-production"
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    # The repository-root `.env` serves both `docker compose` and the backend;
    # a `backend/.env` overrides it when the app runs from `backend/`.
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://lrs:lrs@127.0.0.1:5432/lrs"
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    # §4.2: 15-minute access tokens, 7-day rotating refresh tokens.
    access_token_minutes: int = 15
    refresh_token_days: int = 7

    @model_validator(mode="after")
    def _require_a_strong_secret(self) -> Self:
        secret = self.jwt_secret.get_secret_value()
        if len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(f"JWT_SECRET must be at least {MIN_SECRET_LENGTH} characters")
        if self.app_env == "production" and secret == DEV_JWT_SECRET:
            raise ValueError("JWT_SECRET must be set to a random value in production, not the example one")
        return self

    @property
    def secure_cookies(self) -> bool:
        """Mark cookies Secure (HTTPS only) outside local development and tests, which run over plain HTTP."""
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
