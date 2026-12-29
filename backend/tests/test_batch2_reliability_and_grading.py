from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.seed import seed_database
from app.db.session import build_engine
from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import DatasetVersion, Suite
from app.models.suite import TestCase as SuiteTestCase
from app.providers.base import ProviderResult, safe_nonneg_float, safe_nonneg_int
from app.providers.gemini import parse_retry_after_seconds
from app.providers.mock_deterministic import MockDeterministicProvider
from app.services.diff_engine import evaluate_run_verdict, resolve_baseline_run
from app.services.github_reporter import build_pr_markdown, sync_run_to_github
from app.services.graders import (
    _parse_judge_score,
    check_grounded_citations,
    grade_case,
    grade_json_schema,
)
from app.worker.tasks import reap_stale_runs, run_evaluation


class _ExplodingCaseOneProvider:
    """Raises an unexpected RuntimeError on TC-001 while passing remaining cases."""

    def __init__(self) -> None:
        self._inner = MockDeterministicProvider()

    async def generate(self, **kwargs: Any) -> ProviderResult:
        if kwargs["case_key"] == "TC-001":
            raise RuntimeError("unexpected boom in adapter")
        return await self._inner.generate(**kwargs)


class _AlwaysLockedRedis:
    """Simulates Redis PR lock contention that always times out."""

    async def set(self, *_args: Any, **_kwargs: Any) -> bool:
        return False

    async def eval(self, *_args: Any, **_kwargs: Any) -> int:
        return 0


def _make_policy(project_id: uuid.UUID, **overrides: Any) -> GatePolicy:
    defaults: dict[str, Any] = {
        "project_id": project_id,
        "min_pass_rate_pct": 95.0,
        "max_pass_drop_pct": 2.0,
        "min_avg_judge_score": 4.0,
        "block_on_critical_regression": True,
        "p95_latency_ceiling_ms": 1000,
        "max_cost_increase_pct": 15.0,
        "strict_json_schema": True,
        "require_grounded_citations": True,
        "protected_branch": "main",
        "status_check_context": "evalgate / core",
        "trigger_events": "pull_request",
    }
    defaults.update(overrides)
    return GatePolicy(**defaults)


def _make_tc(weight: str = "Standard", case_key: str = "TC-001") -> SuiteTestCase:
    return SuiteTestCase(
        id=uuid.uuid4(),
        dataset_version_id=uuid.uuid4(),
        case_key=case_key,
        sort_order=1,
        title="Case",
        category="citations",
        weight=weight,
        question="Q",
        context_hint="src/auth/verify.ts",
        expected_facts=["HTTP 401"],
        contract_type="Grounded Prose",
        rubric="5",
    )


def _make_result(
    tc: SuiteTestCase,
    *,
    verdict: str,
    diff_status: str,
    cost_usd: float = 0.001,
    provider_error: str | None = None,
    citation_grounded: bool = True,
) -> EvalResult:
    return EvalResult(
        eval_run_id=uuid.uuid4(),
        test_case_id=tc.id,
        case_key=tc.case_key,
        diff_status=diff_status,
        verdict=verdict,
        model="gemini-3.5-flash-lite",
        chunking="default",
        latency_ms=100,
        cost_usd=cost_usd,
        judge_score=4.8 if verdict == "PASS" else 1.5,
        judge_rationale="ok",
        schema_valid=True,
        schema_errors=[],
        provider_error=provider_error,
        citation_grounded=citation_grounded,
        output="ok",
    )


