"""Settings come from FORGE_* environment variables or the repo's .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FORGE_", env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://localhost:5432/forge"
    redis_url: str = "redis://localhost:6379/0"
    # Fernet key that encrypts project secrets. Required only when secrets are used.
    master_key: str = ""
    # Browser origins allowed to call the API (the web console), comma-separated.
    cors_origins: str = "http://localhost:3000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
