#!/usr/bin/env python3
"""Zero-dependency EvalGate CI trigger and terminal verdict gate."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

MAX_RESPONSE_BYTES = 1_048_576
MAX_SUMMARY_BYTES = 900_000
MAX_ERROR_LOG_CHARS = 400
HTTP_TIMEOUT_SEC = 15.0

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PROJECT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}/[a-z0-9][a-z0-9._-]{0,63}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_AWS_IPV6_METADATA = ipaddress.ip_address("fd00:ec2::254")

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Authorization:\s*Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Authorization:\s*Basic\s+)[A-Za-z0-9+/=._\-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (
        re.compile(
            r"((?:x-api-key|x-goog-api-key)(?:[\"']?\s*[:=]\s*[\"']?))[^\s\"',}]+",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\bBasic\s+[A-Za-z0-9+/=]{16,}", re.IGNORECASE), "Basic [REDACTED]"),
    (
        re.compile(
            r"([?&](?:key|api_key|apiKey|token|access_token)=)[^&#\s\"'<>]+",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), "[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"\beg_live_[A-Za-z0-9_\-]+"), "[REDACTED]"),
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED]",
    ),
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED]"),
    (
        re.compile(
            r"((?:https?|postgres(?:ql)?(?:\+\w+)?|rediss?)://[^:\s/@\"']*:)[^@\s/\"']+(@)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]\2",
    ),
)


class UrlValidationError(ValueError):
    """Raised when a configured URL fails scheme, syntax, or SSRF policy validation."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirects are disallowed ({code}).",
            headers,
            fp,
        )


