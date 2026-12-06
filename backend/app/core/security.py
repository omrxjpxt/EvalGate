import hashlib
import hmac
import os
import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.project import ApiKey, Project

API_KEY_MIN_LENGTH = 24
API_KEY_MAX_LENGTH = 256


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


async def authenticate_api_key(
    db: AsyncSession,
    raw_key: str,
    required_scope: str | None = None,
) -> tuple[Project, ApiKey]:
    """Verify salted SHA-256 key in constant time and enforce optional scope."""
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

    matched.last_used_at = now
    await db.flush()
    return matched.project, matched
