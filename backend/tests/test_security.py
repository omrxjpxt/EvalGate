from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import structlog
from httpx import ASGITransport, AsyncClient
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
from app.main import configure_logging, create_app
from app.models.project import ApiKey, Project
from app.providers.base import ProviderError, RetryableProviderError
from app.providers.gemini import GeminiProvider
from app.providers.http_endpoint import HttpEndpointProvider


def _join(*parts: str) -> str:
    return "".join(parts)


def _load_cli_gate_module() -> Any:
    script_path = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "evalgate_gate.py"
    spec = importlib.util.spec_from_file_location("evalgate_gate_cli", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_unified_redaction_patterns_backend_and_cli() -> None:
    basic_hdr = _join("Authorization: ", "Bas", "ic ", "dXNlcjpwYXNzMTIzNDU2Nzg=")
    basic_tok = _join("Bas", "ic ", "YWxhZGRpbjpvcGVuc2VzYW1l")
    x_api_key = _join("X-API-Key: ", "secret_x_api_value_99")
    x_goog_json = _join('"x-goog-api-key": "', "google_header_tok_88", '"')
    qp_key = _join("https://example.com/v1?key=", "query_secret_111", "&token=", "tok_secret_222")
    qp_access = _join("https://example.com/cb?api_key=", "ak_333", "&access_token=", "at_444")
    http_creds = _join("https://", "alice:", "hunter2pass", "@proxy.example.com/v1")
    redis_empty_user = _join("redis://", ":redisEmptyUserPw@", "redis:6379/0")
    pem_dangling = _join("-----BEGIN ", "EC PRIVATE KEY----- trailing")

    samples = [
        (basic_hdr, "dXNlcjpwYXNzMTIzNDU2Nzg="),
        (basic_tok, "YWxhZGRpbjpvcGVuc2VzYW1l"),
        (x_api_key, "secret_x_api_value_99"),
        (x_goog_json, "google_header_tok_88"),
        (qp_key, "query_secret_111"),
        (qp_key, "tok_secret_222"),
        (qp_access, "ak_333"),
        (qp_access, "at_444"),
        (http_creds, "hunter2pass"),
        (redis_empty_user, "redisEmptyUserPw"),
        (pem_dangling, "BEGIN EC PRIVATE KEY"),
    ]

    cli_mod = _load_cli_gate_module()
    for raw, secret_fragment in samples:
        assert secret_fragment not in redact_secrets(raw), f"Backend missed: {raw}"
        assert secret_fragment not in cli_mod._redact_secrets(raw), f"CLI missed: {raw}"


async def test_providers_redact_full_error_buffer_before_truncating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)

    # Straddle the 200-char boundary: 188 pad chars + 38-char synthetic token.
    straddle_token = _join("sk", "-BoundaryLeakPrefix9876543210abcdefgh")
    body = ("a" * 188) + straddle_token + (" b" * 400)

    http_provider = HttpEndpointProvider()
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post("https://93.184.216.34/api/query").mock(
            return_value=httpx.Response(500, content=body.encode("utf-8"))
        )
        with pytest.raises(RetryableProviderError) as exc_http:
            await http_provider.generate(
                case_key="TC-001",
                title="Boundary test",
                category="rag-grounding",
                question="Q",
                context_hint="src/",
                expected_facts=[],
                contract_type="Grounded Prose",
                json_schema=None,
                model="http-target",
                chunking="custom",
                branch="pr-1",
                commit_sha="bnd1",
                target_url="https://staging.example.com/api/query",
            )
    assert "BoundaryLeak" not in str(exc_http.value)
    assert len(str(exc_http.value)) <= 240

    # Gemini provider must also redact before truncating to 200 chars.
    monkeypatch.setattr(get_settings(), "gemini_api_key", SecretStr("dummy-local-key"))
    gemini_token = _join("AI", "zaSyBoundaryGeminiLeak1234567890abcd")
    gemini_body = ("g" * 188) + gemini_token + (" x" * 400)
    gemini_provider = GeminiProvider()
    gemini_url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        "models/gemini-3.5-flash-lite:generateContent"
    )
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(gemini_url).mock(return_value=httpx.Response(400, text=gemini_body))
        with pytest.raises(ProviderError) as exc_gem:
            await gemini_provider.generate(
                case_key="TC-001",
                title="Gemini boundary",
                category="citations",
                question="Q",
                context_hint="src/",
                expected_facts=[],
                contract_type="Grounded Prose",
                json_schema=None,
                model="gemini-3.5-flash-lite",
                chunking="default",
                branch="main",
                commit_sha="bnd2",
            )
    assert "BoundaryGemini" not in str(exc_gem.value)
    assert len(str(exc_gem.value)) <= 230


