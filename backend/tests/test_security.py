from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_secrets, redact_value
from app.core.security import (
    AuthFailure,
    authenticate_api_key,
    compute_key_hash,
    generate_api_key,
    parse_api_key_prefix,
)
from app.models.project import ApiKey


def test_salted_sha256_hashing_and_prefix_parsing() -> None:
    raw1, prefix1, salt1, digest1 = generate_api_key()
    raw2, prefix2, salt2, digest2 = generate_api_key()

    assert raw1.startswith("eg_live_")
    assert raw2.startswith("eg_live_")
    assert salt1 != salt2
    assert prefix1 == parse_api_key_prefix(raw1)
    assert prefix2 == parse_api_key_prefix(raw2)
    assert digest1 == compute_key_hash(salt1, raw1)
    assert digest1 != digest2
    assert parse_api_key_prefix("bad_token") is None


def test_redact_secrets_scrubs_tokens_and_dsns() -> None:
    sample = (
        "Authorization: Bearer supersecret.jwt.token "
        "AIzaSyDummyGoogleKeyValue1234567890abcd "
        "sk-proj-DummyOpenAIKeyValue1234567890 "
        "ghp_abcdefghijklmnopqrstuvwxyz123456 "
        "eg_live_9f3a12bc_RandomSecretTokenPayload "
        "postgresql+asyncpg://evalgate:pgpass123@postgres:5432/evalgate "
        "redis://default:redispass@redis:6379/0"
    )
    cleaned = redact_secrets(sample)
    assert "supersecret" not in cleaned
    assert "AIzaSy" not in cleaned
    assert "sk-proj" not in cleaned
    assert "ghp_" not in cleaned
    assert "eg_live_" not in cleaned
    assert "pgpass123" not in cleaned
    assert "redispass" not in cleaned
    assert "[REDACTED]" in cleaned

    nested = redact_value({"headers": {"Authorization": "Bearer secret_bearer_token_12345"}})
    assert nested["headers"]["Authorization"] == "Bearer [REDACTED]"


async def test_api_key_auth_revocation_expiry_and_scopes(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    project, key_row = await authenticate_api_key(
        db_session, seeded_api_key, required_scope="runs:read"
    )
    assert project.slug == "acme/codebase-ai"
    assert key_row.last_used_at is not None

    # Wrong secret with valid prefix fails 401
    tampered = f"{key_row.key_prefix}_tamperedsecretvalue1234567890"
    with pytest.raises(AuthFailure) as exc_bad:
        await authenticate_api_key(db_session, tampered)
    assert exc_bad.value.status_code == 401

    # Read-only key rejected on policy:write (403)
    raw_ro, prefix_ro, salt_ro, hash_ro = generate_api_key()
    ro_key = ApiKey(
        project_id=project.id,
        name="readonly",
        key_prefix=prefix_ro,
        key_salt=salt_ro,
        key_hash=hash_ro,
        scopes=["runs:read"],
    )
    db_session.add(ro_key)
    await db_session.flush()

    with pytest.raises(AuthFailure) as exc_scope:
        await authenticate_api_key(db_session, raw_ro, required_scope="policy:write")
    assert exc_scope.value.status_code == 403
    assert exc_scope.value.code == "INSUFFICIENT_SCOPE"

    # Expired key rejected 401
    ro_key.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.flush()
    with pytest.raises(AuthFailure) as exc_exp:
        await authenticate_api_key(db_session, raw_ro)
    assert exc_exp.value.status_code == 401

    # Revoked key rejected 401
    key_row.revoked_at = datetime.now(UTC)
    await db_session.flush()
    with pytest.raises(AuthFailure) as exc_rev:
        await authenticate_api_key(db_session, seeded_api_key)
    assert exc_rev.value.status_code == 401


async def test_http_rejects_missing_auth_with_error_envelope(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/runs")
    assert resp.status_code == 401
    payload = resp.json()
    assert payload["error"]["code"] == "UNAUTHORIZED"
    assert resp.headers.get("X-Request-Id") == payload["error"]["requestId"]
