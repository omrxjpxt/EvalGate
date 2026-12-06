from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.providers.base import ProviderError, ProviderResult, RetryableProviderError

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
_SAFE_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,119}$")


def _estimate_gemini_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    if "flash" in model.lower():
        return round((prompt_tokens * 0.0000001) + (completion_tokens * 0.0000004), 4)
    return round((prompt_tokens * 0.00000125) + (completion_tokens * 0.000005), 4)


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
        f"You are evaluating codebase-ai (chunking strategy: {chunking}).",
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
    """Async Google Gemini REST provider with transient error classification."""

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
            raise RetryableProviderError(
                f"Gemini transport error: {redact_secrets(str(exc))}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        if resp.status_code in _RETRYABLE_STATUSES:
            raise RetryableProviderError(
                f"Gemini transient HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"Gemini HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}",
                status_code=resp.status_code,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        output = "".join(str(p.get("text", "")) for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        prompt_tokens = int(usage.get("promptTokenCount", 0))
        completion_tokens = int(usage.get("candidatesTokenCount", 0))

        return ProviderResult(
            output=redact_secrets(output),
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=_estimate_gemini_cost(model, prompt_tokens, completion_tokens),
            retrieved_chunks=3,
        )
