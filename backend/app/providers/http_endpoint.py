from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.redaction import redact_secrets, sanitize_provider_error
from app.core.ssrf import SSRFValidationError, prepare_pinned_target
from app.providers.base import (
    ProviderError,
    ProviderResult,
    RetryableProviderError,
    safe_nonneg_float,
    safe_nonneg_int,
)

MAX_RESPONSE_BYTES = 1_048_576
MAX_ERROR_BYTES = 8_192
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


async def _read_bounded_bytes(resp: httpx.Response, *, max_bytes: int, error_msg: str) -> bytes:
    """Stream response chunks up to `max_bytes`, failing closed if exceeded."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ProviderError(error_msg)
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_error_excerpt(resp: httpx.Response) -> str:
    """Read a bounded error body, redact secrets BEFORE truncating, and bound length."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.aiter_bytes():
        remaining = MAX_ERROR_BYTES - total
        if remaining <= 0:
            break
        chunks.append(chunk[:remaining])
        total += min(len(chunk), remaining)
        if total >= MAX_ERROR_BYTES:
            break
    decoded = b"".join(chunks).decode("utf-8", errors="replace")
    return sanitize_provider_error(decoded, max_length=200)


class HttpEndpointProvider:
    """SSRF-guarded HTTP endpoint evaluator with DNS pinning and secret redaction."""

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
        if not target_url:
            raise ProviderError("HTTP Endpoint Mode requires targetUrl.")

        settings = get_settings()
        try:
            pinned = await prepare_pinned_target(
                target_url,
                allow_insecure_http=settings.allow_insecure_target_http,
                allow_local_targets=settings.allow_local_targets,
            )
        except SSRFValidationError as exc:
            raise ProviderError(f"SSRF check blocked targetUrl: {exc}") from exc

        payload = {
            "caseId": case_key,
            "question": question,
            "contextHint": context_hint,
            "chunking": chunking,
            "contractType": contract_type,
        }
        headers = {
            "Host": pinned.host_header,
            "Content-Type": "application/json",
            "User-Agent": "EvalGate-Runner/0.1",
        }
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
                        f"HTTP endpoint attempted disallowed redirect ({resp.status_code}).",
                        status_code=resp.status_code,
                    )
                if resp.status_code in _RETRYABLE_STATUSES:
                    msg = await _read_error_excerpt(resp)
                    raise RetryableProviderError(
                        f"HTTP endpoint transient {resp.status_code}: {msg}",
                        status_code=resp.status_code,
                    )
                if resp.status_code >= 400:
                    msg = await _read_error_excerpt(resp)
                    raise ProviderError(
                        f"HTTP endpoint rejected {resp.status_code}: {msg}",
                        status_code=resp.status_code,
                    )

                raw_bytes = await _read_bounded_bytes(
                    resp,
                    max_bytes=MAX_RESPONSE_BYTES,
                    error_msg=f"HTTP endpoint response exceeded {MAX_RESPONSE_BYTES} bytes cap.",
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            detail = redact_secrets(str(exc).strip()) or type(exc).__name__
            raise RetryableProviderError(f"HTTP endpoint transport error: {detail}") from exc
        finally:
            if owns_client:
                await client.aclose()

        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        decoded = raw_bytes.decode("utf-8", errors="replace").strip()
        retrieved_chunks = 3
        prompt_tokens = 1400
        completion_tokens = max(32, len(decoded) // 4)
        cost_usd = 0.0
        output_text = decoded

        try:
            parsed = json.loads(decoded)
            if isinstance(parsed, dict) and "output" in parsed:
                raw_out = parsed["output"]
                output_text = raw_out if isinstance(raw_out, str) else json.dumps(raw_out, indent=2)
                retrieved_chunks = safe_nonneg_int(
                    parsed.get("retrievedChunks"), default=retrieved_chunks
                )
                prompt_tokens = safe_nonneg_int(
                    parsed.get("promptTokens"), default=prompt_tokens
                )
                cost_usd = safe_nonneg_float(parsed.get("costUsd"), default=0.0)
        except json.JSONDecodeError:
            pass

        return ProviderResult(
            output=redact_secrets(output_text),
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            retrieved_chunks=retrieved_chunks,
        )
