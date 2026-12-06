from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.providers.base import ProviderError, ProviderResult, RetryableProviderError
from app.providers.gemini import build_prompt_messages

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class OpenAICompatibleProvider:
    """Async OpenAI-compatible /chat/completions provider adapter."""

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
        api_key = settings.openai_api_key.get_secret_value().strip()
        if not api_key:
            raise ProviderError("OPENAI_API_KEY is not configured.")

        sys_prompt, user_prompt = build_prompt_messages(
            question=question,
            context_hint=context_hint,
            expected_facts=expected_facts,
            contract_type=contract_type,
            json_schema=json_schema,
            chunking=chunking,
        )
        base_url = settings.openai_base_url.rstrip("/")
        url = f"{base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if contract_type == "JSON Schema":
            payload["response_format"] = {"type": "json_object"}

        start = time.monotonic()
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=5.0),
            follow_redirects=False,
        )
        try:
            resp = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                follow_redirects=False,
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise RetryableProviderError(
                f"OpenAI-compatible transport error: {redact_secrets(str(exc))}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        if resp.status_code in _RETRYABLE_STATUSES:
            raise RetryableProviderError(
                f"OpenAI transient HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise ProviderError(
                f"OpenAI HTTP {resp.status_code}: {redact_secrets(resp.text[:200])}",
                status_code=resp.status_code,
            )

        data = resp.json()
        choices = data.get("choices") or []
        raw_content = choices[0].get("message", {}).get("content") if choices else ""
        output = str(raw_content or "")
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        cost_usd = round((prompt_tokens * 0.000001) + (completion_tokens * 0.000003), 4)

        return ProviderResult(
            output=redact_secrets(output.strip()),
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            retrieved_chunks=3,
        )
