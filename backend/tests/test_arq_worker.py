from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api.deps import get_enqueue_eval_run
from app.core.security import generate_api_key, parse_api_key_prefix
from app.db.seed import seed_database
from app.db.session import build_engine, get_db
from app.main import create_app
from app.models.eval import EvalResult, EvalRun
from app.models.project import ApiKey, Project
from app.models.suite import DatasetVersion
from app.models.suite import TestCase as SuiteTestCase
from app.providers.base import ProviderResult, RetryableProviderError
from app.providers.mock_deterministic import MockDeterministicProvider
from app.worker.tasks import reap_stale_runs, run_evaluation


def _make_worker_session_factory() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = build_engine(use_null_pool=True)
    factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return engine, factory


class _CountingPartialFailureProvider:
    """Counts calls and forces case #25 (TC-025) to exhaust 4 retries."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self._inner = MockDeterministicProvider()

    async def generate(self, **kwargs: Any) -> ProviderResult:
        case_key = str(kwargs["case_key"])
        self.calls.append(case_key)
        if case_key == "TC-025":
            raise RetryableProviderError("Simulated HTTP 429 rate limit")
        return await self._inner.generate(**kwargs)


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    run_ids: list[uuid.UUID],
    key_prefix: str | None,
) -> None:
    async with session_factory() as session:
        if run_ids:
            await session.execute(delete(EvalRun).where(EvalRun.id.in_(run_ids)))
        if key_prefix is not None:
            await session.execute(delete(ApiKey).where(ApiKey.key_prefix == key_prefix))
        await session.commit()


async def test_force_push_cancels_prior_pr_run_and_worker_aborts() -> None:
    engine, session_factory = _make_worker_session_factory()
    created_ids: list[uuid.UUID] = []
    temp_prefix: str | None = None

    try:
        raw_key, *_ = generate_api_key()
        temp_prefix = parse_api_key_prefix(raw_key)
        async with session_factory() as session:
            await seed_database(session, raw_api_key=raw_key)

        app = create_app()
        enqueued: list[str] = []

        async def _fake_enqueue(run_id: str) -> None:
            enqueued.append(run_id)

        async def _override_get_db() -> AsyncIterator[AsyncSession]:
            async with session_factory() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = _override_get_db
        app.dependency_overrides[get_enqueue_eval_run] = lambda: _fake_enqueue

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {raw_key}"}
            r1 = await client.post(
                "/api/v1/runs",
                headers=headers,
                json={
                    "branch": "feat/rapid-push",
                    "commitSha": "sha1111",
                    "prNumber": 777,
                    "provider": "mock-deterministic",
                    "model": "mock-deterministic",
                    "chunking": "ast-treesitter",
                },
            )
            assert r1.status_code == 202
            run1_id = uuid.UUID(r1.json()["run"]["id"])
            created_ids.append(run1_id)

            # Force-push sha2222 for the same PR must cancel sha1111 atomically
            r2 = await client.post(
                "/api/v1/runs",
                headers=headers,
                json={
                    "branch": "feat/rapid-push",
                    "commitSha": "sha2222",
                    "prNumber": 777,
                    "provider": "mock-deterministic",
                    "model": "mock-deterministic",
                    "chunking": "regex-512",
                },
            )
            assert r2.status_code == 202
            run2_id = uuid.UUID(r2.json()["run"]["id"])
            created_ids.append(run2_id)

            detail1 = await client.get(f"/api/v1/runs/{run1_id}", headers=headers)
            assert detail1.status_code == 200
            assert detail1.json()["run"]["verdict"] == "CANCELLED"
            assert detail1.json()["run"]["supersededByRunId"] == str(run2_id)

            async with client.stream(
                "GET", f"/api/v1/runs/{run1_id}/stream", headers=headers
            ) as stream_resp:
                assert stream_resp.status_code == 200
                assert "no-cache" in stream_resp.headers["cache-control"]
                assert stream_resp.headers["x-accel-buffering"] == "no"
                body = (await stream_resp.aread()).decode("utf-8")
                assert "event: cancelled" in body

        assert enqueued == [str(run1_id), str(run2_id)]

        # Worker executing cancelled run exits immediately without persisting cases
        outcome_cancelled = await run_evaluation(
            {"session_factory": session_factory, "retry_delays": (0.0, 0.0, 0.0)},
            str(run1_id),
        )
        assert outcome_cancelled == "cancelled"

        # Worker completes run2 cleanly with MockDeterministicProvider
        outcome_pass = await run_evaluation(
            {"session_factory": session_factory, "retry_delays": (0.0, 0.0, 0.0)},
            str(run2_id),
        )
        assert outcome_pass == "PASS"

        # Now terminal stream immediately emits completed event cleanly
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            async with client.stream(
                "GET",
                f"/api/v1/runs/{run2_id}/stream",
                headers={"Authorization": f"Bearer {raw_key}"},
            ) as stream_done:
                done_body = (await stream_done.aread()).decode("utf-8")
                assert "event: completed" in done_body
    finally:
        await _cleanup(session_factory, created_ids, temp_prefix)
        await engine.dispose()


async def test_worker_idempotent_partial_resume_and_per_case_retries() -> None:
    engine, session_factory = _make_worker_session_factory()
    created_ids: list[uuid.UUID] = []

    try:
        async with session_factory() as session:
            await seed_database(session)
            project = (
                await session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
            ).scalar_one()
            v24 = (
                (
                    await session.execute(
                        select(DatasetVersion).where(DatasetVersion.version == "v2.4")
                    )
                )
                .scalars()
                .first()
            )
            baseline = (
                await session.execute(select(EvalRun).where(EvalRun.slug == "run-main-41"))
            ).scalar_one()
            assert v24 is not None
            test_cases = list(
                (
                    await session.execute(
                        select(SuiteTestCase)
                        .where(SuiteTestCase.dataset_version_id == v24.id)
                        .order_by(SuiteTestCase.sort_order.asc())
                    )
                )
                .scalars()
                .all()
            )

            partial_run = EvalRun(
                project_id=project.id,
                dataset_version_id=v24.id,
                baseline_run_id=baseline.id,
                label="PR #888",
                pr_number=888,
                title="Partial crash recovery test",
                branch="fix/resume-test",
                commit_sha="res888",
                author="ci",
                baseline_branch="main",
                baseline_sha=baseline.commit_sha,
                provider="mock-deterministic",
                model="mock-deterministic",
                chunking="regex-512",
                suite_version="v2.4",
                total_cases=25,
                evaluated_cases=22,
                passed_cases=22,
                verdict="RUNNING",
                last_heartbeat_at=datetime.now(UTC),
            )
            session.add(partial_run)
            await session.flush()
            created_ids.append(partial_run.id)

            for tc in test_cases[:22]:
                session.add(
                    EvalResult(
                        eval_run_id=partial_run.id,
                        test_case_id=tc.id,
                        case_key=tc.case_key,
                        diff_status="PASS",
                        verdict="PASS",
                        model="mock-deterministic",
                        chunking="regex-512",
                        latency_ms=300,
                        cost_usd=0.0,
                        judge_score=4.8,
                        judge_rationale="Pre-crash persisted pass.",
                        schema_valid=True,
                        output="ok",
                    )
                )

            await session.commit()

        provider = _CountingPartialFailureProvider()
        verdict = await run_evaluation(
            {
                "session_factory": session_factory,
                "provider": provider,
                "retry_delays": (0.0, 0.0, 0.0),
            },
            str(partial_run.id),
        )
        assert verdict == "FAIL"
        assert set(provider.calls) == {"TC-023", "TC-024", "TC-025"}
        assert provider.calls.count("TC-025") == 4

        async with session_factory() as session:
            refreshed = (
                await session.execute(select(EvalRun).where(EvalRun.id == partial_run.id))
            ).scalar_one()
            assert refreshed.evaluated_cases == 25
            tc25_res = (
                await session.execute(
                    select(EvalResult).where(
                        EvalResult.eval_run_id == partial_run.id,
                        EvalResult.case_key == "TC-025",
                    )
                )
            ).scalar_one()
            assert tc25_res.verdict == "FAIL"
            assert float(tc25_res.judge_score) == 1.0
            assert "rate limit" in tc25_res.judge_rationale.lower()
    finally:
        await _cleanup(session_factory, created_ids, None)
        await engine.dispose()


class _SavepointSessionCtx:
    """Wrap a transaction-isolated session without closing it on exit."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, *_args: object) -> None:
        return None


