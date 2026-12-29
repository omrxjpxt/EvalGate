from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Protocol

_MAX_PG_INT = 2_147_483_647


def safe_nonneg_int(val: Any, default: int = 0) -> int:
    """Coerce numeric value to a non-negative 32-bit int, rejecting bool/NaN/Inf."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return min(_MAX_PG_INT, max(0, val))
    if isinstance(val, float):
        if not math.isfinite(val):
            return default
        return min(_MAX_PG_INT, max(0, int(val)))
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            return default
        try:
            parsed = int(cleaned)
        except ValueError:
            return default
        return min(_MAX_PG_INT, max(0, parsed))
    return default


def safe_nonneg_float(val: Any, default: float = 0.0, *, max_value: float = 999999.9999) -> float:
    """Coerce numeric value to a finite non-negative float, rejecting bool/NaN/Inf."""
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(num) or num < 0:
        return default
    return min(max_value, num)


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
