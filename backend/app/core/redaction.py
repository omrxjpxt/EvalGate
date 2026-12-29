import re
from typing import Any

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


def redact_secrets(text: str) -> str:
    """Scrub API keys, bearer tokens, GitHub tokens, PEM keys, and DSN passwords synchronously."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


MAX_PROVIDER_ERROR_LENGTH = 512


def sanitize_provider_error(text: str, *, max_length: int = MAX_PROVIDER_ERROR_LENGTH) -> str:
    """Redact secrets before collapsing whitespace and bounding length for DB/UI telemetry."""
    redacted = redact_secrets(text)
    collapsed = re.sub(r"\s+", " ", redacted).strip()
    if len(collapsed) <= max_length:
        return collapsed
    return collapsed[: max_length - 1].rstrip() + "…"


def redact_value(value: Any) -> Any:
    """Recursively sanitize nested dicts/lists/tuples prior to structured log emission."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v) for v in value]
    return value