async def test_production_disables_openapi_enforces_hsts_csp_and_rejects_localhost_cors() -> None:
    with pytest.raises(ValidationError, match="Localhost"):
        Settings(
            environment="production",
            cors_allow_origins=["http://localhost:3000"],
        )

    prod_settings = Settings(
        environment="production",
        cors_allow_origins=["https://evalgate.example.com"],
    )
    prod_app = create_app(prod_settings)
    transport = ASGITransport(app=prod_app)
    async with AsyncClient(transport=transport, base_url="https://evalgate.example.com") as ac:
        for doc_path in ("/docs", "/redoc", "/openapi.json"):
            res = await ac.get(doc_path)
            assert res.status_code == 404, f"{doc_path} must be disabled in production"

        health = await ac.get("/healthz")
        assert health.status_code == 200
        assert "default-src 'self'" in health.headers.get("Content-Security-Policy", "")
        assert "frame-ancestors 'none'" in health.headers.get("Content-Security-Policy", "")
        assert (
            health.headers.get("Strict-Transport-Security")
            == "max-age=31536000; includeSubDomains"
        )


def test_cli_gate_ssrf_fails_closed_on_dns_and_locks_out_insecure_http_in_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_mod = _load_cli_gate_module()

    def _dns_fail(*_args: object, **_kwargs: object) -> list[object]:
        raise OSError("temporary resolution failure")

    monkeypatch.setattr(socket, "getaddrinfo", _dns_fail)
    with pytest.raises(cli_mod.UrlValidationError, match="DNS lookup failed"):
        cli_mod._validate_url(
            "https://unresolvable.example.com/eval",
            name="TARGET_URL",
            allow_http=False,
            allow_private_and_loopback=False,
        )

    assert cli_mod._is_blocked_ip("fec0::1", allow_private_and_loopback=True) is True
    assert cli_mod._is_blocked_ip("240.0.0.1", allow_private_and_loopback=True) is True
    assert cli_mod._is_blocked_ip("::ffff:127.0.0.1", allow_private_and_loopback=False) is True
    assert cli_mod._is_blocked_ip("::ffff:169.254.169.254", allow_private_and_loopback=True) is True
    assert cli_mod._is_blocked_ip("100.64.0.10", allow_private_and_loopback=False) is True

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("ALLOW_INSECURE_TARGET_HTTP", "true")
    monkeypatch.setenv("EVALGATE_API_URL", "https://api.example.com")
    monkeypatch.setenv("EVALGATE_API_KEY", _join("eg_live", "_ci123456_synthetic_token"))
    monkeypatch.setenv("TARGET_URL", "http://example.com/eval")

    def _public_dns(host: str, port: int, family: int = 0, type: int = 0) -> list[object]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", _public_dns)
    assert cli_mod.main() == 1


async def test_request_dtos_reject_unknown_extra_fields(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    bad_run = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "main",
            "commitSha": "ext001",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "unexpectedField": "injected",
        },
    )
    assert bad_run.status_code == 422

    bad_policy = await client.put(
        "/api/v1/policies",
        headers=headers,
        json={
            "minPassRatePct": 90.0,
            "maxPassDropPct": 5.0,
            "minAvgJudgeScore": 4.0,
            "blockOnCriticalRegression": True,
            "p95LatencyCeilingMs": 3000,
            "maxCostIncreasePct": 25.0,
            "strictJsonSchema": True,
            "requireGroundedCitations": True,
            "protectedBranch": "main",
            "statusCheckContext": "evalgate / core",
            "triggerEvents": "pull_request",
            "isAdmin": True,
        },
    )
    assert bad_policy.status_code == 422

    bad_case = await client.post(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        json={
            "title": "Extra field check",
            "category": "citations",
            "question": "What does auth do?",
            "evilExtra": "nope",
        },
    )
    assert bad_case.status_code == 422


async def test_sse_stream_releases_db_transaction_and_last_used_at_throttled(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    from unittest.mock import MagicMock

    from sqlalchemy import select
    from starlette.requests import Request

    from app.api.v1.runs import stream_run_progress
    from app.core.security import authenticate_api_key_context
    from app.models.eval import EvalRun
    from app.models.project import ApiKey, Project

    # First auth stamps last_used_at; immediate second auth within 60s skips UPDATE/dirty flag.
    ctx1 = await authenticate_api_key_context(
        db_session, seeded_api_key, required_scope="runs:read"
    )
    first_ts = ctx1.api_key.last_used_at
    assert first_ts is not None
    await db_session.commit()

    ctx2 = await authenticate_api_key_context(
        db_session, seeded_api_key, required_scope="runs:read"
    )
    assert ctx2.api_key.last_used_at == first_ts
    assert ctx2.api_key not in db_session.dirty

    # Verify stream_run_progress commits/releases transaction before streaming starts.
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    running = (
        await db_session.execute(
            select(EvalRun).where(EvalRun.project_id == project.id, EvalRun.slug == "run-canary-43")
        )
    ).scalar_one()
    running.verdict = "RUNNING"
    await db_session.flush()

    mock_req = MagicMock(spec=Request)
    resp = await stream_run_progress(
        run_id="run-canary-43",
        request=mock_req,
        project=project,
        db=db_session,
    )
    assert resp.status_code == 200
    assert not db_session.in_transaction()

    key_row = (
        await db_session.execute(select(ApiKey).where(ApiKey.id == ctx1.api_key.id))
    ).scalar_one()
    assert key_row.last_used_at is not None
