from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import require_auth
from app.core.config import get_settings, redact_url_credentials
from app.core.security import AuthContext
from app.providers.gemini import DEFAULT_GEMINI_MODEL, SUPPORTED_GEMINI_MODELS
from app.schemas.common import CamelModel

router = APIRouter(prefix="/providers", tags=["providers"])


class ProviderStatusItemDTO(CamelModel):
    id: str
    label: str
    configured: bool
    simulated: bool = False
    allow_local_targets: bool = False
    missing_env_hint: str | None = None
    default_base_url: str | None = None
    default_model: str | None = None
    supported_models: list[str] = []


class ProvidersStatusResponse(CamelModel):
    providers: list[ProviderStatusItemDTO]
    allow_local_targets: bool


@router.get("/status", response_model=ProvidersStatusResponse)
async def get_providers_status(
    _ctx: AuthContext = Depends(require_auth(required_scope="runs:read")),
) -> ProvidersStatusResponse:
    """Return server-side readiness for each provider without leaking secrets."""
    settings = get_settings()
    allow_local = settings.allow_local_targets
    gemini_ready = bool(settings.gemini_api_key.get_secret_value().strip())
    openai_ready = settings.openai_compatible_configured
    safe_openai_base = redact_url_credentials(settings.effective_openai_base_url) or None

    return ProvidersStatusResponse(
        allow_local_targets=allow_local,
        providers=[
            ProviderStatusItemDTO(
                id="http-endpoint",
                label="HTTP Endpoint",
                configured=True,
                simulated=False,
                allow_local_targets=allow_local,
                missing_env_hint=None,
                default_base_url=None,
                default_model="http-target",
                supported_models=[],
            ),
            ProviderStatusItemDTO(
                id="openai-compatible",
                label="OpenAI-Compatible",
                configured=openai_ready,
                simulated=False,
                allow_local_targets=allow_local,
                missing_env_hint=(
                    None
                    if openai_ready
                    else (
                        "Set OPENAI_COMPATIBLE_BASE_URL or OPENAI_API_KEY "
                        "(or EVALGATE_ALLOW_LOCAL_TARGETS=true for local Ollama/vLLM)."
                    )
                ),
                default_base_url=safe_openai_base,
                default_model=settings.openai_compatible_default_model.strip() or "gpt-4o-mini",
                supported_models=[
                    "gpt-4o-mini",
                    "gpt-4o",
                    "llama-3.1-8b-instant",
                ],
            ),
            ProviderStatusItemDTO(
                id="gemini",
                label="Gemini",
                configured=gemini_ready,
                simulated=False,
                allow_local_targets=False,
                missing_env_hint=(
                    None if gemini_ready else "Set GEMINI_API_KEY in repository-root .env."
                ),
                default_base_url=None,
                default_model=DEFAULT_GEMINI_MODEL,
                supported_models=list(SUPPORTED_GEMINI_MODELS),
            ),
            ProviderStatusItemDTO(
                id="mock-deterministic",
                label="Demo (Mock)",
                configured=True,
                simulated=True,
                allow_local_targets=False,
                missing_env_hint=None,
                default_base_url=None,
                default_model="mock-deterministic",
                supported_models=["mock-deterministic"],
            ),
        ],
    )
