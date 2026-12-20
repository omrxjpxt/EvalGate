from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redaction import MAX_PROVIDER_ERROR_LENGTH, sanitize_provider_error
from app.db.seed import seed_database
from app.db.session import build_engine
from app.models.eval import EvalResult, EvalRun
from app.models.project import Project
from app.models.suite import DatasetVersion, TestCase
from app.providers.base import ProviderError, ProviderResult, RetryableProviderError
from app.services.runs_presenter import extract_provider_error
from app.worker.tasks import run_evaluation


class _FailingRedactionProvider:
    """Emit synthetic 401/500/timeout errors containing dynamically built credentials."""

    def __init__(self, secret_token: str) -> None:
        self._secret_token = secret_token

    async def generate(
        self,
        *,
        case_key: str,
        **_: Any,
    ) -> ProviderResult:
        auth_header = f"Authorization: Bearer {self._secret_token}"
        if case_key == "TC-001":
            padding = "x" * 600
            raise ProviderError(
                f"HTTP 401 unauthorized ({auth_header}) upstream detail={padding}",
                status_code=401,
            )
        if case_key == "TC-002":
            raise RetryableProviderError(
                f"HTTP 500 internal error ({auth_header})",
                status_code=500,
            )
        raise RetryableProviderError(f"Request timeout after 25s ({auth_header})")


async def test_sanitize_provider_error_redacts_before_bounding() -> None:
    token = "tok_" + secrets.token_hex(20)
    raw = "prefix " * 70 + f"Bearer {token} " + "suffix " * 20
    cleaned = sanitize_provider_error(raw)
    assert len(cleaned) <= MAX_PROVIDER_ERROR_LENGTH
    assert token not in cleaned
    assert cleaned.endswith("…")


