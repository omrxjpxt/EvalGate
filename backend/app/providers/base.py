from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class ProviderError(Exception):
    """Non-retryable provider execution error (bad request, invalid auth, SSRF block)."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RetryableProviderError(ProviderError):
    """Transient provider failure eligible for per-case backoff retries (429, 5xx, timeout)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_sec: float | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.retry_after_sec = retry_after_sec


@dataclass(frozen=True)
class ProviderResult:
    output: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    retrieved_chunks: int


class ProviderAdapter(Protocol):
    async def generate(
        self,
        *,
        case_key: str,
        title: str,
        category: str,
        question: str,
        context_hint: str,
        expected_facts: list[str],
        contract_type: str,
        json_schema: dict[str, Any] | None,
        model: str,
        chunking: str,
        branch: str,
        commit_sha: str,
        target_url: str | None = None,
    ) -> ProviderResult: ...
