from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.api.deps import get_enqueue_eval_run
from app.api.v1.projects import _build_project_summaries
from app.api.v1.runs import stream_run_progress
from app.db.seed import seed_database
from app.main import create_app
from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import TestCase as SuiteTestCase
from app.providers.base import RetryableProviderError
from app.services.diff_engine import evaluate_run_verdict
from app.services.github_reporter import build_pr_markdown
from app.services.graders import _extract_markdown_fence, _extract_non_negated_paths
from app.services.runs_presenter import _short_failure_reason
from app.worker.tasks import MAX_TIMEOUT_TRIES, _execute_with_per_case_retries


async def test_sse_rechecks_verdict_after_pubsub_subscribe(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    run = (
        await db_session.execute(
            select(EvalRun).where(EvalRun.project_id == project.id, EvalRun.slug == "run-canary-43")
        )
    ).scalar_one()
    run.verdict = "RUNNING"
    await db_session.commit()

    fake_pubsub = MagicMock()

    async def _subscribe_and_complete(_channel: str) -> None:
        # Simulate run completing in the window between initial SELECT and pubsub.subscribe().
        r = (
            await db_session.execute(select(EvalRun).where(EvalRun.id == run.id))
        ).scalar_one()
        r.verdict = "PASS"
        r.pass_rate = 100.0
        r.completed_at = datetime.now(UTC)
        await db_session.commit()

    fake_pubsub.subscribe = AsyncMock(side_effect=_subscribe_and_complete)
    fake_pubsub.unsubscribe = AsyncMock()
    fake_pubsub.aclose = AsyncMock()

    fake_redis = MagicMock()
    fake_redis.pubsub.return_value = fake_pubsub
    fake_redis.aclose = AsyncMock()

    mock_req = MagicMock(spec=Request)
    mock_req.is_disconnected = AsyncMock(return_value=False)

    with patch("app.api.v1.runs.aioredis.Redis.from_url", return_value=fake_redis):
        resp = await stream_run_progress(
            run_id="run-canary-43",
            request=mock_req,
            project=project,
            db=db_session,
        )
        frames: list[str] = []
        async for chunk in resp.body_iterator:
            frames.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk))

    assert any("event: completed" in f for f in frames)
    assert any('"verdict": "PASS"' in f for f in frames)
    fake_pubsub.unsubscribe.assert_awaited_once()
    fake_redis.aclose.assert_awaited_once()


async def test_enqueue_failure_marks_run_failed_and_returns_503(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    from app.db.session import get_db

    app = create_app()

    async def _override_db() -> Any:
        yield db_session

    async def _broken_enqueue(_run_id: str) -> None:
        raise ConnectionError("Redis refused connection")

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_enqueue_eval_run] = lambda: _broken_enqueue

    transport = httpx.ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/runs",
            headers={"Authorization": f"Bearer {seeded_api_key}"},
            json={
                "branch": "feat/enqueue-fail",
                "commitSha": "enqfail1",
                "provider": "mock-deterministic",
                "model": "mock-deterministic",
                "chunking": "default",
            },
        )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"

    row = (
        await db_session.execute(select(EvalRun).where(EvalRun.commit_sha == "enqfail1"))
    ).scalar_one()
    assert row.verdict == "FAIL"
    assert row.completed_at is not None
    assert any("Queue dispatch failed" in v for v in row.rule_violations)