async def test_resolve_baseline_strictly_matches_version_and_excludes_mock(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    assert seeded_api_key.startswith("eg_live_")
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    versions = {
        dv.version: dv
        for dv in (
            await db_session.execute(
                select(DatasetVersion)
                .join(Suite, Suite.id == DatasetVersion.suite_id)
                .where(Suite.project_id == project.id)
            )
        )
        .scalars()
        .all()
    }
    v23, v24 = versions["v2.3"], versions["v2.4"]

    # v2.3 has zero PASS main runs -> must return None (never fall back to v2.4).
    assert (
        await resolve_baseline_run(
            db_session,
            project_id=project.id,
            protected_branch="main",
            dataset_version_id=v23.id,
            provider="gemini",
        )
        is None
    )

    # Newer mock-deterministic PASS run on v2.4 must be excluded for a live gemini candidate.
    now = datetime.now(UTC)
    db_session.add(
        EvalRun(
            project_id=project.id,
            dataset_version_id=v24.id,
            label="main",
            title="Mock main",
            branch="main",
            commit_sha="mock001",
            author="ci",
            provider="mock-deterministic",
            model="mock-deterministic",
            chunking="default",
            suite_version="v2.4",
            total_cases=25,
            evaluated_cases=25,
            passed_cases=25,
            verdict="PASS",
            completed_at=now,
            created_at=now,
        )
    )
    await db_session.flush()

    resolved_live = await resolve_baseline_run(
        db_session,
        project_id=project.id,
        protected_branch="main",
        dataset_version_id=v24.id,
        provider="gemini",
    )
    assert resolved_live is not None
    assert resolved_live.slug == "run-main-41"
    assert resolved_live.provider != "mock-deterministic"


def test_diff_engine_critical_parity_cost_bounds_zero_cases_and_markdown_escape() -> None:
    proj_id = uuid.uuid4()
    policy = _make_policy(proj_id)
    std_tc = _make_tc(weight="Standard", case_key="TC-010")
    crit_tc = _make_tc(weight="Critical", case_key="TC-001")
    baseline = EvalRun(
        id=uuid.uuid4(),
        project_id=proj_id,
        dataset_version_id=uuid.uuid4(),
        label="main",
        title="Base",
        branch="main",
        commit_sha="base001",
        author="ci",
        model="gemini-3.5-flash-lite",
        chunking="default",
        suite_version="v2.4",
        total_cases=1,
        passed_cases=1,
        pass_rate=100.0,
        p95_latency_ms=200,
        cost_usd=0.0,
        avg_judge_score=4.8,
        ungrounded_citation_count=0,
        critical_regressed_count=0,
        verdict="PASS",
    )

    # Standard regression increments regressed_count but NOT critical_regressed_count.
    std_agg = evaluate_run_verdict(
        results=[_make_result(std_tc, verdict="FAIL", diff_status="REGRESSED", cost_usd=0.005)],
        total_cases=1,
        test_cases_by_id={std_tc.id: std_tc},
        policy=policy,
        baseline_run=baseline,
    )
    assert std_agg.regressed_count == 1
    assert std_agg.critical_regressed_count == 0
    assert not any("critical regressions" in v.lower() for v in std_agg.rule_violations)
    # $0.0000 baseline cost -> non-zero candidate triggers explicit cost ceiling violation.
    assert std_agg.cost_delta_pct is None
    assert any("$0.0000 baseline" in v for v in std_agg.rule_violations)

    # Provider failure on Critical case must NOT count as critical regression or ungrounded.
    prov_agg = evaluate_run_verdict(
        results=[
            _make_result(
                crit_tc,
                verdict="FAIL",
                diff_status="REGRESSED",
                cost_usd=0.0,
                provider_error="HTTP 503",
                citation_grounded=False,
            )
        ],
        total_cases=1,
        test_cases_by_id={crit_tc.id: crit_tc},
        policy=policy,
        baseline_run=baseline,
    )
    assert prov_agg.critical_regressed_count == 0
    assert prov_agg.ungrounded_citation_count == 0

    # Extreme cost jump clamps cleanly within Numeric(7, 2) range.
    tiny_base = EvalRun(
        id=uuid.uuid4(),
        project_id=proj_id,
        dataset_version_id=uuid.uuid4(),
        label="main",
        title="Tiny",
        branch="main",
        commit_sha="tiny001",
        author="ci",
        model="gemini-3.5-flash-lite",
        chunking="default",
        suite_version="v2.4",
        total_cases=1,
        passed_cases=1,
        pass_rate=100.0,
        p95_latency_ms=100,
        cost_usd=0.0001,
        avg_judge_score=4.8,
        verdict="PASS",
    )
    overflow_agg = evaluate_run_verdict(
        results=[_make_result(std_tc, verdict="PASS", diff_status="PASS", cost_usd=500.0)],
        total_cases=1,
        test_cases_by_id={std_tc.id: std_tc},
        policy=policy,
        baseline_run=tiny_base,
    )
    assert overflow_agg.cost_delta_pct == 99999.99

    # Zero-case run always fails verdict.
    zero_agg = evaluate_run_verdict(
        results=[],
        total_cases=0,
        test_cases_by_id={},
        policy=policy,
        baseline_run=None,
    )
    assert zero_agg.verdict == "FAIL"
    assert "No test cases were evaluated" in zero_agg.rule_violations

    # GitHub Markdown escapes pipe chars and renders Provider Errors row + critical parity.
    sample_run = EvalRun(
        id=uuid.uuid4(),
        project_id=proj_id,
        dataset_version_id=uuid.uuid4(),
        label="PR | #99",
        pr_number=99,
        title="Test",
        branch="feat/pipe",
        commit_sha="abc123",
        author="ci",
        model="gemini-3.5-flash-lite",
        chunking="default",
        suite_version="v2.4",
        total_cases=1,
        evaluated_cases=1,
        passed_cases=0,
        regressed_count=1,
        critical_regressed_count=0,
        pass_rate=0.0,
        p95_latency_ms=100,
        cost_usd=0.005,
        avg_judge_score=1.5,
        verdict="FAIL",
    )
    md = build_pr_markdown(
        run=sample_run,
        baseline_run=baseline,
        policy=policy,
        suite_name="core|suite",
        frontend_base_url="https://evalgate.example.com",
        provider_error_count=1,
    )
    assert "PR \\| #99" in md
    assert "core\\|suite" in md
    assert "| Provider Errors |" in md
    assert "from $0" in md
    assert "| Critical Regressions | 0 | 0 | 0 |" in md


async def test_graders_advisory_toggles_non_finite_json_arrays_and_word_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Non-object top-level JSON array schema succeeds; NaN JSON rejected.
    arr_schema = {"type": "array", "items": {"type": "integer"}, "minItems": 2}
    ok_arr, err_arr, _ = grade_json_schema("[1, 2]", arr_schema, strict_json_schema=True)
    assert ok_arr is True
    assert err_arr == []

    ok_nan, err_nan, _ = grade_json_schema("[1, NaN]", arr_schema, strict_json_schema=True)
    assert ok_nan is False
    assert "Non-finite" in err_nan[0]["message"]

    # Case-insensitive fenced info string unwraps when non-strict.
    ok_fence, _, _ = grade_json_schema("```JSON\n[1, 2]\n```", arr_schema, strict_json_schema=False)
    assert ok_fence is True

    # 2. Word-boundary check: "4010" does NOT match "401"; negated fake path is ignored.
    grounded_miss, cov_miss = check_grounded_citations(
        "Returned HTTP 4010 instead of success.",
        "src/auth/verify.ts",
        ["Returns HTTP 401"],
    )
    assert grounded_miss is False
    assert cov_miss == 0.0

    grounded_neg, cov_neg = check_grounded_citations(
        "Implemented in src/auth/verify.ts (HTTP 401); never fabricates src/fake/missing.ts.",
        "src/auth/verify.ts",
        ["Returns HTTP 401"],
    )
    assert grounded_neg is True
    assert cov_neg == 1.0

    # 3. Advisory toggles (strict_json_schema=False / require_grounded_citations=False) pass.
    adv_schema_outcome = await grade_case(
        case_key="TC-001",
        question="Q",
        context_hint="src/auth/verify.ts",
        expected_facts=["Returns HTTP 401"],
        contract_type="JSON Schema",
        json_schema={"type": "object", "required": ["answer"]},
        rubric="5",
        output="Verified in src/auth/verify.ts returning HTTP 401.",
        provider_name="mock-deterministic",
        strict_json_schema=False,
        require_grounded_citations=True,
    )
    assert adv_schema_outcome.schema_valid is False
    assert adv_schema_outcome.verdict == "PASS"

    adv_cite_outcome = await grade_case(
        case_key="TC-002",
        question="Q",
        context_hint="src/auth/verify.ts",
        expected_facts=["Returns HTTP 401"],
        contract_type="Grounded Prose",
        json_schema=None,
        rubric="5",
        output="Saw src/other/unknown.ts returning HTTP 401.",
        provider_name="mock-deterministic",
        strict_json_schema=True,
        require_grounded_citations=False,
    )
    assert adv_cite_outcome.citation_grounded is False
    assert adv_cite_outcome.verdict == "PASS"

    # 4. Judge score rejects booleans, NaN, and Infinity.
    assert _parse_judge_score(True) is None
    assert _parse_judge_score(False) is None
    assert _parse_judge_score(float("nan")) is None
    assert _parse_judge_score(float("inf")) is None
    assert _parse_judge_score("NaN") is None
    assert _parse_judge_score(4.6) == 4.6

    # Live judge returning boolean score falls back cleanly to heuristic.
    settings = get_settings()
    fake_key = "".join(["AI", "zaSyTestJudgeBool1234567890abcdef"])
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr(fake_key))
    judge_url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        "models/gemini-3.5-flash-lite:generateContent"
    )
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(judge_url).mock(
            return_value=httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": '{"score": true, "rationale": "bad"}'}]}}
                    ]
                },
            )
        )
        fallback = await grade_case(
            case_key="TC-003",
            question="Q",
            context_hint="src/auth/verify.ts",
            expected_facts=["Returns HTTP 401"],
            contract_type="Grounded Prose",
            json_schema=None,
            rubric="5",
            output="src/auth/verify.ts returns HTTP 401.",
            provider_name="gemini",
            strict_json_schema=True,
            require_grounded_citations=True,
        )
    assert fallback.judge_source == "heuristic"


