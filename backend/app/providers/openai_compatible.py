from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.core.ssrf import SSRFValidationError, prepare_pinned_target
from app.providers.base import ProviderError, ProviderResult, RetryableProviderError
from app.providers.gemini import build_prompt_messages
from app.providers.http_endpoint import (
    MAX_RESPONSE_BYTES,
    _read_bounded_bytes,
    _read_error_excerpt,
)

_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


def normalize_origin(raw_url: str) -> tuple[str, str, int] | None:
    """Return normalized (scheme, lowercase hostname, explicit/default port) for HTTP(S) URLs."""
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, hostname, port


def should_attach_openai_api_key(endpoint_url: str, configured_base_url: str) -> bool:
    """Allow forwarding the server OpenAI API key ONLY to the configured origin."""
    target_origin = normalize_origin(endpoint_url)
    configured_origin = normalize_origin(configured_base_url)
    return target_origin is not None and target_origin == configured_origin


def build_chat_completions_url(raw_base_url: str) -> str:
    """Normalize an OpenAI-compatible base URL into its /chat/completions endpoint."""
    cleaned = raw_base_url.strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


class OpenAICompatibleProvider:
    """SSRF-pinned async OpenAI-compatible /chat/completions provider adapter.

    Supports OpenAI, Groq, OpenRouter, Ollama (/v1), and vLLM (/v1).
    Authorization header is omitted when no API key is configured (e.g. local Ollama).
    """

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
        raw_base = (target_url or settings.effective_openai_base_url).strip()
        endpoint_url = build_chat_completions_url(raw_base)
        if not endpoint_url:
            raise ProviderError("OpenAI-compatible base URL is not configured.")

        try:
            pinned = await prepare_pinned_target(
                endpoint_url,
                allow_insecure_http=settings.allow_insecure_target_http,
                allow_local_targets=settings.allow_local_targets,
            )
        except SSRFValidationError as exc:
            raise ProviderError(f"SSRF check blocked OpenAI-compatible base URL: {exc}") from exc

        origin_matches_configured = should_attach_openai_api_key(
            endpoint_url, settings.effective_openai_base_url
        )
        api_key = settings.effective_openai_api_key if origin_matches_configured else ""
        if not api_key and not pinned.is_loopback and pinned.hostname.lower() == "api.openai.com":
            raise ProviderError("OPENAI_API_KEY is not configured.")

        sys_prompt, user_prompt = build_prompt_messages(
            question=question,
            context_hint=context_hint,
            expected_facts=expected_facts,
            contract_type=contract_type,
            json_schema=json_schema,
            chunking=chunking,
        )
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

        headers: dict[str, str] = {
            "Host": pinned.host_header,
            "Content-Type": "application/json",
            "User-Agent": "EvalGate-Runner/0.1",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        extensions: dict[str, Any] = {}
        if pinned.pinned_connect_url.startswith("https://"):
            extensions["sni_hostname"] = pinned.hostname

        start = time.monotonic()
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(25.0, connect=5.0, write=10.0, pool=5.0),
            follow_redirects=False,
        )
        try:
            async with client.stream(
                "POST",
                pinned.pinned_connect_url,
                headers=headers,
                json=payload,
                extensions=extensions,
                follow_redirects=False,
            ) as resp:
                if 300 <= resp.status_code < 400:
                    raise ProviderError(
                        f"OpenAI-compatible endpoint attempted disallowed redirect "
                        f"({resp.status_code}).",
                        status_code=resp.status_code,
                    )
                if resp.status_code in _RETRYABLE_STATUSES:
                    msg = await _read_error_excerpt(resp)
                    raise RetryableProviderError(
                        f"OpenAI-compatible transient HTTP {resp.status_code}: {msg}",
                        status_code=resp.status_code,
                    )
                if resp.status_code >= 400:
                    msg = await _read_error_excerpt(resp)
                    raise ProviderError(
                        f"OpenAI-compatible HTTP {resp.status_code}: {msg}",
                        status_code=resp.status_code,
                    )

                raw_bytes = await _read_bounded_bytes(
                    resp,
                    max_bytes=MAX_RESPONSE_BYTES,
                    error_msg=(
                        f"OpenAI-compatible response exceeded {MAX_RESPONSE_BYTES} bytes cap."
                    ),
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise RetryableProviderError(
                f"OpenAI-compatible transport error: {redact_secrets(str(exc))}"
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        try:
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"OpenAI-compatible endpoint returned invalid JSON: {exc.msg}"
            ) from exc

        if not isinstance(data, dict):
            raise ProviderError("OpenAI-compatible endpoint returned unexpected payload type.")

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderError("OpenAI-compatible response missing choices[0].")

        message = choices[0].get("message")
        raw_content = message.get("content") if isinstance(message, dict) else ""
        output = str(raw_content or "").strip()

        raw_usage = data.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        try:
            prompt_tokens = max(0, int(usage.get("prompt_tokens", 0) or 0))
            completion_tokens = max(0, int(usage.get("completion_tokens", 0) or 0))
        except (TypeError, ValueError):
            prompt_tokens = 0
            completion_tokens = 0

        cost_usd = (
            0.0
            if pinned.is_loopback
            else round((prompt_tokens * 0.000001) + (completion_tokens * 0.000003), 4)
        )

        return ProviderResult(
            output=redact_secrets(output),
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            retrieved_chunks=0,
        )
