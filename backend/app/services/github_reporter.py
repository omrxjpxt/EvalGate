from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from urllib.parse import quote

import httpx
import redis.asyncio as aioredis
import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.services.runs_presenter import run_id_or_slug

logger = structlog.get_logger(__name__)

REPORT_MARKER = "<!-- evalgate:report -->"
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")
_RELEASE_LOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


def _escape_md_cell(value: str) -> str:
    collapsed = value.replace("\r", " ").replace("\n", " ")
    return (
        collapsed.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("`", "'")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _format_plus_count(value: int) -> str:
    return f"+{value}" if value > 0 else "0"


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
    provider_error_count: int = 0,
    project_slug: str | None = None,
) -> str:
    """Render exact <!-- evalgate:report --> Markdown report matching GatePolicy preview."""
    verdict_header = (
        "### EvalGate Check: PASS"
        if run.verdict == "PASS"
        else "### EvalGate Check: FAIL (Merge Blocked)"
    )
    branch_name = _escape_md_cell(policy.protected_branch.strip() or "main")
    safe_label = _escape_md_cell(run.label)
    safe_sha = _escape_md_cell(run.commit_sha)
    safe_model = _escape_md_cell(run.model)
    safe_chunking = _escape_md_cell(run.chunking)
    safe_suite = _escape_md_cell(suite_name)
    safe_version = _escape_md_cell(run.suite_version)
    safe_context = _escape_md_cell(policy.status_check_context)
    base_sha = _escape_md_cell(
        baseline_run.commit_sha if baseline_run else (run.baseline_sha or "none")
    )

    pass_rate = float(run.pass_rate)
    pass_delta = float(run.pass_rate_delta) if run.pass_rate_delta is not None else 0.0
    lat_ms = int(run.p95_latency_ms)
    lat_delta = int(run.p95_latency_delta_ms) if run.p95_latency_delta_ms is not None else 0
    cost_usd = float(run.cost_usd)
    base_cost_usd = float(baseline_run.cost_usd) if baseline_run is not None else 0.0
    cost_from_zero = baseline_run is not None and base_cost_usd == 0.0 and cost_usd > 0.0
    cost_pct = float(run.cost_delta_pct) if run.cost_delta_pct is not None else 0.0
    avg_judge = float(run.avg_judge_score)
    schema_err_count = int(run.schema_errors or 0)
    ungrounded_count = int(run.ungrounded_citation_count or 0)
    crit_count = int(getattr(run, "critical_regressed_count", 0) or 0)

    if baseline_run is not None:
        base_pass_pct = float(baseline_run.pass_rate)
        base_pass_str = (
            f"{base_pass_pct:.1f}% ({baseline_run.passed_cases}/{baseline_run.total_cases})"
        )
        base_lat_str = f"{int(baseline_run.p95_latency_ms)}ms"
        base_cost_str = f"${base_cost_usd:.4f}"
        base_judge_str = f"{float(baseline_run.avg_judge_score):.2f} / 5.0"
        base_schema_str = f"{int(baseline_run.schema_errors or 0)} errors"
        base_ungrounded_str = f"{int(baseline_run.ungrounded_citation_count or 0)} ungrounded"
        base_crit_str = f"{int(getattr(baseline_run, 'critical_regressed_count', 0) or 0)}"
        judge_delta = avg_judge - float(baseline_run.avg_judge_score)
    else:
        base_pass_str = "—"
        base_lat_str = "—"
        base_cost_str = "—"
        base_judge_str = "—"
        base_schema_str = "—"
        base_ungrounded_str = "—"
        base_crit_str = "—"
        judge_delta = 0.0

    pass_ok = (
        run.total_cases > 0
        and pass_rate >= float(policy.min_pass_rate_pct)
        and (baseline_run is None or max(0.0, -pass_delta) <= float(policy.max_pass_drop_pct))
    )
    lat_ok = lat_ms <= policy.p95_latency_ceiling_ms
    cost_ok = baseline_run is None or (
        (not cost_from_zero) and cost_pct <= float(policy.max_cost_increase_pct)
    )
    judge_ok = avg_judge >= float(policy.min_avg_judge_score)
    prov_ok = provider_error_count == 0
    schema_ok = (not policy.strict_json_schema) or schema_err_count == 0
    ground_ok = (not policy.require_grounded_citations) or ungrounded_count == 0
    crit_ok = (not policy.block_on_critical_regression) or crit_count == 0

    if baseline_run is None:
        cost_delta_str = "—"
    elif cost_from_zero:
        cost_delta_str = "from $0"
    elif run.cost_delta_pct is not None:
        cost_delta_str = f"{cost_pct:+.1f}%"
    else:
        cost_delta_str = "—"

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
            cost_delta_str,
            f"<= +{float(policy.max_cost_increase_pct):g}% max delta",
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
            "Provider Errors",
            "—",
            f"{provider_error_count} errors",
            _format_plus_count(provider_error_count),
            "0 transport/auth errors",
            prov_ok,
        ),
        (
            "JSON Schema",
            base_schema_str,
            f"{schema_err_count} errors",
            _format_plus_count(schema_err_count),
            "Strict (0 allowed)" if policy.strict_json_schema else "Non-blocking",
            schema_ok,
        ),
        (
            "Grounded Citations",
            base_ungrounded_str,
            f"{ungrounded_count} ungrounded",
            _format_plus_count(ungrounded_count),
            "Verify git tree paths" if policy.require_grounded_citations else "Advisory only",
            ground_ok,
        ),
        (
            "Critical Regressions",
            base_crit_str,
            f"{crit_count}",
            _format_plus_count(crit_count),
            "Block on regression" if policy.block_on_critical_regression else "Advisory only",
            crit_ok,
        ),
    ]

    app_url = frontend_base_url.rstrip("/")
    project_qs = f"?project={quote(project_slug, safe='')}" if project_slug else ""
    diff_url = f"{app_url}/runs/{run_id_or_slug(run)}{project_qs}"
    lines = [
        REPORT_MARKER,
        verdict_header,
        "",
        (
            f"Comparing `{safe_label}@{safe_sha}` (`{safe_model}` · `{safe_chunking}`) "
            f"against `{branch_name}@{base_sha}` on suite `{safe_suite} {safe_version}`."
        ),
        "",
        f"| Metric | {branch_name} | {safe_label} | Delta | Policy | Status |",
        "| :--- | ---: | ---: | ---: | :--- | :--- |",
        *[
            f"| {name} | {base_v} | {cand_v} | {delta_v} | {rule_v} | {'PASS' if ok else 'FAIL'} |"
            for name, base_v, cand_v, delta_v, rule_v, ok in rows
        ],
        "",
        (
            f"Context: `{safe_context}` · "
            f"[Inspect side-by-side diffs in EvalGate]({diff_url})"
        ),
    ]
    return "\n".join(lines)


