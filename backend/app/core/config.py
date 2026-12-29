from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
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


def redact_url_credentials(raw_url: str) -> str:
    """Strip userinfo, query params, and fragments from a URL before returning/logging."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    netloc = f"{host}:{parsed.port}" if parsed.port is not None else host
    return urlunsplit((parsed.scheme.lower(), netloc, parsed.path.rstrip("/"), "", ""))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", str(_ROOT_ENV)),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "EvalGate API"
    app_version: str = "0.1.0"
    environment: str = "development"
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
    evalgate_judge_model: str = "gemini-3.5-flash-lite"
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.openai.com/v1"
    openai_compatible_api_key: SecretStr = SecretStr("")
    openai_compatible_base_url: str = ""
    openai_compatible_default_model: str = "gpt-4o-mini"
    github_token: SecretStr = SecretStr("")

    allow_insecure_target_http: bool = False
    evalgate_allow_local_targets: bool = False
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

    @model_validator(mode="after")
    def _enforce_production_ssrf_defaults(self) -> Settings:
        if self.is_production:
            self.evalgate_allow_local_targets = False
            self.allow_insecure_target_http = False
            for origin in self.cors_allow_origins:
                parsed = urlsplit(origin)
                host = (parsed.hostname or "").lower().rstrip(".")
                if host in {"localhost", "127.0.0.1", "::1"}:
                    raise ValueError(
                        "Localhost origins are not permitted in CORS_ALLOW_ORIGINS "
                        "when ENVIRONMENT=production."
                    )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def allow_local_targets(self) -> bool:
        return (not self.is_production) and bool(self.evalgate_allow_local_targets)

    @property
    def effective_openai_api_key(self) -> str:
        compat = self.openai_compatible_api_key.get_secret_value().strip()
        if compat:
            return compat
        return self.openai_api_key.get_secret_value().strip()

    @property
    def effective_openai_base_url(self) -> str:
        compat = self.openai_compatible_base_url.strip()
        if compat:
            return compat.rstrip("/")
        return (self.openai_base_url.strip() or "https://api.openai.com/v1").rstrip("/")

    @property
    def openai_compatible_configured(self) -> bool:
        return bool(
            self.openai_compatible_base_url.strip()
            or self.effective_openai_api_key
            or self.allow_local_targets
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
