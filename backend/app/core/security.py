from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.project import ApiKey, Project

API_KEY_MIN_LENGTH = 24
API_KEY_MAX_LENGTH = 256

PROJECT_SCOPES: tuple[str, ...] = (
    "runs:read",
    "runs:write",
    "suites:read",
    "suites:write",
    "policy:read",
    "policy:write",
)

OPERATOR_SCOPES: tuple[str, ...] = (
    "projects:read",
    "projects:write",
    *PROJECT_SCOPES,
)

PROJECT_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}/[a-z0-9][a-z0-9._-]{0,63}$")


def is_valid_project_slug(slug: str) -> bool:
    """Validate owner/repo slug format and block path traversal sequences."""
    if not isinstance(slug, str) or ".." in slug:
        return False
    return bool(PROJECT_SLUG_RE.match(slug))


def compute_key_hash(key_salt: bytes, raw_key: str) -> str:
    """Compute hex SHA-256 digest of salted raw API key."""
    return hashlib.sha256(key_salt + raw_key.encode("utf-8")).hexdigest()


def parse_api_key_prefix(raw_key: str) -> str | None:
    """Extract lookup prefix `eg_live_<id>` if token satisfies eg_live format."""
    if (
        not raw_key.startswith("eg_live_")
        or len(raw_key) < API_KEY_MIN_LENGTH
        or len(raw_key) > API_KEY_MAX_LENGTH
    ):
        return None
    parts = raw_key.split("_", 3)
    if len(parts) != 4 or not parts[2] or not parts[3]:
        return None
    prefix = f"eg_live_{parts[2]}"
    return prefix if len(prefix) <= 20 else prefix[:20]


def generate_api_key(raw_override: str | None = None) -> tuple[str, str, bytes, str]:
    """Generate `(raw_key, key_prefix, key_salt, key_hash)` without retaining plaintext."""
    if raw_override is not None:
        parsed_prefix = parse_api_key_prefix(raw_override)
        if parsed_prefix is None:
            raise ValueError("API key must follow 'eg_live_<prefix>_<secret>' format")
        raw_key = raw_override
        key_prefix = parsed_prefix
    else:
        prefix_id = secrets.token_hex(4)
        secret_part = secrets.token_urlsafe(32)
        key_prefix = f"eg_live_{prefix_id}"
        raw_key = f"{key_prefix}_{secret_part}"

    key_salt = os.urandom(16)
    key_hash = compute_key_hash(key_salt, raw_key)
    return raw_key, key_prefix, key_salt, key_hash


class AuthFailure(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class AuthContext:
    api_key: ApiKey
    bound_project: Project | None

    @property
    def is_operator(self) -> bool:
        return self.api_key.project_id is None


async def authenticate_api_key_context(
    db: AsyncSession,
    raw_key: str,
    required_scope: str | None = None,
    allowed_scopes: Sequence[str] | None = None,
) -> AuthContext:
    """Verify salted SHA-256 key in constant time and enforce scope requirements."""
    key_prefix = parse_api_key_prefix(raw_key)
    if key_prefix is None:
        raise AuthFailure(401, "UNAUTHORIZED", "Invalid or missing API key.")

    now = datetime.now(UTC)
    stmt = (
        select(ApiKey)
        .options(selectinload(ApiKey.project))
        .where(
            ApiKey.key_prefix == key_prefix,
            ApiKey.revoked_at.is_(None),
        )
    )
    candidates = list((await db.execute(stmt)).scalars().all())

    matched: ApiKey | None = None
    for candidate in candidates:
        candidate_hash = compute_key_hash(candidate.key_salt, raw_key)
        if hmac.compare_digest(candidate_hash, candidate.key_hash):
            matched = candidate
            break

    if matched is None or (matched.expires_at is not None and matched.expires_at <= now):
        raise AuthFailure(401, "UNAUTHORIZED", "Invalid, expired, or revoked API key.")

    scopes = matched.scopes if isinstance(matched.scopes, list) else []
    if required_scope is not None and required_scope not in scopes:
        raise AuthFailure(
            403,
            "INSUFFICIENT_SCOPE",
            f"API key lacks required scope '{required_scope}'.",
        )
    if allowed_scopes is not None and not any(scope in scopes for scope in allowed_scopes):
        expected = ", ".join(allowed_scopes)
        raise AuthFailure(
            403,
            "INSUFFICIENT_SCOPE",
            f"API key lacks any required scope ({expected}).",
        )

    if matched.project_id is not None and matched.project is None:
        raise AuthFailure(401, "UNAUTHORIZED", "API key is not bound to an active project.")

    if matched.last_used_at is None or (now - matched.last_used_at).total_seconds() >= 60:
        matched.last_used_at = now
        await db.flush()
    return AuthContext(api_key=matched, bound_project=matched.project)


async def authenticate_api_key(
    db: AsyncSession,
    raw_key: str,
    required_scope: str | None = None,
) -> tuple[Project, ApiKey]:
    """Verify a project-scoped salted SHA-256 key and return `(project, api_key)`."""
    ctx = await authenticate_api_key_context(db, raw_key, required_scope=required_scope)
    if ctx.bound_project is None:
        raise AuthFailure(
            403,
            "INSUFFICIENT_SCOPE",
            "Expected a project-scoped API key.",
        )
    return ctx.bound_project, ctx.api_key