def _build_opener() -> urllib.request.OpenerDirector:
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.HTTPHandler())
    opener.add_handler(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(_NoRedirectHandler())
    return opener


_HTTP_OPENER = _build_opener()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _redact_secrets(text: str, *, extra_secrets: tuple[str, ...] = ()) -> str:
    cleaned = text
    for secret in extra_secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _sanitize_text(value: str, *, max_len: int) -> str:
    collapsed = " ".join(_CONTROL_CHARS_RE.sub(" ", value).split())
    return collapsed[:max_len]


def _sanitize_md_inline(value: str, *, max_len: int = 240) -> str:
    clean = _sanitize_text(value, max_len=max_len)
    return (
        clean.replace("`", "'")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _is_blocked_ip(ip_str: str, *, allow_private_and_loopback: bool) -> bool:
    addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or bool(getattr(addr, "is_site_local", False))
        or addr == _AWS_IPV6_METADATA
    ):
        return True

    if not allow_private_and_loopback:
        if addr.is_loopback or addr.is_private or not addr.is_global:
            return True
        if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
            return True

    return False


def _validate_url(
    raw_url: str,
    *,
    name: str,
    allow_http: bool,
    allow_private_and_loopback: bool,
) -> str:
    cleaned = raw_url.strip()
    if not cleaned:
        raise UrlValidationError(f"{name} must not be empty.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise UrlValidationError(f"{name} contains disallowed whitespace or control characters.")

    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    allowed_schemes = {"https", "http"} if allow_http else {"https"}
    if scheme not in allowed_schemes:
        expected = "http(s)" if allow_http else "https"
        raise UrlValidationError(f"{name} must use an {expected} URL.")

    if parsed.username is not None or parsed.password is not None:
        raise UrlValidationError(f"{name} must not contain embedded credentials.")
    if parsed.fragment:
        raise UrlValidationError(f"{name} must not contain URL fragments.")

    hostname = parsed.hostname
    if not hostname:
        raise UrlValidationError(f"{name} must include a valid hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UrlValidationError(f"{name} has an invalid port.") from exc
    if port is None:
        port = 443 if scheme == "https" else 80
    elif port < 1 or port > 65535:
        raise UrlValidationError(f"{name} port is out of valid range.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_blocked_ip(str(ip_literal), allow_private_and_loopback=allow_private_and_loopback):
            raise UrlValidationError(f"{name} points to a blocked IP address range.")
    else:
        try:
            addrinfo = socket.getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)
        except OSError as exc:
            raise UrlValidationError(f"{name} DNS lookup failed for '{hostname}': {exc}") from exc
        if not addrinfo:
            raise UrlValidationError(f"{name} DNS returned zero addresses for '{hostname}'.")
        for _family, _socktype, _proto, _canon, sockaddr in addrinfo:
            ip_raw = str(sockaddr[0])
            if _is_blocked_ip(ip_raw, allow_private_and_loopback=allow_private_and_loopback):
                raise UrlValidationError(f"{name} hostname resolved to a blocked IP range.")

    return cleaned.rstrip("/")


def _parse_bounded_float(name: str, default: str, *, minimum: float, maximum: float) -> float:
    raw = _env(name, default)
    try:
        val = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a valid number.") from exc
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite.")
    return min(maximum, max(minimum, val))


def _read_capped_body(resp: Any) -> str:
    raw_bytes = resp.read(MAX_RESPONSE_BYTES + 1)
    if len(raw_bytes) > MAX_RESPONSE_BYTES:
        raise ValueError(f"HTTP response exceeded {MAX_RESPONSE_BYTES} bytes cap.")
    return bytes(raw_bytes).decode("utf-8", errors="replace")


def _format_error_snippet(payload: Any, *, api_key: str) -> str:
    try:
        serialized = json.dumps(payload, ensure_ascii=True)
    except TypeError:
        serialized = str(payload)
    redacted = _redact_secrets(serialized, extra_secrets=(api_key,))
    return _sanitize_text(redacted, max_len=MAX_ERROR_LOG_CHARS)


def _validate_project_slug(raw_slug: str) -> str | None:
    cleaned = raw_slug.strip()
    if not cleaned:
        return None
    if len(cleaned) > 129 or ".." in cleaned or not _PROJECT_SLUG_RE.fullmatch(cleaned):
        raise ValueError(
            "EVALGATE_PROJECT_SLUG must match strict 'owner/repo' lowercase format."
        )
    return cleaned


def _http_json(
    url: str,
    *,
    api_key: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    project_slug: str | None = None,
    timeout: float = HTTP_TIMEOUT_SEC,
) -> tuple[int, Any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "EvalGate-CI-Gate/1.0",
    }
    if project_slug:
        headers["X-EvalGate-Project"] = project_slug
    if body is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _HTTP_OPENER.open(req, timeout=timeout) as resp:
            raw = _read_capped_body(resp)
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as err:
        try:
            raw = _read_capped_body(err)
        except ValueError as size_exc:
            return err.code, {"error": str(size_exc)}
        finally:
            err.close()
        redacted_raw = _redact_secrets(raw, extra_secrets=(api_key,))
        try:
            parsed = json.loads(redacted_raw) if redacted_raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": redacted_raw[:MAX_ERROR_LOG_CHARS]}
        return err.code, parsed


def _write_step_summary(markdown: str) -> None:
    summary_path = _env("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    encoded = (markdown + "\n").encode("utf-8")
    if len(encoded) > MAX_SUMMARY_BYTES:
        encoded = encoded[: MAX_SUMMARY_BYTES - 16] + b"\n...(truncated)\n"
    try:
        with open(summary_path, "ab") as fh:
            fh.write(encoded)
    except OSError as exc:
        print(f"Warning: unable to write GITHUB_STEP_SUMMARY: {exc}", file=sys.stderr)


def main() -> int:
    raw_api_url = _env("EVALGATE_API_URL")
    api_key = _env("EVALGATE_API_KEY")
    raw_frontend_url = _env("FRONTEND_BASE_URL")
    is_github_actions = _env("GITHUB_ACTIONS").lower() == "true"
    allow_localhost = (not is_github_actions) and (
        _env("EVALGATE_CLI_ALLOW_LOCALHOST").lower() == "true"
    )

    if not raw_api_url:
        print("Error: EVALGATE_API_URL environment variable is required.", file=sys.stderr)
        return 1
    if not api_key:
        print("Error: EVALGATE_API_KEY secret is required.", file=sys.stderr)
        return 1

    try:
        api_url = _validate_url(
            raw_api_url,
            name="EVALGATE_API_URL",
            allow_http=allow_localhost,
            allow_private_and_loopback=allow_localhost,
        )
        frontend_url = (
            _validate_url(
                raw_frontend_url,
                name="FRONTEND_BASE_URL",
                allow_http=allow_localhost,
                allow_private_and_loopback=allow_localhost,
            )
            if raw_frontend_url
            else api_url
        )
        raw_target_url = _env("TARGET_URL")
        allow_insecure_target = (not is_github_actions) and (
            _env("ALLOW_INSECURE_TARGET_HTTP").lower() == "true"
        )
        target_url = (
            _validate_url(
                raw_target_url,
                name="TARGET_URL",
                allow_http=allow_insecure_target,
                allow_private_and_loopback=False,
            )
            if raw_target_url
            else None
        )
        poll_interval = _parse_bounded_float(
            "POLL_INTERVAL_SEC", "2", minimum=1.0, maximum=60.0
        )
        timeout_sec = _parse_bounded_float(
            "TIMEOUT_SEC", "600", minimum=10.0, maximum=840.0
        )
        project_slug = _validate_project_slug(_env("EVALGATE_PROJECT_SLUG"))
    except ValueError as exc:
        safe_msg = _redact_secrets(str(exc), extra_secrets=(api_key,))
        print(f"Configuration error: {safe_msg}", file=sys.stderr)
        return 1

    raw_pr = _env("PR_NUMBER")
    pr_number = int(raw_pr) if raw_pr.isascii() and raw_pr.isdigit() and int(raw_pr) > 0 else None
    branch = _sanitize_text(_env("BRANCH", "main") or "main", max_len=160)
    commit_sha = _sanitize_text(_env("COMMIT_SHA", "head") or "head", max_len=40)
    provider = _sanitize_text(_env("PROVIDER"), max_len=64) or None
    model = _sanitize_text(
        _env("MODEL", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite", max_len=120
    )
    raw_variant = _env("CONFIG_VARIANT") or _env("CHUNKING", "default") or "default"
    variant = _sanitize_text(raw_variant, max_len=80)
    suite_name = _sanitize_text(
        _env("SUITE_NAME", "codebase-ai-core") or "codebase-ai-core", max_len=120
    )
    author = _sanitize_text(_env("AUTHOR", "github-actions") or "github-actions", max_len=120)
    default_title = f"PR #{pr_number}: {branch}" if pr_number is not None else f"{branch} CI eval"
    title = _sanitize_text(_env("TITLE") or default_title, max_len=255)

    trigger_payload: dict[str, Any] = {
        "branch": branch,
        "commitSha": commit_sha,
        "prNumber": pr_number,
        "title": title,
        "author": author,
        "suiteName": suite_name,
        "model": model,
        "chunking": variant,
        "configVariant": variant,
    }
    if provider is not None:
        trigger_payload["provider"] = provider
    if target_url is not None:
        trigger_payload["targetUrl"] = target_url

    try:
        status, resp = _http_json(
            f"{api_url}/api/v1/runs",
            api_key=api_key,
            method="POST",
            payload=trigger_payload,
            project_slug=project_slug,
            timeout=min(HTTP_TIMEOUT_SEC, timeout_sec),
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        safe_exc = _redact_secrets(str(exc), extra_secrets=(api_key,))
        print(f"Failed to contact EvalGate API: {safe_exc}", file=sys.stderr)
        return 1

    if status not in (200, 201, 202):
        snippet = _format_error_snippet(resp, api_key=api_key)
        print(f"Failed to trigger EvalGate run (HTTP {status}): {snippet}", file=sys.stderr)
        return 1

    run = resp.get("run") if isinstance(resp, dict) else None
    run_id = str(run.get("id", "")).strip() if isinstance(run, dict) else ""
    if not run_id or ".." in run_id or not _RUN_ID_RE.fullmatch(run_id):
        snippet = _format_error_snippet(resp, api_key=api_key)
        print(f"Malformed POST /api/v1/runs response: {snippet}", file=sys.stderr)
        return 1

    encoded_run_id = urllib.parse.quote(run_id, safe="")
    project_qs = (
        f"?project={urllib.parse.quote(project_slug, safe='')}" if project_slug else ""
    )
    diff_url = f"{frontend_url}/runs/{encoded_run_id}{project_qs}"
    print(f"EvalGate run triggered: {run_id}")
    print(f"Inspect live diff: {diff_url}")

    deadline = time.monotonic() + timeout_sec
    transient_failures = 0
    detail_url = f"{api_url}/api/v1/runs/{encoded_run_id}"

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        req_timeout = min(HTTP_TIMEOUT_SEC, max(1.0, remaining))
        try:
            get_status, detail = _http_json(
                detail_url,
                api_key=api_key,
                method="GET",
                project_slug=project_slug,
                timeout=req_timeout,
            )
        except (
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            json.JSONDecodeError,
        ) as exc:
            transient_failures += 1
            if transient_failures > 5:
                safe_exc = _redact_secrets(str(exc), extra_secrets=(api_key,))
                print(f"Polling aborted after network errors: {safe_exc}", file=sys.stderr)
                return 1
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
            continue

        if get_status >= 500:
            transient_failures += 1
            if transient_failures > 5:
                print(
                    f"Polling aborted after repeated HTTP {get_status} errors.",
                    file=sys.stderr,
                )
                return 1
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
            continue

        if get_status != 200:
            snippet = _format_error_snippet(detail, api_key=api_key)
            print(f"Unexpected HTTP {get_status} polling run {run_id}: {snippet}", file=sys.stderr)
            return 1

        transient_failures = 0
        current = detail.get("run") if isinstance(detail, dict) else None
        if not isinstance(current, dict):
            print(f"Malformed run payload for {run_id}.", file=sys.stderr)
            return 1

        verdict = _sanitize_text(str(current.get("verdict", "RUNNING")), max_len=32)
        if verdict == "RUNNING":
            progress = _sanitize_text(str(current.get("completedAt", "RUNNING")), max_len=64)
            print(f"  Status: {progress}")
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
            continue

        pass_rate = float(current.get("passRate") or 0.0)
        p95 = int(current.get("p95LatencyMs") or 0)
        cost_usd = float(current.get("costUsd") or 0.0)
        schema_errors = int(current.get("schemaErrors") or 0)
        provider_error_count = int(current.get("providerErrorCount") or 0)
        run_provider = _sanitize_text(
            str(current.get("provider") or provider or ""), max_len=64
        )
        is_mock = run_provider == "mock-deterministic"
        raw_violations = current.get("ruleViolations")
        violations = (
            [
                _redact_secrets(_sanitize_text(str(item), max_len=240), extra_secrets=(api_key,))
                for item in raw_violations
            ]
            if isinstance(raw_violations, list)
            else []
        )

        mode_tag = " [MOCK]" if is_mock else ""
        print(f"\nEvalGate Terminal Verdict: {verdict}{mode_tag}")
        print(
            f"Pass rate: {pass_rate:.1f}% | p95: {p95}ms | "
            f"Cost: ${cost_usd:.4f} | Schema errors: {schema_errors} | "
            f"Provider errors: {provider_error_count}"
        )
        print(f"Diff link: {diff_url}")
        if violations:
            print("Violations:")
            for item in violations:
                print(f"  - {item}")

        safe_suite = _sanitize_md_inline(suite_name, max_len=120)
        safe_version = _sanitize_md_inline(str(current.get("suiteVersion", "")), max_len=32)
        safe_model = _sanitize_md_inline(model, max_len=120)
        safe_variant = _sanitize_md_inline(variant, max_len=80)
        safe_verdict = _sanitize_md_inline(verdict, max_len=32)
        safe_provider = _sanitize_md_inline(run_provider or "default", max_len=64)
        mock_badge = " `MOCK`" if is_mock else ""

        summary_lines = [
            f"### EvalGate Gate Verdict: `{safe_verdict}`{mock_badge}",
            "",
            f"- **Suite:** `{safe_suite}` (`{safe_version}`)",
            (
                f"- **Provider / Model / Variant:** `{safe_provider}` · "
                f"`{safe_model}` · `{safe_variant}`"
            ),
            (
                f"- **Pass Rate:** `{pass_rate:.1f}%` | **p95 Latency:** `{p95}ms` | "
                f"**Cost:** `${cost_usd:.4f}` | **Schema Errors:** `{schema_errors}` | "
                f"**Provider Errors:** `{provider_error_count}`"
            ),
            f"- **Dashboard Diff:** [{run_id}]({diff_url})",
        ]
        if violations:
            summary_lines.extend(["", "**Rule Violations:**"])
            summary_lines.extend(
                f"- {_sanitize_md_inline(v, max_len=240)}" for v in violations
            )
        _write_step_summary("\n".join(summary_lines))

        if verdict == "PASS":
            return 0
        if verdict == "CANCELLED":
            print("Run superseded by a newer commit; skipping merge block.")
            return 0
        return 1

    print(
        f"EvalGate run {run_id} timed out after {int(timeout_sec)}s. Diff: {diff_url}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
