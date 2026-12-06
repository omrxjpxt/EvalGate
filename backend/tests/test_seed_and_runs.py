from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import health as health_module
from app.db.seed import seed_database
from app.models.eval import EvalResult, EvalRun
from app.models.project import Project
from app.models.suite import DatasetVersion, Suite
from app.models.suite import TestCase as SuiteTestCase
from tests.conftest import create_project_key


async def test_seed_is_idempotent_and_matches_mock_counts(db_session: AsyncSession) -> None:
    await seed_database(db_session)
    await seed_database(db_session)

    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    versions = (
        (
            await db_session.execute(
                select(DatasetVersion)
                .join(Suite, Suite.id == DatasetVersion.suite_id)
                .where(Suite.project_id == project.id)
            )
        )
        .scalars()
        .all()
    )
    assert {v.version: v.case_count for v in versions} == {"v2.2": 19, "v2.3": 22, "v2.4": 25}

    run_count = (
        await db_session.execute(
            select(func.count(EvalRun.id)).where(EvalRun.project_id == project.id)
        )
    ).scalar_one()
    assert run_count == 10


async def test_health_endpoint_ok_and_degraded(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"postgres": "ok", "redis": "ok"}

    async def _slow_redis(max_ping_ms: float = 200.0) -> tuple[bool, str]:
        return False, "ping exceeded 200ms (240.0ms)"

    monkeypatch.setattr(health_module, "check_redis_health", _slow_redis)
    degraded = await client.get("/health")
    assert degraded.status_code == 503
    assert degraded.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"


