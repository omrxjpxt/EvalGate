from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


def normalize_async_database_url(raw_url: str) -> str:
    """Normalize postgres:// and postgresql:// DSNs to postgresql+asyncpg://."""
    cleaned = raw_url.strip()
    lowered = cleaned.lower()
    if lowered.startswith("postgres://"):
        return f"postgresql+asyncpg://{cleaned[len('postgres://'):]}"
    if lowered.startswith("postgresql://"):
        return f"postgresql+asyncpg://{cleaned[len('postgresql://'):]}"
    return cleaned


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", str(_ROOT_ENV)),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "EvalGate API"
    app_version: str = "0.1.0"
    log_level: str = "INFO"

    database_url: SecretStr = SecretStr(
        "postgresql+asyncpg://evalgate:evalgate@localhost:5433/evalgate"
    )
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")

    cors_allow_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    frontend_base_url: str = "http://localhost:3000"

    evalgate_api_key: SecretStr = SecretStr("")
    evalgate_dashboard_secret: SecretStr = SecretStr("")
    evalgate_allow_demo_mutations: bool = False

    gemini_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.openai.com/v1"
    github_token: SecretStr = SecretStr("")

    allow_insecure_target_http: bool = False
    case_concurrency: int = 5
    default_project_slug: str = "acme/codebase-ai"

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: Any) -> Any:
        if isinstance(value, SecretStr):
            return SecretStr(normalize_async_database_url(value.get_secret_value()))
        if isinstance(value, str):
            return normalize_async_database_url(value)
        return value

    @field_validator("cors_allow_origins", mode="after")
    @classmethod
    def _reject_wildcard_cors_origin(cls, origins: list[str]) -> list[str]:
        cleaned: list[str] = []
        for origin in origins:
            trimmed = origin.strip().rstrip("/")
            if not trimmed:
                continue
            if trimmed == "*":
                raise ValueError("Wildcard '*' is not permitted in cors_allow_origins.")
            cleaned.append(trimmed)
        return cleaned or ["http://localhost:3000"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