def test_p95_excludes_provider_errors_and_zero_when_all_fail() -> None:
    tc_id = uuid.uuid4()
    tc = SuiteTestCase(
        id=tc_id,
        dataset_version_id=uuid.uuid4(),
        case_key="TC-001",
        sort_order=1,
        title="t",
        category="citations",
        weight="Critical",
        question="q",
        context_hint="src/",
        expected_facts=[],
        contract_type="Grounded Prose",
        rubric="r",
    )
    policy = GatePolicy(
        project_id=uuid.uuid4(),
        min_pass_rate_pct=90.0,
        max_pass_drop_pct=5.0,
        min_avg_judge_score=4.0,
        block_on_critical_regression=True,
        p95_latency_ceiling_ms=5000,
        max_cost_increase_pct=20.0,
        strict_json_schema=True,
        require_grounded_citations=True,
        protected_branch="main",
        status_check_context="evalgate / test",
        trigger_events="pull_request",
    )
    ok_res = EvalResult(
        eval_run_id=uuid.uuid4(),
        test_case_id=tc_id,
        case_key="TC-001",
        diff_status="PASS",
        verdict="PASS",
        model="gemini-3.5-flash-lite",
        chunking="default",
        latency_ms=420,
        cost_usd=0.001,
        judge_score=5.0,
        judge_source="llm",
        judge_rationale="ok",
        schema_valid=True,
        schema_errors=[],
        provider_error=None,
        citation_grounded=True,
        output="ok",
    )
    timeout_res = EvalResult(
        eval_run_id=uuid.uuid4(),
        test_case_id=uuid.uuid4(),
        case_key="TC-002",
        diff_status="FAIL",
        verdict="FAIL",
        model="gemini-3.5-flash-lite",
        chunking="default",
        latency_ms=128403,
        cost_usd=0.0,
        judge_score=1.0,
        judge_source="heuristic",
        judge_rationale="Provider failed after retries: ReadTimeout",
        schema_valid=True,
        schema_errors=[],
        provider_error="Gemini transport error: ReadTimeout",
        citation_grounded=True,
        output="",
    )

    mixed = evaluate_run_verdict(
        results=[ok_res, timeout_res],
        total_cases=2,
        test_cases_by_id={tc_id: tc},
        policy=policy,
        baseline_run=None,
    )
    assert mixed.p95_latency_ms == 420
    assert not any("p95 latency" in v for v in mixed.rule_violations)

    only_err = evaluate_run_verdict(
        results=[timeout_res],
        total_cases=1,
        test_cases_by_id={},
        policy=policy,
        baseline_run=None,
    )
    assert only_err.p95_latency_ms == 0