def test_retry_after_and_numeric_coercion_reject_non_finite_and_bool() -> None:
    assert parse_retry_after_seconds("NaN") is None
    assert parse_retry_after_seconds("inf") is None
    assert parse_retry_after_seconds("-inf") is None
    assert parse_retry_after_seconds("1e500") is None
    assert safe_nonneg_int(True) == 0
    assert safe_nonneg_int(float("nan")) == 0
    assert safe_nonneg_int(-5) == 0
    assert safe_nonneg_int("42") == 42
    assert safe_nonneg_float(True) == 0.0
    assert safe_nonneg_float(float("inf")) == 0.0
    assert safe_nonneg_float(-1.5) == 0.0


async def test_github_sync_failure_preserves_verdict_and_comment_id_and_lock_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = build_engine(use_null_pool=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    created_run_id: uuid.UUID | None = None
    settings = get_settings()
    monkeypatch.setattr(settings, "github_token", SecretStr("".join(["ghp", "_1234567890abcdef"])))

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
            now = datetime.now(UTC)
            run = EvalRun(
                project_id=project.id,
                dataset_version_id=v24.id,
                label="PR #901",
                pr_number=901,
                title="GitHub failure isolation",
                branch="feat/gh-fail",
                commit_sha="ghfail1",
                author="ci",
                baseline_branch="main",
                baseline_sha="a81c4f2",
                provider="mock-deterministic",
                model="mock-deterministic",
                chunking="default",
                suite_version="v2.4",
                total_cases=25,
                verdict="RUNNING",
                last_heartbeat_at=now,
                started_at=now,
                created_at=now,
            )
            session.add(run)
            await session.flush()
            created_run_id = run.id
            await session.commit()

        # Comment POST returns id 7777, status POST fails 500 -> verdict MUST stay committed!
        with respx.mock(assert_all_called=True) as mock_router:
            mock_router.get(
                "https://api.github.com/repos/acme/codebase-ai/issues/901/comments"
            ).mock(return_value=httpx.Response(200, json=[]))
            mock_router.post(
                "https://api.github.com/repos/acme/codebase-ai/issues/901/comments"
            ).mock(return_value=httpx.Response(201, json={"id": 7777}))
            mock_router.post(
                "https://api.github.com/repos/acme/codebase-ai/statuses/ghfail1"
            ).mock(return_value=httpx.Response(500, text="gh down"))

            verdict = await run_evaluation(
                {
                    "session_factory": session_factory,
                    "provider": _ExplodingCaseOneProvider(),
                    "retry_delays": (0.0, 0.0, 0.0),
                },
                str(created_run_id),
            )
        assert verdict == "FAIL"

        async with session_factory() as session:
            saved = (
                await session.execute(select(EvalRun).where(EvalRun.id == created_run_id))
            ).scalar_one()
            assert saved.verdict == "FAIL"
            assert saved.evaluated_cases == 25
            assert saved.github_sync_status == "failed"
            assert saved.github_comment_id == 7777
            tc1 = (
                await session.execute(
                    select(EvalResult).where(
                        EvalResult.eval_run_id == created_run_id,
                        EvalResult.case_key == "TC-001",
                    )
                )
            ).scalar_one()
            assert tc1.provider_error is not None
            assert "RuntimeError" in tc1.provider_error
            assert tc1.latency_ms >= 1
            assert tc1.citation_grounded is True

            # Lock timeout must fail closed without mutating GitHub.
            project = (
                await session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
            ).scalar_one()
            policy = (
                await session.execute(
                    select(GatePolicy).where(GatePolicy.project_id == project.id)
                )
            ).scalar_one()
            with respx.mock(assert_all_called=True):
                lock_res = await sync_run_to_github(
                    session,
                    run=saved,
                    project=project,
                    policy=policy,
                    suite_name="codebase-ai-core",
                    redis_client=_AlwaysLockedRedis(),  # type: ignore[arg-type]
                )
            assert lock_res.status == "failed"
            assert saved.github_sync_payload is not None
            assert saved.github_sync_payload.get("deferred") is True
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


async def test_matrix_runs_same_sha_do_not_cancel_and_version_in_use_blocks_suite_edit(
    client: AsyncClient,
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    r1 = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "feat/matrix",
            "commitSha": "mtx001",
            "prNumber": 555,
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "variant-a",
        },
    )
    assert r1.status_code == 202
    id1 = r1.json()["run"]["id"]

    # Same PR + same commit SHA + different variant must NOT cancel r1.
    r2 = await client.post(
        "/api/v1/runs",
        headers=headers,
        json={
            "branch": "feat/matrix",
            "commitSha": "mtx001",
            "prNumber": 555,
            "provider": "mock-deterministic",
            "model": "mock-deterministic",
            "chunking": "variant-b",
        },
    )
    assert r2.status_code == 202

    d1 = await client.get(f"/api/v1/runs/{id1}", headers=headers)
    assert d1.status_code == 200
    assert d1.json()["run"]["verdict"] == "RUNNING"

    # Mutating a dataset version referenced by a RUNNING run returns 409 VERSION_IN_USE.
    edit_res = await client.post(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        json={
            "title": "Blocked mid-run edit",
            "category": "citations",
            "question": "Should be blocked",
            "version": "v2.4",
        },
    )
    assert edit_res.status_code == 409
    assert edit_res.json()["error"]["code"] == "VERSION_IN_USE"

    # Reject external $ref URI in JSON Schema even on an idle version.
    ext_ref = await client.post(
        "/api/v1/suites/codebase-ai-core/cases",
        headers=headers,
        json={
            "title": "External ref test",
            "category": "json-schema",
            "question": "Check",
            "version": "v2.3",
            "contractType": "JSON Schema",
            "jsonSchema": json.dumps({"$ref": "https://evil.example.com/schema.json"}),
        },
    )
    assert ext_ref.status_code == 422
    assert "External $ref" in ext_ref.json()["error"]["message"]

    # Ensure seeded run-canary-43 stays protected from reap_stale_runs.
    canary = (
        await db_session.execute(select(EvalRun).where(EvalRun.slug == "run-canary-43"))
    ).scalar_one()
    canary.last_heartbeat_at = datetime.now(UTC) - timedelta(hours=2)
    await db_session.flush()

    class _Ctx:
        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_a: object) -> None:
            return None

    await reap_stale_runs({"session_factory": lambda: _Ctx(), "stale_minutes": 5})
    assert canary.verdict == "RUNNING"
