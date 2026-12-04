from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import DatasetVersion
from app.models.suite import TestCase as SuiteTestCase
from app.services.diff_engine import (
    classify_case_diff,
    compute_nearest_rank_p95,
    evaluate_run_verdict,
    resolve_baseline_run,
)


def test_classify_case_diff_and_p95_math() -> None:
    assert classify_case_diff("PASS", "PASS") == "PASS"
    assert classify_case_diff("PASS", "FAIL") == "REGRESSED"
    assert classify_case_diff("FAIL", "PASS") == "IMPROVED"
    assert classify_case_diff("FAIL", "FAIL") == "FAIL"
    assert classify_case_diff(None, "PASS") == "PASS"
    assert classify_case_diff(None, "FAIL") == "FAIL"

    assert compute_nearest_rank_p95([]) == 0
    assert compute_nearest_rank_p95([100] * 18 + [1094, 1200]) == 1094


async def test_resolve_baseline_run_skips_failed_main(
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    assert seeded_api_key.startswith("eg_live_")
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    v24 = (
        (await db_session.execute(select(DatasetVersion).where(DatasetVersion.version == "v2.4")))
        .scalars()
        .first()
    )
    assert v24 is not None

    # Insert a broken main run newer than run-main-41; resolver must still pick run-main-41.
    now = datetime.now(UTC)
    broken_main = EvalRun(
        project_id=project.id,
        dataset_version_id=v24.id,
        label="main",
        title="Broken main merge",
        branch="main",
        commit_sha="badmain1",
        author="ci",
        model="gemini-1.5-pro",
        chunking="regex-512",
        suite_version="v2.4",
        total_cases=25,
        evaluated_cases=25,
        passed_cases=10,
        verdict="FAIL",
        completed_at=now,
        created_at=now,
    )
    db_session.add(broken_main)
    await db_session.flush()

    resolved = await resolve_baseline_run(
        db_session,
        project_id=project.id,
        protected_branch="main",
        dataset_version_id=v24.id,
    )
    assert resolved is not None
    assert resolved.slug == "run-main-41"
    assert resolved.verdict == "PASS"


def _dummy_policy() -> GatePolicy:
    return GatePolicy(
        project_id=uuid.uuid4(),
        min_pass_rate_pct=95.0,
        max_pass_drop_pct=2.0,
        min_avg_judge_score=4.0,
        block_on_critical_regression=True,
        p95_latency_ceiling_ms=1000,
        max_cost_increase_pct=15.0,
        strict_json_schema=True,
        require_grounded_citations=True,
        protected_branch="main",
        status_check_context="evalgate / codebase-ai-core",
        trigger_events="pull_request",
    )


def _dummy_result(
    *,
    tc_id: uuid.UUID,
    case_key: str,
    verdict: str,
    diff_status: str,
    latency_ms: int = 400,
    cost_usd: float = 0.001,
    judge_score: float = 4.5,
    schema_errors: list[dict[str, str]] | None = None,
    citation_grounded: bool = True,
) -> EvalResult:
    return EvalResult(
        eval_run_id=uuid.uuid4(),
        test_case_id=tc_id,
        case_key=case_key,
        diff_status=diff_status,
        verdict=verdict,
        model="mock-deterministic",
        chunking="regex-512",
        latency_ms=latency_ms,
        cost_usd=cost_usd,
        judge_score=judge_score,
        judge_rationale="rationale",
        schema_valid=not bool(schema_errors),
        schema_errors=schema_errors or [],
        citation_grounded=citation_grounded,
        output="ok",
    )


def test_evaluate_gate_policy_bootstrap_null_deltas_and_rule_violations() -> None:
    policy = _dummy_policy()
    tc1_id = uuid.uuid4()
    tc_map = {
        tc1_id: SuiteTestCase(
            id=tc1_id,
            dataset_version_id=uuid.uuid4(),
            case_key="TC-001",
            sort_order=1,
            title="Critical case",
            category="citations",
            weight="Critical",
            question="Q",
            context_hint="src/",
            expected_facts=[],
            contract_type="Grounded Prose",
            rubric="5",
        )
    }

    # Bootstrap run (no prior passing baseline): null deltas, clean PASS
    pass_res = [_dummy_result(tc_id=tc1_id, case_key="TC-001", verdict="PASS", diff_status="PASS")]
    agg_boot = evaluate_run_verdict(
        results=pass_res,
        total_cases=1,
        test_cases_by_id=tc_map,
        policy=policy,
        baseline_run=None,
    )
    assert agg_boot.verdict == "PASS"
    assert agg_boot.pass_rate_delta is None
    assert agg_boot.p95_latency_delta_ms is None
    assert agg_boot.cost_delta_usd is None
    assert agg_boot.cost_delta_pct is None

    # Regressed + schema error + high latency + cost increase against passing baseline
    baseline = EvalRun(
        id=uuid.uuid4(),
        project_id=policy.project_id,
        dataset_version_id=uuid.uuid4(),
        label="main",
        title="Baseline",
        branch="main",
        commit_sha="a81c4f2",
        author="ci",
        model="gemini-1.5-pro",
        chunking="regex-512",
        suite_version="v2.4",
        total_cases=1,
        passed_cases=1,
        pass_rate=100.0,
        p95_latency_ms=500,
        cost_usd=0.0010,
        avg_judge_score=4.8,
        verdict="PASS",
        completed_at=datetime.now(UTC) - timedelta(hours=1),
    )
    fail_res = [
        _dummy_result(
            tc_id=tc1_id,
            case_key="TC-001",
            verdict="FAIL",
            diff_status="REGRESSED",
            latency_ms=1500,
            cost_usd=0.0020,
            judge_score=2.0,
            schema_errors=[{"path": "$", "expected": "obj", "actual": "bad", "message": "err"}],
            citation_grounded=False,
        )
    ]
    agg_fail = evaluate_run_verdict(
        results=fail_res,
        total_cases=1,
        test_cases_by_id=tc_map,
        policy=policy,
        baseline_run=baseline,
    )
    assert agg_fail.verdict == "FAIL"
    assert agg_fail.pass_rate_delta == -100.0
    assert agg_fail.p95_latency_delta_ms == 1000
    assert agg_fail.cost_delta_pct == 100.0
    assert len(agg_fail.rule_violations) == 8