async def test_provider_field_and_config_variant_backwards_compat(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    # 1. Existing chunking field still works.
    r1 = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "feat/variant-compat-1",
            "commitSha": "vcompat1",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "ast-treesitter",
        },
    )
    assert r1.status_code == 202
    assert r1.json()["run"]["provider"] == "mock-deterministic"
    assert r1.json()["run"]["chunking"] == "ast-treesitter"

    # 2. New configVariant alias maps into chunking when chunking is omitted.
    r2 = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "feat/variant-compat-2",
            "commitSha": "vcompat2",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "configVariant": "prompt-v2, temp-0.2",
        },
    )
    assert r2.status_code == 202
    assert r2.json()["run"]["chunking"] == "prompt-v2, temp-0.2"

    # 3. Omitting both defaults cleanly to "default".
    r3 = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "feat/variant-compat-3",
            "commitSha": "vcompat3",
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
        },
    )
    assert r3.status_code == 202
    assert r3.json()["run"]["chunking"] == "default"

    # 4. Run list & detail both serialize provider and providerErrorCount.
    list_resp = await client.get("/api/v1/runs", headers=headers)
    assert list_resp.status_code == 200
    items_by_id = {item["id"]: item for item in list_resp.json()["items"]}
    run_id = r2.json()["run"]["id"]
    assert items_by_id[run_id]["provider"] == "mock-deterministic"
    assert items_by_id[run_id]["providerErrorCount"] == 0

    detail_resp = await client.get(f"/api/v1/runs/{run_id}", headers=headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["run"]["provider"] == "mock-deterministic"
    assert detail_resp.json()["run"]["providerErrorCount"] == 0


async def test_worker_persists_redacted_bounded_provider_error_and_separates_from_schema() -> None:
    engine = build_engine(use_null_pool=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    created_run_id: uuid.UUID | None = None
    synthetic_token = "syn_" + secrets.token_hex(18)

    try:
        async with session_factory() as session:
            await seed_database(session)
            project = (
                await session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
            ).scalar_one()
            v24 = (
                await session.execute(
                    select(DatasetVersion).where(DatasetVersion.version == "v2.4")
                )
            ).scalar_one()
            tcs = list(
                (
                    await session.execute(
                        select(TestCase)
                        .where(TestCase.dataset_version_id == v24.id)
                        .order_by(TestCase.sort_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            now = datetime.now(UTC)
            run = EvalRun(
                project_id=project.id,
                dataset_version_id=v24.id,
                label="manual",
                title="Provider error telemetry test",
                branch="feat/error-telemetry",
                commit_sha="errtel1",
                author="tester",
                baseline_branch="main",
                baseline_sha="a81c4f2",
                provider="http-endpoint",
                model="http-target",
                chunking="prompt-v3",
                suite_version="v2.4",
                total_cases=3,
                evaluated_cases=0,
                passed_cases=0,
                verdict="RUNNING",
                last_heartbeat_at=now,
                started_at=now,
                created_at=now,
            )
            session.add(run)
            await session.flush()
            created_run_id = run.id
            await session.commit()

        # Verify TC-001 (401 + >512 chars), TC-002 (500), and TC-003 (timeout).
        provider = _FailingRedactionProvider(synthetic_token)
        verdict = await run_evaluation(
            {
                "session_factory": session_factory,
                "provider": provider,
                "retry_delays": (0.0, 0.0, 0.0),
            },
            str(created_run_id),
        )
        assert verdict == "FAIL"

        async with session_factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(EvalResult).where(EvalResult.eval_run_id == created_run_id)
                    )
                )
                .scalars()
                .all()
            )
            by_key = {r.case_key: r for r in rows}
            assert len(by_key) == len(tcs)

            tc1 = by_key["TC-001"]
            assert tc1.provider_error is not None
            assert len(tc1.provider_error) <= MAX_PROVIDER_ERROR_LENGTH
            assert synthetic_token not in tc1.provider_error
            assert "[REDACTED]" in tc1.provider_error
            assert "401" in tc1.provider_error
            assert tc1.schema_valid is True
            assert tc1.schema_errors == []

            tc2 = by_key["TC-002"]
            assert tc2.provider_error is not None
            assert synthetic_token not in tc2.provider_error
            assert "500" in tc2.provider_error
            assert tc2.schema_errors == []

            tc3 = by_key["TC-003"]
            assert tc3.provider_error is not None
            assert synthetic_token not in tc3.provider_error
            assert "timeout" in tc3.provider_error.lower()

        # Verify API exposes providerError, providerErrorCount, and no synthetic secret leaks.
        async with session_factory() as read_session:
            from httpx import ASGITransport

            from app.core.security import generate_api_key
            from app.db.session import get_db
            from app.main import create_app
            from app.models.project import ApiKey

            app = create_app()

            async def _override_db() -> Any:
                yield read_session

            app.dependency_overrides[get_db] = _override_db
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as api_client:
                raw_k, pfx, salt, digest = generate_api_key()
                project = (
                    await read_session.execute(
                        select(Project).where(Project.slug == "acme/codebase-ai")
                    )
                ).scalar_one()
                tmp_key = ApiKey(
                    project_id=project.id,
                    name="tmp-u3-test",
                    key_prefix=pfx,
                    key_salt=salt,
                    key_hash=digest,
                    scopes=["runs:read"],
                )
                read_session.add(tmp_key)
                await read_session.flush()
                tmp_headers = {"Authorization": f"Bearer {raw_k}"}

                det = await api_client.get(
                    f"/api/v1/runs/{created_run_id}", headers=tmp_headers
                )
                assert det.status_code == 200
                body = det.json()
                assert body["run"]["provider"] == "http-endpoint"
                assert body["run"]["providerErrorCount"] == len(tcs)
                assert body["run"]["schemaErrors"] == 0
                comps = {c["caseId"]: c for c in body["comparisons"]}
                assert synthetic_token not in comps["TC-001"]["candidate"]["providerError"]
                assert "[REDACTED]" in comps["TC-001"]["candidate"]["providerError"]

                lst = await api_client.get("/api/v1/runs", headers=tmp_headers)
                assert lst.status_code == 200
                list_item = next(
                    i for i in lst.json()["items"] if i["id"] == str(created_run_id)
                )
                assert list_item["providerErrorCount"] == len(tcs)
                assert list_item["topRegressions"][0]["reason"].startswith("Provider:")

                await read_session.rollback()
    finally:
        if created_run_id is not None:
            async with session_factory() as cleanup_session:
                await cleanup_session.execute(
                    delete(EvalResult).where(EvalResult.eval_run_id == created_run_id)
                )
                await cleanup_session.execute(
                    delete(EvalRun).where(EvalRun.id == created_run_id)
                )
                await cleanup_session.commit()
        await engine.dispose()


async def test_extract_provider_error_handles_legacy_rationale() -> None:
    token = "tok_" + secrets.token_hex(12)
    fake_res = EvalResult(
        eval_run_id=uuid.uuid4(),
        test_case_id=uuid.uuid4(),
        case_key="TC-001",
        diff_status="FAIL",
        verdict="FAIL",
        model="gemini-2.0-pro-exp",
        chunking="ast-treesitter",
        latency_ms=0,
        cost_usd=0.0,
        judge_score=1.0,
        judge_rationale=f"Provider failed after retries: GEMINI_API_KEY missing Bearer {token}",
        schema_valid=True,
        schema_errors=[],
        provider_error=None,
        citation_grounded=False,
        output="",
    )
    extracted = extract_provider_error(fake_res)
    assert extracted is not None
    assert "GEMINI_API_KEY missing" in extracted
    assert token not in extracted
    assert "[REDACTED]" in extracted
