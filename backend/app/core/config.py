from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
