from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass

import httpx
import redis.asyncio as aioredis
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.models.eval import EvalRun
from app.models.project import GatePolicy, Project
from app.services.runs_presenter import run_id_or_slug

logger = structlog.get_logger(__name__)

REPORT_MARKER = "<!-- evalgate:report -->"
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")


@dataclass(frozen=True)
class GitHubSyncResult:
    status: str
    comment_id: int | None
    check_state: str
    context: str
    markdown: str
    target_url: str


def build_pr_markdown(
    *,
    run: EvalRun,
    baseline_run: EvalRun | None,
    policy: GatePolicy,
    suite_name: str,
    frontend_base_url: str,
) -> str:
    """Render exact <!-- evalgate:report --> Markdown report matching GatePolicy preview."""
    verdict_header = (
        "### EvalGate Check: PASS"
        if run.verdict == "PASS"
        else "### EvalGate Check: FAIL (Merge Blocked)"
    )
    branch_name = policy.protected_branch.strip() or "main"
    base_sha = baseline_run.commit_sha if baseline_run else (run.baseline_sha or "none")

    pass_rate = float(run.pass_rate)
    pass_delta = float(run.pass_rate_delta) if run.pass_rate_delta is not None else 0.0
    lat_ms = int(run.p95_latency_ms)
    lat_delta = int(run.p95_latency_delta_ms) if run.p95_latency_delta_ms is not None else 0
    cost_usd = float(run.cost_usd)
    cost_pct = float(run.cost_delta_pct) if run.cost_delta_pct is not None else 0.0
    avg_judge = float(run.avg_judge_score)

    if baseline_run is not None:
        base_pass_pct = float(baseline_run.pass_rate)
        base_pass_str = (
            f"{base_pass_pct:.1f}% ({baseline_run.passed_cases}/{baseline_run.total_cases})"
        )
        base_lat_str = f"{int(baseline_run.p95_latency_ms)}ms"
        base_cost_str = f"${float(baseline_run.cost_usd):.4f}"
        base_judge_str = f"{float(baseline_run.avg_judge_score):.2f} / 5.0"
        base_schema_str = f"{baseline_run.schema_errors} errors"
        base_ungrounded_str = f"{baseline_run.ungrounded_citation_count} ungrounded"
        base_crit_str = f"{baseline_run.regressed_count}"
        judge_delta = avg_judge - float(baseline_run.avg_judge_score)
    else:
        base_pass_str = "—"
        base_lat_str = "—"
        base_cost_str = "—"
        base_judge_str = "—"
        base_schema_str = "—"
        base_ungrounded_str = "—"
        base_crit_str = "0"
        judge_delta = 0.0

    pass_ok = pass_rate >= float(policy.min_pass_rate_pct) and (
        baseline_run is None or max(0.0, -pass_delta) <= float(policy.max_pass_drop_pct)
    )
    lat_ok = lat_ms <= policy.p95_latency_ceiling_ms
    cost_ok = baseline_run is None or cost_pct <= float(policy.max_cost_increase_pct)
    judge_ok = avg_judge >= float(policy.min_avg_judge_score)
    schema_ok = (not policy.strict_json_schema) or run.schema_errors == 0
    ground_ok = (not policy.require_grounded_citations) or run.ungrounded_citation_count == 0
    crit_ok = (not policy.block_on_critical_regression) or run.regressed_count == 0

    rows = [
        (
            "Pass Rate",
            base_pass_str,
            f"{pass_rate:.1f}% ({run.passed_cases}/{run.total_cases})",
            f"{pass_delta:+.1f}%" if baseline_run else "baseline",
            (
                f">= {float(policy.min_pass_rate_pct):.1f}% floor, "
                f"<= {float(policy.max_pass_drop_pct):.1f}% drop"
            ),
            pass_ok,
        ),
        (
            "p95 Latency",
            base_lat_str,
            f"{lat_ms}ms",
            f"{lat_delta:+d}ms" if baseline_run else "—",
            f"<= {policy.p95_latency_ceiling_ms}ms ceiling",
            lat_ok,
        ),
        (
            "Est. Cost / Run",
            base_cost_str,
            f"${cost_usd:.4f}",
            f"{cost_pct:+.1f}%" if baseline_run and run.cost_delta_pct is not None else "—",
            f"<= +{int(round(float(policy.max_cost_increase_pct)))}% max delta",
            cost_ok,
        ),
        (
            "Avg Judge Score",
            base_judge_str,
            f"{avg_judge:.2f} / 5.0",
            f"{judge_delta:+.2f}" if baseline_run else "—",
            f">= {float(policy.min_avg_judge_score):.1f} minimum",
            judge_ok,
        ),
        (
            "JSON Schema",
            base_schema_str,
            f"{run.schema_errors} errors",
            f"+{run.schema_errors}",
            "Strict (0 allowed)" if policy.strict_json_schema else "Non-blocking",
            schema_ok,
        ),
        (
            "Grounded Citations",
            base_ungrounded_str,
            f"{run.ungrounded_citation_count} ungrounded",
            f"+{run.ungrounded_citation_count}",
            "Verify git tree paths" if policy.require_grounded_citations else "Advisory only",
            ground_ok,
        ),
        (
            "Critical Regressions",
            base_crit_str,
            f"{run.regressed_count}",
            f"+{run.regressed_count}",
            "Block on regression" if policy.block_on_critical_regression else "Advisory only",
            crit_ok,
        ),
    ]

    app_url = frontend_base_url.rstrip("/")
    diff_url = f"{app_url}/runs/{run_id_or_slug(run)}"
    lines = [
        REPORT_MARKER,
        verdict_header,
        "",
        (
            f"Comparing `{run.label}@{run.commit_sha}` (`{run.model}` · `{run.chunking}`) "
            f"against `{branch_name}@{base_sha}` on suite `{suite_name} {run.suite_version}`."
        ),
        "",
        f"| Metric | {branch_name} | {run.label} | Delta | Policy | Status |",
        "| :--- | ---: | ---: | ---: | :--- | :--- |",
        *[
            f"| {name} | {base_v} | {cand_v} | {delta_v} | {rule_v} | {'PASS' if ok else 'FAIL'} |"
            for name, base_v, cand_v, delta_v, rule_v, ok in rows
        ],
        "",
        (
            f"Context: `{policy.status_check_context}` · "
            f"[Inspect side-by-side diffs in EvalGate]({diff_url})"
        ),
    ]
    return "\n".join(lines)


