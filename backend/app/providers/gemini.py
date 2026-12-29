from __future__ import annotations

import json
import math
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.redaction import redact_secrets, sanitize_provider_error
from app.providers.base import (
    ProviderError,
    ProviderResult,
    RetryableProviderError,
    safe_nonneg_int,
)

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
_SAFE_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,119}$")
MAX_ERROR_CHARS = 8_192

MAX_RETRY_AFTER_SEC = 30.0
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
SUPPORTED_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-helium",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)

# Per-1M-token USD pricing: (input_usd_per_1m, output_usd_per_1m)
GEMINI_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-helium": (1.50, 7.50),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
}


def parse_retry_after_seconds(
    header_value: str | None,
    *,
    cap_sec: float = MAX_RETRY_AFTER_SEC,
) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date), rejecting NaN/Inf/overflow."""
    if not header_value:
        return None
    cleaned = header_value.strip()
    if not cleaned:
        return None
    try:
        seconds = float(cleaned)
    except (ValueError, OverflowError):
        try:
            target = parsedate_to_datetime(cleaned)
            if target.tzinfo is None:
                target = target.replace(tzinfo=UTC)
            seconds = (target - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if not math.isfinite(seconds):
        return None
    if seconds < 0:
        return 0.0
    return min(cap_sec, seconds)


def estimate_gemini_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate USD cost using per-1M-token rates (rounded to Numeric(10, 4))."""
    lowered = model.strip().lower()
    rates = GEMINI_PRICING_PER_1M.get(lowered)
    if rates is None:
        if "flash-lite" in lowered:
            rates = (0.30, 2.50)
        elif "flash" in lowered:
            rates = (0.75, 3.75)
        elif "neon" in lowered:
            rates = (3.00, 15.00)
        elif "carbon" in lowered:
            rates = (4.00, 20.00)
        else:
            rates = (1.50, 7.50)
    in_rate, out_rate = rates
    raw_cost = (max(0, prompt_tokens) * in_rate + max(0, completion_tokens) * out_rate) / 1_000_000
    return round(raw_cost, 4)


def extract_gemini_text(data: dict[str, Any]) -> str:
    """Extract final candidate text while skipping internal thinking parts."""
    candidates = data.get("candidates") or []
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0] if isinstance(candidates[0], dict) else {}
    raw_content = first.get("content")
    content = raw_content if isinstance(raw_content, dict) else {}
    parts = content.get("parts") or []
    if not isinstance(parts, list):
        return ""
    chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("thought") is True:
            continue
        text = part.get("text")
        if isinstance(text, str):
            chunks.append(text)
    return "".join(chunks).strip()


def extract_gemini_usage(data: dict[str, Any]) -> tuple[int, int]:
    """Return (prompt_tokens, completion_tokens_including_thinking) from usageMetadata."""
    raw_usage = data.get("usageMetadata")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    prompt_tokens = safe_nonneg_int(usage.get("promptTokenCount"))
    candidates_tokens = safe_nonneg_int(usage.get("candidatesTokenCount"))
    thoughts_tokens = safe_nonneg_int(usage.get("thoughtsTokenCount"))
    return prompt_tokens, candidates_tokens + thoughts_tokens


def build_prompt_messages(
    *,
    question: str,
    context_hint: str,
    expected_facts: list[str],
    contract_type: str,
    json_schema: dict[str, Any] | None,
    chunking: str,
) -> tuple[str, str]:
    system_parts = [
        f"You are an evaluation candidate running under config variant: {chunking}.",
        f"Context hint: {context_hint}.",
        f"Required contract: {contract_type}.",
    ]
    if contract_type == "JSON Schema" and json_schema is not None:
        system_parts.append(
            "Return strictly valid raw JSON with zero markdown fences conforming to schema:\n"
            + json.dumps(json_schema)
        )
    if expected_facts:
        system_parts.append("Verify and address these expectations without fabrication.")
    return "\n".join(system_parts), question


class GeminiProvider:
    """Async Google Gemini REST provider with transient error & 429 Retry-After handling."""

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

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
    ) -> ProviderResult:
        settings = get_settings()
        api_key = settings.gemini_api_key.get_secret_value().strip()
        if not api_key:
            raise ProviderError("GEMINI_API_KEY is not configured.")
        if not _SAFE_GEMINI_MODEL_RE.match(model) or ".." in model:
            raise ProviderError("Invalid Gemini model identifier.")

        sys_prompt, user_prompt = build_prompt_messages(
            question=question,
            context_hint=context_hint,
            expected_facts=expected_facts,
            contract_type=contract_type,
            json_schema=json_schema,
            chunking=chunking,
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.1},
        }
        if contract_type == "JSON Schema":
            payload["generationConfig"]["responseMimeType"] = "application/json"

        start = time.monotonic()
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            follow_redirects=False,
        )
        try:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                follow_redirects=False,
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            detail = redact_secrets(str(exc).strip()) or type(exc).__name__
            raise RetryableProviderError(f"Gemini transport error: {detail}") from exc
        finally:
            if owns_client:
                await client.aclose()

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        if resp.status_code in _RETRYABLE_STATUSES:
            retry_after = parse_retry_after_seconds(resp.headers.get("Retry-After"))
            safe_err = sanitize_provider_error(resp.text[:MAX_ERROR_CHARS], max_length=200)
            raise RetryableProviderError(
                f"Gemini transient HTTP {resp.status_code}: {safe_err}",
                status_code=resp.status_code,
                retry_after_sec=retry_after,
            )
        if resp.status_code >= 400:
            safe_err = sanitize_provider_error(resp.text[:MAX_ERROR_CHARS], max_length=200)
            raise ProviderError(
                f"Gemini HTTP {resp.status_code}: {safe_err}",
                status_code=resp.status_code,
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(f"Gemini endpoint returned invalid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ProviderError("Gemini endpoint returned unexpected payload type.")
        output = extract_gemini_text(data)
        prompt_tokens, completion_tokens = extract_gemini_usage(data)

        return ProviderResult(
            output=redact_secrets(output),
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=estimate_gemini_cost(model, prompt_tokens, completion_tokens),
            retrieved_chunks=3,
        )