async def _acquire_pr_lock(
    redis_client: aioredis.Redis | None,
    lock_key: str,
    *,
    timeout_sec: float = 5.0,
) -> tuple[bool, str | None]:
    if redis_client is None:
        return True, None
    token = uuid.uuid4().hex
    deadline = asyncio.get_running_loop().time() + timeout_sec
    while asyncio.get_running_loop().time() < deadline:
        acquired = await redis_client.set(lock_key, token, nx=True, ex=30)
        if acquired:
            return True, token
        await asyncio.sleep(0.1)
    return False, None


async def _release_pr_lock(
    redis_client: aioredis.Redis | None,
    lock_key: str,
    token: str | None,
) -> None:
    if redis_client is None or token is None:
        return
    try:
        await redis_client.eval(_RELEASE_LOCK_LUA, 1, lock_key, token)  # type: ignore[misc]
    except Exception as exc:
        logger.warning(
            "github_pr_lock_release_failed",
            lock_key=lock_key,
            error=redact_secrets(str(exc)),
        )


async def _count_provider_errors(db: AsyncSession, run_id: uuid.UUID) -> int:
    count = (
        await db.execute(
            select(func.count(EvalResult.id)).where(
                EvalResult.eval_run_id == run_id,
                EvalResult.provider_error.is_not(None),
            )
        )
    ).scalar_one()
    return int(count or 0)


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
    project_qs = f"?project={quote(project.slug, safe='')}" if project.slug else ""
    target_url = f"{app_url}/runs/{run_id_or_slug(run)}{project_qs}"
    check_state = "success" if run.verdict == "PASS" else "failure"
    provider_error_count = await _count_provider_errors(db, run.id)

    if run.pr_number is None:
        markdown = build_pr_markdown(
            run=run,
            baseline_run=baseline_run,
            policy=policy,
            suite_name=suite_name,
            frontend_base_url=app_url,
            provider_error_count=provider_error_count,
            project_slug=project.slug,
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
    locked, lock_token = await _acquire_pr_lock(redis_client, lock_key)
    if not locked:
        markdown = build_pr_markdown(
            run=run,
            baseline_run=baseline_run,
            policy=policy,
            suite_name=suite_name,
            frontend_base_url=app_url,
            provider_error_count=provider_error_count,
            project_slug=project.slug,
        )
        run.github_sync_status = "failed"
        run.github_sync_payload = {
            "error": "PR sync lock timed out; deferred for retry.",
            "deferred": True,
        }
        await db.flush()
        logger.warning("github_sync_lock_timeout", run_id=str(run.id), pr_number=run.pr_number)
        return GitHubSyncResult(
            status="failed",
            comment_id=run.github_comment_id,
            check_state=check_state,
            context=policy.status_check_context,
            markdown=markdown,
            target_url=target_url,
        )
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
            provider_error_count=provider_error_count,
            project_slug=project.slug,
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
            # Persist comment ID immediately so a subsequent status failure retries via PATCH.
            run.github_comment_id = posted_comment_id
            await db.flush()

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
            run.github_sync_payload = {
                "error": redact_secrets(str(exc)),
                "commentId": run.github_comment_id,
            }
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
        await _release_pr_lock(redis_client, lock_key, lock_token)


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