async def test_timeout_retry_budget_capped_at_max_timeout_tries() -> None:
    calls = 0

    class _TimeoutProvider:
        async def generate(self, **_kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            cause = httpx.ReadTimeout("timed out")
            raise RetryableProviderError("Gemini transport error: ReadTimeout") from cause

    tc = SuiteTestCase(
        id=uuid.uuid4(),
        dataset_version_id=uuid.uuid4(),
        case_key="TC-001",
        sort_order=1,
        title="t",
        category="citations",
        weight="Standard",
        question="q",
        context_hint="src/",
        expected_facts=[],
        contract_type="Grounded Prose",
        rubric="r",
    )
    run = EvalRun(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        dataset_version_id=tc.dataset_version_id,
        label="manual",
        title="t",
        branch="main",
        commit_sha="abc1234",
        author="you",
        provider="mock-deterministic",
        model="m",
        chunking="default",
        suite_version="v1.0",
        total_cases=1,
    )
    ok, res, err = await _execute_with_per_case_retries(
        _TimeoutProvider(),
        tc=tc,
        run=run,
        retry_delays=(0.0, 0.0, 0.0),
        redis_client=None,
    )
    assert ok is False
    assert res is None
    assert err is not None and "ReadTimeout" in err
    assert calls == MAX_TIMEOUT_TRIES == 2


async def test_projects_distinct_on_returns_latest_pass_baseline_sha(
    db_session: AsyncSession,
) -> None:
    await seed_database(db_session)
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    summaries = await _build_project_summaries(db_session, [project])
    assert len(summaries) == 1
    assert summaries[0].baseline_sha == "a81c4f2"

    # Insert a newer FAIL run on main (must be ignored) and verify baseline stays a81c4f2.
    latest_pass = (
        await db_session.execute(
            select(EvalRun).where(EvalRun.project_id == project.id, EvalRun.slug == "run-main-41")
        )
    ).scalar_one()
    db_session.add(
        EvalRun(
            project_id=project.id,
            dataset_version_id=latest_pass.dataset_version_id,
            label="main",
            title="Newer failing main",
            branch="main",
            commit_sha="bad9999",
            author="ci",
            model="gemini-3.5-flash-lite",
            chunking="default",
            suite_version="v2.4",
            total_cases=1,
            evaluated_cases=1,
            passed_cases=0,
            verdict="FAIL",
            completed_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    await db_session.flush()
    summaries2 = await _build_project_summaries(db_session, [project])
    assert summaries2[0].baseline_sha == "a81c4f2"


async def test_jsonl_import_rejects_unknown_typo_field(
    client: AsyncClient,
    seeded_api_key: str,
) -> None:
    bad_line = (
        '{"title":"Typo check","question":"Where is auth?",'
        '"category":"citations","wegiht":"Critical"}'
    )
    resp = await client.post(
        "/api/v1/suites/codebase-ai-core/import",
        headers={"Authorization": f"Bearer {seeded_api_key}"},
        json={"jsonl": bad_line},
    )
    assert resp.status_code == 422
    assert "wegiht" in str(resp.json())


def test_graders_multi_fence_and_trailing_negation() -> None:
    multi_block = "```json\n{\"a\": 1}\n```\nSome prose between blocks\n```txt\nhi\n```"
    assert _extract_markdown_fence(multi_block) is None
    single_block = '```json\n{"a": 1}\n```'
    assert _extract_markdown_fence(single_block) == '{"a": 1}'

    text = (
        "Checked src/auth/jwt.ts directly. "
        "Note that src/fake/missing.ts does not exist, and src/old/gone.py was removed."
    )
    paths = _extract_non_negated_paths(text)
    assert "src/auth/jwt.ts" in paths
    assert "src/fake/missing.ts" not in paths
    assert "src/old/gone.py" not in paths


def test_github_markdown_project_link_bootstrap_and_presenter_dots() -> None:
    run = EvalRun(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        dataset_version_id=uuid.uuid4(),
        label="PR #7",
        pr_number=7,
        title="Live test",
        branch="feat/x",
        commit_sha="abc1234",
        author="you",
        baseline_branch="main",
        baseline_sha="",
        provider="gemini",
        model="gemini-3.5-flash-lite",
        chunking="default",
        suite_version="v1.0",
        total_cases=3,
        evaluated_cases=3,
        passed_cases=3,
        regressed_count=0,
        critical_regressed_count=0,
        improved_count=0,
        pass_rate=100.0,
        p95_latency_ms=400,
        cost_usd=0.001,
        avg_judge_score=5.0,
        schema_errors=0,
        ungrounded_citation_count=0,
        verdict="PASS",
        rule_violations=[],
    )
    policy = GatePolicy(
        project_id=run.project_id,
        min_pass_rate_pct=95.0,
        max_pass_drop_pct=2.0,
        min_avg_judge_score=4.0,
        block_on_critical_regression=True,
        p95_latency_ceiling_ms=1000,
        max_cost_increase_pct=15.0,
        strict_json_schema=True,
        require_grounded_citations=True,
        protected_branch="main",
        status_check_context="evalgate / live",
        trigger_events="pull_request",
    )
    md = build_pr_markdown(
        run=run,
        baseline_run=None,
        policy=policy,
        suite_name="live-core",
        frontend_base_url="https://evalgate.example.com",
        project_slug="omrxjpxt/evalgate-live-gemini",
    )
    assert "?project=omrxjpxt%2Fevalgate-live-gemini" in md
    assert "| Critical Regressions | — | 0 | 0 |" in md

    res = EvalResult(
        eval_run_id=run.id,
        test_case_id=uuid.uuid4(),
        case_key="TC-001",
        diff_status="FAIL",
        verdict="FAIL",
        model="m",
        chunking="default",
        latency_ms=10,
        cost_usd=0.0,
        judge_score=1.0,
        judge_source="heuristic",
        judge_rationale="x",
        schema_valid=True,
        schema_errors=[],
        provider_error="Connect 127.0.0.1 failed. Retry later.",
        citation_grounded=True,
        output="",
    )
    reason = _short_failure_reason(res)
    assert "127.0.0.1" in reason
