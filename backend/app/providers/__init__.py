"""Model and HTTP target provider adapters."""

from app.providers.base import (
    ProviderAdapter,
    ProviderError,
    ProviderResult,
    RetryableProviderError,
)
from app.providers.gemini import GeminiProvider
from app.providers.http_endpoint import HttpEndpointProvider
from app.providers.mock_deterministic import MockDeterministicProvider
from app.providers.openai_compatible import OpenAICompatibleProvider


def get_provider(provider_name: str) -> ProviderAdapter:
    """Resolve provider adapter by canonical provider identifier."""
    if provider_name == "mock-deterministic":
        return MockDeterministicProvider()
    if provider_name == "gemini":
        return GeminiProvider()
    if provider_name == "openai-compatible":
        return OpenAICompatibleProvider()
    if provider_name == "http-endpoint":
        return HttpEndpointProvider()
    raise ProviderError(f"Unsupported provider '{provider_name}'.")


__all__ = [
    "GeminiProvider",
    "HttpEndpointProvider",
    "MockDeterministicProvider",
    "OpenAICompatibleProvider",
    "ProviderAdapter",
    "ProviderError",
    "ProviderResult",
    "RetryableProviderError",
    "get_provider",
]