async def test_reap_stale_runs_fails_crashed_jobs_without_corrupting_seed(
    db_session: AsyncSession,
) -> None:
    await seed_database(db_session)
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    v24 = (
        (await db_session.execute(select(DatasetVersion).where(DatasetVersion.version == "v2.4")))
        .scalars()
        .first()
    )
    baseline = (
        await db_session.execute(select(EvalRun).where(EvalRun.slug == "run-main-41"))
    ).scalar_one()
    assert v24 is not None

    stale_run = EvalRun(
        project_id=project.id,
        dataset_version_id=v24.id,
        baseline_run_id=baseline.id,
        label="PR #889",
        pr_number=889,
        title="Crashed worker stale heartbeat test",
        branch="feat/crashed-worker",
        commit_sha="crsh889",
        author="ci",
        baseline_branch="main",
        baseline_sha=baseline.commit_sha,
        provider="mock-deterministic",
        model="mock-deterministic",
        chunking="regex-512",
        suite_version="v2.4",
        total_cases=25,
        evaluated_cases=5,
        passed_cases=5,
        verdict="RUNNING",
        last_heartbeat_at=datetime.now(UTC) - timedelta(minutes=10),
        started_at=datetime.now(UTC) - timedelta(minutes=11),
    )
    db_session.add(stale_run)
    await db_session.flush()

    reaped = await reap_stale_runs(
        {
            "session_factory": lambda: _SavepointSessionCtx(db_session),
            "stale_minutes": 5,
        }
    )
    assert reaped >= 1

    reaped_run = (
        await db_session.execute(select(EvalRun).where(EvalRun.id == stale_run.id))
    ).scalar_one()
    assert reaped_run.verdict == "FAIL"
    assert reaped_run.completed_at is not None
    assert any("heartbeat expired" in v.lower() for v in reaped_run.rule_violations)
    assert reaped_run.github_sync_status == "dry_run"
