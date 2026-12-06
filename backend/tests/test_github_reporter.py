from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.eval import EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import DatasetVersion
from app.services.github_reporter import REPORT_MARKER, sync_run_to_github


async def test_github_reporter_dry_run_and_respx_upserts_and_stale_guard(
    db_session: AsyncSession,
    seeded_api_key: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert seeded_api_key.startswith("eg_live_")
    project = (
        await db_session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one()
    policy = (
        await db_session.execute(select(GatePolicy).where(GatePolicy.project_id == project.id))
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

    now = datetime.now(UTC)
    run = EvalRun(
        project_id=project.id,
        dataset_version_id=v24.id,
        baseline_run_id=baseline.id,
        label="PR #88",
        pr_number=88,
        title="Dry run PR test",
        branch="feat/pr-88",
        commit_sha="aaa1111",
        author="maya.chen",
        baseline_branch="main",
        baseline_sha=baseline.commit_sha,
        model="mock-deterministic",
        chunking="regex-512",
        suite_version="v2.4",
        total_cases=25,
        evaluated_cases=25,
        passed_cases=24,
        pass_rate=96.0,
        pass_rate_delta=0.0,
        p95_latency_ms=410,
        p95_latency_delta_ms=-402,
        cost_usd=0.0,
        avg_judge_score=4.7,
        verdict="PASS",
        completed_at=now,
        created_at=now,
    )
    db_session.add(run)
    await db_session.flush()

    settings = get_settings()
    monkeypatch.setattr(settings, "github_token", SecretStr(""))

    # Case D: Dry-run when GITHUB_TOKEN is empty
    dry_res = await sync_run_to_github(
        db_session,
        run=run,
        project=project,
        policy=policy,
        suite_name="codebase-ai-core",
        baseline_run=baseline,
    )
    assert dry_res.status == "dry_run"
    assert run.github_sync_status == "dry_run"
    assert REPORT_MARKER in dry_res.markdown
    assert run.github_sync_payload is not None
    assert run.github_sync_payload["checkState"] == "success"

    # Case A: First live PR comment creates comment + status check
    mock_gh_token = "".join(["ghp", "_mockedtokenvalue1234567890"])
    monkeypatch.setattr(settings, "github_token", SecretStr(mock_gh_token))
    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.get("https://api.github.com/repos/acme/codebase-ai/issues/88/comments").mock(
            return_value=httpx.Response(200, json=[])
        )
        mock_router.post("https://api.github.com/repos/acme/codebase-ai/issues/88/comments").mock(
            return_value=httpx.Response(201, json={"id": 9001})
        )
        mock_router.post("https://api.github.com/repos/acme/codebase-ai/statuses/aaa1111").mock(
            return_value=httpx.Response(201, json={"state": "success"})
        )
        sync1 = await sync_run_to_github(
            db_session,
            run=run,
            project=project,
            policy=policy,
            suite_name="codebase-ai-core",
            baseline_run=baseline,
        )
    assert sync1.status == "synced"
    assert sync1.comment_id == 9001

    # Case B: Force-push newer run reuses sticky comment via PATCH (zero duplicate POSTs)
    newer_run = EvalRun(
        project_id=project.id,
        dataset_version_id=v24.id,
        baseline_run_id=baseline.id,
        label="PR #88",
        pr_number=88,
        title="Newer commit PR #88",
        branch="feat/pr-88",
        commit_sha="bbb2222",
        author="maya.chen",
        baseline_branch="main",
        baseline_sha=baseline.commit_sha,
        model="mock-deterministic",
        chunking="regex-512",
        suite_version="v2.4",
        total_cases=25,
        evaluated_cases=25,
        passed_cases=22,
        pass_rate=88.0,
        pass_rate_delta=-8.0,
        p95_latency_ms=420,
        avg_judge_score=4.1,
        verdict="FAIL",
        completed_at=now + timedelta(seconds=1),
        created_at=now + timedelta(seconds=1),
    )
    db_session.add(newer_run)
    await db_session.flush()

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.patch(
            "https://api.github.com/repos/acme/codebase-ai/issues/comments/9001"
        ).mock(return_value=httpx.Response(200, json={"id": 9001}))
        mock_router.post("https://api.github.com/repos/acme/codebase-ai/statuses/bbb2222").mock(
            return_value=httpx.Response(201, json={"state": "failure"})
        )
        sync2 = await sync_run_to_github(
            db_session,
            run=newer_run,
            project=project,
            policy=policy,
            suite_name="codebase-ai-core",
            baseline_run=baseline,
        )
    assert sync2.status == "synced"
    assert sync2.check_state == "failure"

    # Case C: Stale run must skip GitHub writes completely
    with respx.mock(assert_all_called=True):
        stale_sync = await sync_run_to_github(
            db_session,
            run=run,
            project=project,
            policy=policy,
            suite_name="codebase-ai-core",
            baseline_run=baseline,
        )
    assert stale_sync.status == "skipped_stale"
    assert run.github_sync_status == "skipped_stale"