async def test_list_runs_camel_shape_filters_and_pagination(
    client: AsyncClient,
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    # Insert a CANCELLED run on PR #42 to prove it is excluded from filter=failed.
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    v24 = (
        (await db_session.execute(select(DatasetVersion).where(DatasetVersion.version == "v2.4")))
        .scalars()
        .first()
    )
    assert v24 is not None
    cancelled_run = EvalRun(
        project_id=project.id,
        dataset_version_id=v24.id,
        label="PR #42",
        pr_number=42,
        title="Superseded PR #42 commit",
        branch="feat/ast-chunking-flash",
        commit_sha="000dead",
        author="maya.chen",
        baseline_branch="main",
        baseline_sha="a81c4f2",
        model="gemini-2.0-flash",
        chunking="ast-treesitter",
        suite_version="v2.4",
        total_cases=25,
        evaluated_cases=4,
        passed_cases=4,
        verdict="CANCELLED",
        rule_violations=["Superseded by newer commit d93e10a"],
        completed_at=datetime.now(UTC),
    )
    db_session.add(cancelled_run)
    await db_session.flush()

    resp = await client.get("/api/v1/runs", headers=headers, params={"limit": 3})
    assert resp.status_code == 200
    data = resp.json()

    assert data["counts"] == {"all": 11, "pr": 7, "main": 3, "failed": 2}
    assert len(data["items"]) == 3
    assert data["nextCursor"] is not None

    page2 = await client.get(
        "/api/v1/runs", headers=headers, params={"limit": 3, "cursor": data["nextCursor"]}
    )
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 3

    failed_resp = await client.get("/api/v1/runs", headers=headers, params={"filter": "failed"})
    assert failed_resp.status_code == 200
    failed_items = failed_resp.json()["items"]
    assert all(item["verdict"] == "FAIL" for item in failed_items)
    assert {item["id"] for item in failed_items} == {"run-pr-42", "run-pr-38"}

    pr42_search = await client.get("/api/v1/runs", headers=headers, params={"q": "d93e10a"})
    assert pr42_search.status_code == 200
    pr42_item = pr42_search.json()["items"][0]

    # Exact camelCase parity with EvalRun + embedded outcomeTrack + topRegressions
    expected_keys = {
        "id",
        "label",
        "prNumber",
        "title",
        "branch",
        "commitSha",
        "author",
        "baselineRunId",
        "baselineBranch",
        "baselineSha",
        "model",
        "chunking",
        "suiteVersion",
        "totalCases",
        "passedCases",
        "regressedCount",
        "improvedCount",
        "passRate",
        "passRateDelta",
        "p95LatencyMs",
        "p95LatencyDeltaMs",
        "costUsd",
        "costDeltaUsd",
        "costDeltaPct",
        "avgJudgeScore",
        "schemaErrors",
        "ungroundedCitationCount",
        "verdict",
        "supersededByRunId",
        "githubSyncStatus",
        "ruleViolations",
        "completedAt",
        "completedAtIso",
        "durationSec",
        "outcomeTrack",
        "topRegressions",
    }
    assert expected_keys.issubset(pr42_item.keys())
    assert len(pr42_item["outcomeTrack"]) == 25
    assert len(pr42_item["topRegressions"]) == 3
    assert [t["caseId"] for t in pr42_item["topRegressions"]] == ["TC-003", "TC-004", "TC-005"]

    # Running sweep includes PENDING ticks cleanly
    canary_search = await client.get("/api/v1/runs", headers=headers, params={"q": "7b4f91e"})
    canary = canary_search.json()["items"][0]
    assert canary["completedAt"] == "Running · 15/25"
    assert len(canary["outcomeTrack"]) == 25
    assert sum(1 for tick in canary["outcomeTrack"] if tick["status"] == "PENDING") == 10

    # LIKE wildcard characters (% and _) are escaped and do not match arbitrary runs
    wildcard_pct = await client.get("/api/v1/runs", headers=headers, params={"q": "%"})
    assert wildcard_pct.status_code == 200
    assert wildcard_pct.json()["total"] == 1
    assert wildcard_pct.json()["items"][0]["id"] == "run-pr-38"

    wildcard_under = await client.get("/api/v1/runs", headers=headers, params={"q": "___"})
    assert wildcard_under.status_code == 200
    assert wildcard_under.json()["total"] == 0


async def test_run_detail_comparisons_nullable_baseline_and_anti_enumeration(
    client: AsyncClient,
    db_session: AsyncSession,
    seeded_api_key: str,
) -> None:
    headers = {"Authorization": f"Bearer {seeded_api_key}"}

    # Full run detail on PR #42 with baseline comparisons & schema error path/expected/actual
    resp = await client.get("/api/v1/runs/run-pr-42", headers=headers)
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["run"]["id"] == "run-pr-42"
    assert detail["baselineRun"]["id"] == "run-main-41"
    assert len(detail["comparisons"]) == 25
    tc003 = next(c for c in detail["comparisons"] if c["caseId"] == "TC-003")
    assert tc003["diffStatus"] == "REGRESSED"
    assert tc003["baseline"]["verdict"] == "PASS"
    assert tc003["candidate"]["schemaErrors"][0]["path"] == "$.citations[0].line_range"

    # Bootstrap run (run-main-37 has baseline_run_id=None) -> nullable baseline
    boot_resp = await client.get("/api/v1/runs/run-main-37", headers=headers)
    assert boot_resp.status_code == 200
    boot_data = boot_resp.json()
    assert boot_data["baselineRun"] is None
    assert boot_data["comparisons"][0]["baseline"] is None

    # Anti-enumeration: run owned by another project returns 404 RUN_NOT_FOUND (not 403)
    other_proj, _ = await create_project_key(db_session, slug="beta/private-ai")
    other_suite = Suite(project_id=other_proj.id, slug="private-suite", name="Private")
    db_session.add(other_suite)
    await db_session.flush()
    other_dv = DatasetVersion(suite_id=other_suite.id, version="v1.0", is_active=True, case_count=1)
    db_session.add(other_dv)
    await db_session.flush()
    other_tc = SuiteTestCase(
        dataset_version_id=other_dv.id,
        case_key="TC-001",
        sort_order=1,
        title="Secret test",
        category="security",
        weight="Critical",
        question="Check",
        context_hint="src/",
        expected_facts=["OK"],
        contract_type="Grounded Prose",
        rubric="5",
    )
    db_session.add(other_tc)
    await db_session.flush()
    other_run = EvalRun(
        slug="run-secret-1",
        project_id=other_proj.id,
        dataset_version_id=other_dv.id,
        label="PR #1",
        pr_number=1,
        title="Private run",
        branch="main",
        commit_sha="abc1234",
        author="bob",
        model="mock-deterministic",
        chunking="regex-512",
        suite_version="v1.0",
        total_cases=1,
        evaluated_cases=1,
        passed_cases=1,
        verdict="PASS",
        completed_at=datetime.now(UTC),
    )
    db_session.add(other_run)
    await db_session.flush()
    db_session.add(
        EvalResult(
            eval_run_id=other_run.id,
            test_case_id=other_tc.id,
            case_key="TC-001",
            diff_status="PASS",
            verdict="PASS",
            model="mock-deterministic",
            chunking="regex-512",
            latency_ms=10,
            cost_usd=0.0,
            judge_score=5.0,
            judge_rationale="ok",
            schema_valid=True,
            output="ok",
        )
    )
    await db_session.flush()

    cross_tenant = await client.get(f"/api/v1/runs/{other_run.id}", headers=headers)
    assert cross_tenant.status_code == 404
    assert cross_tenant.json()["error"]["code"] == "RUN_NOT_FOUND"