async def _acquire_pr_lock(
    redis_client: aioredis.Redis | None,
    lock_key: str,
    *,
    timeout_sec: float = 5.0,
) -> bool:
    if redis_client is None:
        return True
    deadline = asyncio.get_running_loop().time() + timeout_sec
    while asyncio.get_running_loop().time() < deadline:
        acquired = await redis_client.set(lock_key, "1", nx=True, ex=15)
        if acquired:
            return True
        await asyncio.sleep(0.1)
    return False


async def sync_run_to_github(
    db: AsyncSession,
    *,
    run: EvalRun,
    project: Project,
    policy: GatePolicy,
    suite_name: str,
    baseline_run: EvalRun | None = None,
    redis_client: aioredis.Redis | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> GitHubSyncResult:
    """Lock per PR, guard against stale commits, and upsert comment/status (or dry-run)."""
    settings = get_settings()
    app_url = settings.frontend_base_url.rstrip("/")
    target_url = f"{app_url}/runs/{run_id_or_slug(run)}"
    check_state = "success" if run.verdict == "PASS" else "failure"

    if run.pr_number is None:
        markdown = build_pr_markdown(
            run=run,
            baseline_run=baseline_run,
            policy=policy,
            suite_name=suite_name,
            frontend_base_url=app_url,
        )
        return GitHubSyncResult(
            status=run.github_sync_status,
            comment_id=run.github_comment_id,
            check_state=check_state,
            context=policy.status_check_context,
            markdown=markdown,
            target_url=target_url,
        )

    lock_key = f"gh:pr_lock:{project.id}:{run.pr_number}"
    locked = await _acquire_pr_lock(redis_client, lock_key)
    try:
        latest_pr_run_id = (
            await db.execute(
                select(EvalRun.id)
                .where(
                    EvalRun.project_id == project.id,
                    EvalRun.pr_number == run.pr_number,
                    EvalRun.verdict != "CANCELLED",
                )
                .order_by(EvalRun.created_at.desc(), EvalRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        markdown = build_pr_markdown(
            run=run,
            baseline_run=baseline_run,
            policy=policy,
            suite_name=suite_name,
            frontend_base_url=app_url,
        )

        if run.verdict == "CANCELLED" or (
            latest_pr_run_id is not None and latest_pr_run_id != run.id
        ):
            run.github_sync_status = "skipped_stale"
            run.github_sync_payload = {
                "status": "skipped_stale",
                "checkState": check_state,
                "context": policy.status_check_context,
            }
            await db.flush()
            return GitHubSyncResult(
                status="skipped_stale",
                comment_id=run.github_comment_id,
                check_state=check_state,
                context=policy.status_check_context,
                markdown=markdown,
                target_url=target_url,
            )

        token = settings.github_token.get_secret_value().strip()
        if not token:
            run.github_sync_status = "dry_run"
            run.github_sync_payload = {
                "markdown": markdown,
                "checkState": check_state,
                "context": policy.status_check_context,
                "targetUrl": target_url,
            }
            await db.flush()
            logger.info(
                "github_sync_dry_run",
                pr_number=run.pr_number,
                commit_sha=run.commit_sha,
                check_state=check_state,
            )
            return GitHubSyncResult(
                status="dry_run",
                comment_id=None,
                check_state=check_state,
                context=policy.status_check_context,
                markdown=markdown,
                target_url=target_url,
            )

        if (
            not _SAFE_SEGMENT_RE.match(project.org)
            or not _SAFE_SEGMENT_RE.match(project.name)
            or not _SAFE_SEGMENT_RE.match(run.commit_sha)
            or ".." in project.org
            or ".." in project.name
            or ".." in run.commit_sha
        ):
            raise ValueError("Unsafe repository org, name, or commit SHA for GitHub sync.")

        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        api_base = f"https://api.github.com/repos/{project.org}/{project.name}"
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            follow_redirects=False,
        )

        try:
            existing_comment_id: int | None = (
                run.github_comment_id
                or (
                    await db.execute(
                        select(EvalRun.github_comment_id)
                        .where(
                            EvalRun.project_id == project.id,
                            EvalRun.pr_number == run.pr_number,
                            EvalRun.github_comment_id.is_not(None),
                        )
                        .order_by(EvalRun.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            )

            if existing_comment_id is None:
                list_resp = await client.get(
                    f"{api_base}/issues/{run.pr_number}/comments",
                    headers=headers,
                    params={"per_page": 100},
                )
                if list_resp.status_code == 200:
                    for comment in list_resp.json():
                        if isinstance(comment, dict) and REPORT_MARKER in str(
                            comment.get("body", "")
                        ):
                            existing_comment_id = int(comment["id"])
                            break

            if existing_comment_id is not None:
                c_resp = await client.patch(
                    f"{api_base}/issues/comments/{existing_comment_id}",
                    headers=headers,
                    json={"body": markdown},
                )
            else:
                c_resp = await client.post(
                    f"{api_base}/issues/{run.pr_number}/comments",
                    headers=headers,
                    json={"body": markdown},
                )

            c_resp.raise_for_status()
            posted_comment_id = int(c_resp.json()["id"])

            status_resp = await client.post(
                f"{api_base}/statuses/{run.commit_sha}",
                headers=headers,
                json={
                    "state": check_state,
                    "context": policy.status_check_context,
                    "target_url": target_url,
                    "description": (f"EvalGate {run.verdict}: {float(run.pass_rate):.1f}% pass")[
                        :140
                    ],
                },
            )
            status_resp.raise_for_status()

            run.github_comment_id = posted_comment_id
            run.github_sync_status = "synced"
            run.github_sync_payload = {
                "commentId": posted_comment_id,
                "checkState": check_state,
                "context": policy.status_check_context,
                "targetUrl": target_url,
            }
            await db.flush()
            return GitHubSyncResult(
                status="synced",
                comment_id=posted_comment_id,
                check_state=check_state,
                context=policy.status_check_context,
                markdown=markdown,
                target_url=target_url,
            )
        except Exception as exc:
            run.github_sync_status = "failed"
            run.github_sync_payload = {"error": redact_secrets(str(exc))}
            await db.flush()
            logger.error(
                "github_sync_failed",
                run_id=str(run.id),
                error=redact_secrets(str(exc)),
            )
            raise
        finally:
            if owns_client:
                await client.aclose()
    finally:
        if locked and redis_client is not None:
            await redis_client.delete(lock_key)


async def fetch_suite_name_and_baseline(
    db: AsyncSession,
    run: EvalRun,
) -> tuple[str, EvalRun | None]:
    from app.models.suite import DatasetVersion, Suite

    suite_name = (
        await db.execute(
            select(Suite.slug)
            .join(DatasetVersion, DatasetVersion.suite_id == Suite.id)
            .where(DatasetVersion.id == run.dataset_version_id)
        )
    ).scalar_one_or_none() or "codebase-ai-core"

    baseline_run: EvalRun | None = None
    if run.baseline_run_id is not None:
        baseline_run = (
            await db.execute(select(EvalRun).where(EvalRun.id == run.baseline_run_id))
        ).scalar_one_or_none()
    return suite_name, baseline_run


def ensure_uuid(val: str | uuid.UUID) -> uuid.UUID:
    return val if isinstance(val, uuid.UUID) else uuid.UUID(val)
