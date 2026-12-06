from __future__ import annotations

import contextlib
import io
import json
from datetime import UTC, datetime, timedelta

import pytest
import structlog
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings, normalize_async_database_url
from app.core.redaction import redact_secrets, redact_value
from app.core.security import (
    AuthFailure,
    authenticate_api_key,
    compute_key_hash,
    generate_api_key,
    parse_api_key_prefix,
)
from app.main import configure_logging
from app.models.project import ApiKey, Project
from app.providers.base import ProviderError
from app.providers.gemini import GeminiProvider


def _join(*parts: str) -> str:
    return "".join(parts)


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
    bearer_hdr = _join("Authorization: ", "Bear", "er ", "supersecret.jwt.token")
    google_key = _join("AI", "zaSyDummyGoogleKeyValue1234567890abcd")
    openai_key = _join("sk", "-proj-DummyOpenAIKeyValue1234567890")
    gh_classic = _join("ghp", "_abcdefghijklmnopqrstuvwxyz123456")
    eg_key = _join("eg_live", "_9f3a12bc_RandomSecretTokenPayload")
    pg_dsn = _join("postgresql+asyncpg://", "evalgate:", "pgpass123", "@postgres:5432/evalgate")
    redis_dsn = _join("redis://", "default:", "redispass", "@redis:6379/0")
    sample = " ".join([bearer_hdr, google_key, openai_key, gh_classic, eg_key, pg_dsn, redis_dsn])
    cleaned = redact_secrets(sample)
    assert "supersecret" not in cleaned
    assert google_key[:8] not in cleaned
    assert openai_key[:8] not in cleaned
    assert gh_classic[:8] not in cleaned
    assert eg_key[:12] not in cleaned
    assert "pgpass123" not in cleaned
    assert "redispass" not in cleaned
    assert "[REDACTED]" in cleaned

    nested_bearer = _join("Bear", "er ", "secret_bearer_token_12345")
    nested = redact_value({"headers": {"Authorization": nested_bearer}})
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
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_redact_secrets_covers_pem_empty_user_redis_gh_pat_and_structlog_exc_info() -> None:
    pem_block = _join(
        "-----BEGIN ",
        "RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtestpayload\n-----END ",
        "RSA PRIVATE KEY-----",
    )
    gh_oauth = _join("gho", "_abcdefghijklmnopqrstuvwxyz123456")
    gh_pat = _join("github_pat", "_11AAAAAA0123456789_abcdefghijklmnop")
    redis_empty_user = _join("redis://", ":topsecretredis@", "redis:6379/0")
    x_goog = _join("x-goog-api-key: ", "AI", "zaSyDummyHeaderSecret1234567890ab")

    scrubbed = redact_secrets(" | ".join([pem_block, gh_oauth, gh_pat, redis_empty_user, x_goog]))
    assert "MIIEowIBAAKCAQEAtestpayload" not in scrubbed
    assert "topsecretredis" not in scrubbed
    assert gh_oauth[:8] not in scrubbed
    assert gh_pat[:15] not in scrubbed
    assert "DummyHeaderSecret" not in scrubbed

    buf = io.StringIO()
    configure_logging("INFO")
    log = structlog.get_logger("test.redaction")
    leaked_dsn = _join("postgresql://", "produser:", "verysecretdbpw", "@db.internal:5432/evalgate")
    with contextlib.redirect_stdout(buf):
        try:
            raise RuntimeError(f"Connection failed: {leaked_dsn}")
        except RuntimeError:
            log.exception("db_connect_failed")

    log_line = json.loads(buf.getvalue().strip())
    assert "verysecretdbpw" not in log_line["exception"]
    assert "[REDACTED]" in log_line["exception"]


def test_config_normalizes_cloud_database_urls_and_rejects_wildcard_cors() -> None:
    assert (
        normalize_async_database_url("postgres://u:p@host:5432/db?sslmode=require")
        == "postgresql+asyncpg://u:p@host:5432/db?sslmode=require"
    )
    assert (
        normalize_async_database_url("postgresql://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )
    assert (
        normalize_async_database_url("postgresql+asyncpg://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )

    cfg = Settings(database_url="postgres://cloud:pw@pg.render.com:5432/evalgate")  # type: ignore[arg-type]
    assert (
        cfg.database_url.get_secret_value()
        == "postgresql+asyncpg://cloud:pw@pg.render.com:5432/evalgate"
    )

    with pytest.raises(ValidationError, match="Wildcard"):
        Settings(cors_allow_origins=["*"])


async def test_request_id_sanitization_oversized_key_and_path_traversal_guards(
    client: AsyncClient,
    db_session: AsyncSession,
    seeded_api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_api_key_prefix(_join("eg_live", "_12345678_", "a" * 300)) is None

    # Invalid X-Request-Id with spaces/newline-like characters is replaced with generated req_ ID
    bad_req = await client.get(
        "/healthz",
        headers={"X-Request-Id": "evil header value; injected=1"},
    )
    assert bad_req.status_code == 200
    assert bad_req.headers["X-Request-Id"].startswith("req_")
    assert bad_req.headers["X-Frame-Options"] == "DENY"

    # Non-list malformed scopes cannot satisfy substring scope check
    proj = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    raw_bad_scope, prefix_bs, salt_bs, hash_bs = generate_api_key()
    bad_scope_key = ApiKey(
        project_id=proj.id,
        name="malformed-scope",
        key_prefix=prefix_bs,
        key_salt=salt_bs,
        key_hash=hash_bs,
        scopes="runs:read_only",
    )
    db_session.add(bad_scope_key)
    await db_session.flush()
    with pytest.raises(AuthFailure) as exc_scope:
        await authenticate_api_key(db_session, raw_bad_scope, required_scope="runs:read")
    assert exc_scope.value.status_code == 403

    # POST /api/v1/runs rejects path-traversal commitSha and model
    headers = {"Authorization": f"Bearer {seeded_api_key}"}
    bad_sha_resp = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "../../users",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "regex-512",
        },
    )
    assert bad_sha_resp.status_code == 422

    bad_model_resp = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "abc1234",
            "provider": "gemini",
            "model": "gemini-2.0-flash?key=leak",
            "chunking": "regex-512",
        },
    )
    assert bad_model_resp.status_code == 422

    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("dummy"))
    provider = GeminiProvider()
    with pytest.raises(ProviderError, match="Invalid Gemini model"):
        await provider.generate(
            case_key="TC-001",
            title="Test",
            category="citations",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            json_schema=None,
            model="../files",
            chunking="regex-512",
            branch="main",
            commit_sha="abc1234",
        )
