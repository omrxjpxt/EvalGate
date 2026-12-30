from __future__ import annotations

import asyncio
import base64
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_enqueue_eval_run, require_project
from app.api.errors import APIError
from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.core.ssrf import SSRFValidationError, prepare_pinned_target
from app.db.session import get_db
from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import DatasetVersion, Suite, TestCase
from app.providers.gemini import _SAFE_GEMINI_MODEL_RE
from app.providers.openai_compatible import (
    build_chat_completions_url,
    should_attach_openai_api_key,
)
from app.schemas.run import (
    CaseOutcomeTickDTO,
    CreateEvalRunRequest,
    GitHubSyncResponse,
    RunDetailResponse,
    RunFilterCountsDTO,
    RunListItemDTO,
    RunListResponse,
    TriggerEvalRunResponse,
)
from app.services.diff_engine import resolve_baseline_run
from app.services.github_reporter import fetch_suite_name_and_baseline, sync_run_to_github
from app.services.runs_presenter import (
    build_comparisons,
    build_outcome_track,
    build_top_regressions,
    extract_provider_error,
    format_completed_at,
    run_id_or_slug,
    run_to_dto,
)
from app.worker.tasks import publish_run_event, run_events_channel

router = APIRouter(prefix="/runs", tags=["runs"])


def _encode_cursor(created_at: datetime, run_id: uuid.UUID) -> str:
    payload = json.dumps({"ts": created_at.isoformat(), "id": str(run_id)})
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        ts = datetime.fromisoformat(str(data["ts"]))
        run_id = uuid.UUID(str(data["id"]))
        return ts, run_id
    except Exception as exc:
        raise APIError(400, "BAD_REQUEST", "Invalid pagination cursor.") from exc


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _apply_run_filters(
    stmt: Select[tuple[EvalRun]],
    *,
    project: Project,
    run_filter: str,
    q: str | None,
) -> Select[tuple[EvalRun]]:
    if run_filter == "pr":
        stmt = stmt.where(EvalRun.pr_number.is_not(None))
    elif run_filter == "main":
        stmt = stmt.where(EvalRun.branch == project.default_branch)
    elif run_filter == "failed":
        # Exclude CANCELLED force-push runs from Failed regression view.
        stmt = stmt.where(EvalRun.verdict == "FAIL")

    if q and q.strip():
        escaped = _escape_like(q.strip())
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                EvalRun.label.ilike(pattern, escape="\\"),
                EvalRun.title.ilike(pattern, escape="\\"),
                EvalRun.branch.ilike(pattern, escape="\\"),
                EvalRun.commit_sha.ilike(pattern, escape="\\"),
                EvalRun.author.ilike(pattern, escape="\\"),
                EvalRun.model.ilike(pattern, escape="\\"),
                EvalRun.chunking.ilike(pattern, escape="\\"),
            )
        )
    return stmt


@router.get("", response_model=RunListResponse)
async def list_runs(
    filter: Literal["all", "pr", "main", "failed"] = Query(default="all"),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=256),
    project: Project = Depends(require_project("runs:read")),
    db: AsyncSession = Depends(get_db),
) -> RunListResponse:
    counts_row = (
        await db.execute(
            select(
                func.count(EvalRun.id),
                func.coalesce(func.sum(case((EvalRun.pr_number.is_not(None), 1), else_=0)), 0),
                func.coalesce(
                    func.sum(case((EvalRun.branch == project.default_branch, 1), else_=0)), 0
                ),
                func.coalesce(func.sum(case((EvalRun.verdict == "FAIL", 1), else_=0)), 0),
            ).where(EvalRun.project_id == project.id)
        )
    ).one()

    counts = RunFilterCountsDTO(
        all=int(counts_row[0] or 0),
        pr=int(counts_row[1] or 0),
        main=int(counts_row[2] or 0),
        failed=int(counts_row[3] or 0),
    )

    total_stmt = _apply_run_filters(
        select(EvalRun).where(EvalRun.project_id == project.id),
        project=project,
        run_filter=filter,
        q=q,
    )
    total = int(
        (await db.execute(select(func.count()).select_from(total_stmt.subquery()))).scalar_one()
    )

    list_stmt = _apply_run_filters(
        select(EvalRun)
        .options(
            selectinload(EvalRun.baseline_run),
            selectinload(EvalRun.superseded_by_run),
        )
        .where(EvalRun.project_id == project.id),
        project=project,
        run_filter=filter,
        q=q,
    )

    if cursor:
        cursor_ts, cursor_id = _decode_cursor(cursor)
        list_stmt = list_stmt.where(
            or_(
                EvalRun.created_at < cursor_ts,
                and_(EvalRun.created_at == cursor_ts, EvalRun.id < cursor_id),
            )
        )

    rows = list(
        (
            await db.execute(
                list_stmt.order_by(EvalRun.created_at.desc(), EvalRun.id.desc()).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        _encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )

    if not page_rows:
        return RunListResponse(items=[], counts=counts, next_cursor=None, total=total)

    run_ids = [r.id for r in page_rows]
    version_ids = list({r.dataset_version_id for r in page_rows})

    tcs = list(
        (
            await db.execute(
                select(TestCase)
                .where(TestCase.dataset_version_id.in_(version_ids))
                .order_by(TestCase.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    tcs_by_version: dict[uuid.UUID, list[TestCase]] = {}
    for tc in tcs:
        tcs_by_version.setdefault(tc.dataset_version_id, []).append(tc)

    res_rows = list(
        (await db.execute(select(EvalResult).where(EvalResult.eval_run_id.in_(run_ids))))
        .scalars()
        .all()
    )
    results_by_run: dict[uuid.UUID, list[EvalResult]] = {}
    baseline_result_ids: set[uuid.UUID] = set()
    for res in res_rows:
        results_by_run.setdefault(res.eval_run_id, []).append(res)
        if res.baseline_result_id is not None:
            baseline_result_ids.add(res.baseline_result_id)

    baseline_latencies: dict[object, int] = {}
    if baseline_result_ids:
        lat_rows = await db.execute(
            select(EvalResult.id, EvalResult.latency_ms).where(
                EvalResult.id.in_(list(baseline_result_ids))
            )
        )
        baseline_latencies = {row[0]: int(row[1]) for row in lat_rows.all()}

    items: list[RunListItemDTO] = []
    for run in page_rows:
        run_results = results_by_run.get(run.id, [])
        res_by_tc: dict[object, EvalResult] = {r.test_case_id: r for r in run_results}
        ordered_tcs = tcs_by_version.get(run.dataset_version_id, [])

        track = build_outcome_track(ordered_tcs, res_by_tc, run.total_cases)
        top_reg = build_top_regressions(run_results, baseline_latencies, limit=3)
        prov_err_count = sum(1 for r in run_results if extract_provider_error(r) is not None)
        base_dto = run_to_dto(run, provider_error_count=prov_err_count)
        items.append(
            RunListItemDTO(
                **base_dto.model_dump(),
                outcome_track=track,
                top_regressions=top_reg,
            )
        )

    return RunListResponse(items=items, counts=counts, next_cursor=next_cursor, total=total)


@router.get("/{run_id}", response_model=RunDetailResponse)
async def get_run_detail(
    run_id: str,
    diff_status: Literal["REGRESSED", "IMPROVED", "PASS", "FAIL"] | None = Query(
        default=None, alias="diffStatus"
    ),
    schema_only: bool = Query(default=False, alias="schemaOnly"),
    project: Project = Depends(require_project("runs:read")),
    db: AsyncSession = Depends(get_db),
) -> RunDetailResponse:
    try:
        parsed_uuid: uuid.UUID | None = uuid.UUID(run_id)
    except ValueError:
        parsed_uuid = None

    predicate = (
        or_(EvalRun.id == parsed_uuid, EvalRun.slug == run_id)
        if parsed_uuid is not None
        else EvalRun.slug == run_id
    )
    run = (
        await db.execute(
            select(EvalRun)
            .options(
                selectinload(EvalRun.baseline_run).selectinload(EvalRun.baseline_run),
                selectinload(EvalRun.baseline_run).selectinload(EvalRun.superseded_by_run),
                selectinload(EvalRun.superseded_by_run),
            )
            .where(and_(EvalRun.project_id == project.id, predicate))
        )
    ).scalar_one_or_none()

    if run is None:
        # Strict 404 even if ID belongs to another project (anti-enumeration rule).
        raise APIError(404, "RUN_NOT_FOUND", f"Evaluation run '{run_id}' was not found.")

    test_cases = list(
        (
            await db.execute(
                select(TestCase)
                .where(TestCase.dataset_version_id == run.dataset_version_id)
                .order_by(TestCase.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )

    cand_results = list(
        (await db.execute(select(EvalResult).where(EvalResult.eval_run_id == run.id)))
        .scalars()
        .all()
    )
    cand_by_tc: dict[object, EvalResult] = {r.test_case_id: r for r in cand_results}

    baseline_results_by_id: dict[object, EvalResult] = {}
    if run.baseline_run_id is not None:
        base_rows = list(
            (
                await db.execute(
                    select(EvalResult).where(EvalResult.eval_run_id == run.baseline_run_id)
                )
            )
            .scalars()
            .all()
        )
        baseline_results_by_id = {r.id: r for r in base_rows}

    outcome_track: list[CaseOutcomeTickDTO] = build_outcome_track(
        test_cases, cand_by_tc, run.total_cases
    )
    comparisons = build_comparisons(test_cases, cand_by_tc, baseline_results_by_id)

    if diff_status is not None:
        comparisons = [c for c in comparisons if c.diff_status == diff_status]
    if schema_only:
        comparisons = [c for c in comparisons if len(c.candidate.schema_errors) > 0]

    baseline_dto = run_to_dto(run.baseline_run) if run.baseline_run is not None else None
    prov_err_count = sum(1 for r in cand_results if extract_provider_error(r) is not None)

    return RunDetailResponse(
        run=run_to_dto(run, provider_error_count=prov_err_count),
        baseline_run=baseline_dto,
        ungrounded_citation_count=run.ungrounded_citation_count,
        outcome_track=outcome_track,
        comparisons=comparisons,
    )


async def _resolve_suite_and_version(
    db: AsyncSession,
    project: Project,
    suite_name: str | None,
    suite_version: str | None,
) -> tuple[Suite, DatasetVersion]:
    if suite_name:
        suite = (
            await db.execute(
                select(Suite).where(Suite.project_id == project.id, Suite.slug == suite_name)
            )
        ).scalar_one_or_none()
    elif project.active_suite_id is not None:
        suite = (
            await db.execute(
                select(Suite).where(
                    Suite.id == project.active_suite_id,
                    Suite.project_id == project.id,
                )
            )
        ).scalar_one_or_none()
    else:
        suite = (
            await db.execute(
                select(Suite).where(Suite.project_id == project.id).order_by(Suite.created_at.asc())
            )
        ).scalar_one_or_none()

    if suite is None:
        raise APIError(404, "SUITE_NOT_FOUND", "Target evaluation suite was not found.")

    if suite_version:
        dv = (
            await db.execute(
                select(DatasetVersion).where(
                    DatasetVersion.suite_id == suite.id,
                    DatasetVersion.version == suite_version,
                )
            )
        ).scalar_one_or_none()
    else:
        dv = (
            await db.execute(
                select(DatasetVersion).where(
                    DatasetVersion.suite_id == suite.id,
                    DatasetVersion.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if dv is None:
            dv = (
                await db.execute(
                    select(DatasetVersion)
                    .where(DatasetVersion.suite_id == suite.id)
                    .order_by(DatasetVersion.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

    if dv is None:
        raise APIError(404, "VERSION_NOT_FOUND", "Target dataset version was not found.")
    return suite, dv


def _resolve_run_label(payload: CreateEvalRunRequest, default_branch: str) -> str:
    if payload.label:
        return payload.label
    if payload.pr_number is not None:
        return f"PR #{payload.pr_number}"
    if payload.branch == default_branch:
        return default_branch
    return "manual"


@router.post("", status_code=202, response_model=TriggerEvalRunResponse)
async def trigger_eval_run(
    payload: CreateEvalRunRequest,
    project: Project = Depends(require_project("runs:write")),
    db: AsyncSession = Depends(get_db),
    enqueue_run: Callable[[str], Awaitable[None]] = Depends(get_enqueue_eval_run),
) -> TriggerEvalRunResponse:
    """Create a RUNNING evaluation, cancel superseded PR commits, commit, and enqueue ARQ."""
    settings = get_settings()

    provider_name = payload.provider
    if provider_name is None:
        if payload.model == "mock-deterministic":
            provider_name = "mock-deterministic"
        elif payload.target_url:
            provider_name = "http-endpoint"
        else:
            provider_name = "gemini"

    target_url = payload.target_url.strip() if payload.target_url else None
    # Release any active read transaction from require_project() before external DNS resolution.
    if db.in_transaction():
        await db.commit()
    if provider_name == "gemini":
        if not settings.gemini_api_key.get_secret_value().strip():
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "GEMINI_API_KEY is not configured on the backend server.",
            )
        if not _SAFE_GEMINI_MODEL_RE.match(payload.model) or ".." in payload.model:
            raise APIError(422, "VALIDATION_ERROR", "Invalid Gemini model identifier.")
        if target_url is not None:
            try:
                await prepare_pinned_target(
                    target_url,
                    allow_insecure_http=settings.allow_insecure_target_http,
                    allow_local_targets=settings.allow_local_targets,
                )
            except SSRFValidationError as exc:
                raise APIError(422, "VALIDATION_ERROR", f"Invalid targetUrl: {exc}") from exc
    elif provider_name == "http-endpoint":
        if not target_url:
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "targetUrl is required when provider is 'http-endpoint'.",
            )
        try:
            await prepare_pinned_target(
                target_url,
                allow_insecure_http=settings.allow_insecure_target_http,
                allow_local_targets=settings.allow_local_targets,
            )
        except SSRFValidationError as exc:
            raise APIError(422, "VALIDATION_ERROR", f"Invalid targetUrl: {exc}") from exc
    elif provider_name == "openai-compatible":
        if not payload.model.strip():
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "model is required when provider is 'openai-compatible'.",
            )
        effective_base = (target_url or settings.effective_openai_base_url).strip()
        if not effective_base:
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "OPENAI_COMPATIBLE_BASE_URL or targetUrl is required for 'openai-compatible'.",
            )
        if not target_url and not settings.openai_compatible_configured:
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "OPENAI_COMPATIBLE_BASE_URL or OPENAI_API_KEY is not configured "
                "on the backend server.",
            )
        completions_url = build_chat_completions_url(effective_base)
        try:
            pinned = await prepare_pinned_target(
                completions_url,
                allow_insecure_http=settings.allow_insecure_target_http,
                allow_local_targets=settings.allow_local_targets,
            )
        except SSRFValidationError as exc:
            raise APIError(422, "VALIDATION_ERROR", f"Invalid targetUrl: {exc}") from exc
        origin_matches_configured = should_attach_openai_api_key(
            completions_url, settings.effective_openai_base_url
        )
        key_for_target = settings.effective_openai_api_key if origin_matches_configured else ""
        if (
            not key_for_target
            and not pinned.is_loopback
            and pinned.hostname.lower() == "api.openai.com"
        ):
            raise APIError(
                422,
                "VALIDATION_ERROR",
                "OPENAI_API_KEY (or OPENAI_COMPATIBLE_API_KEY) is not configured "
                "on the backend server.",
            )
        target_url = effective_base.rstrip("/")
    elif target_url is not None:
        try:
            await prepare_pinned_target(
                target_url,
                allow_insecure_http=settings.allow_insecure_target_http,
                allow_local_targets=settings.allow_local_targets,
            )
        except SSRFValidationError as exc:
            raise APIError(422, "VALIDATION_ERROR", f"Invalid targetUrl: {exc}") from exc

    _suite, dv = await _resolve_suite_and_version(
        db, project, payload.suite_name, payload.suite_version
    )
    if dv.case_count <= 0:
        raise APIError(
            422,
            "VALIDATION_ERROR",
            f"Suite version '{dv.version}' has no test cases yet. "
            "Add at least one test case before running an evaluation.",
        )

    existing_active = (
        await db.execute(
            select(EvalRun.id).where(
                EvalRun.project_id == project.id,
                EvalRun.commit_sha == payload.commit_sha,
                EvalRun.dataset_version_id == dv.id,
                EvalRun.provider == provider_name,
                EvalRun.target_url.is_not_distinct_from(target_url),
                EvalRun.model == payload.model,
                EvalRun.chunking == payload.chunking,
                EvalRun.verdict == "RUNNING",
            )
        )
    ).scalar_one_or_none()
    if existing_active is not None:
        raise APIError(
            409,
            "RUN_ALREADY_ACTIVE",
            "An evaluation run for this commit, suite version, model, "
            "and variant is already running.",
        )

    policy = (
        await db.execute(select(GatePolicy).where(GatePolicy.project_id == project.id))
    ).scalar_one_or_none()
    protected_branch = policy.protected_branch if policy else project.default_branch
    baseline_run = await resolve_baseline_run(
        db,
        project_id=project.id,
        protected_branch=protected_branch,
        dataset_version_id=dv.id,
        provider=provider_name,
    )

    now = datetime.now(UTC)
    label = _resolve_run_label(payload, project.default_branch)
    title = payload.title or f"Eval sweep: {payload.model} + {payload.chunking}"

    new_run = EvalRun(
        project_id=project.id,
        dataset_version_id=dv.id,
        baseline_run_id=baseline_run.id if baseline_run else None,
        label=label,
        pr_number=payload.pr_number,
        title=title,
        branch=payload.branch,
        commit_sha=payload.commit_sha,
        author=payload.author,
        baseline_branch=baseline_run.branch if baseline_run else protected_branch,
        baseline_sha=baseline_run.commit_sha if baseline_run else "",
        provider=provider_name,
        model=payload.model,
        chunking=payload.chunking,
        suite_version=dv.version,
        target_url=target_url,
        total_cases=dv.case_count,
        evaluated_cases=0,
        passed_cases=0,
        verdict="RUNNING",
        last_heartbeat_at=now,
        started_at=now,
        created_at=now,
    )
    db.add(new_run)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise APIError(
            409,
            "RUN_ALREADY_ACTIVE",
            "An evaluation run for this commit, suite version, model, "
            "and variant is already running.",
        ) from exc

    cancelled_ids: list[uuid.UUID] = []
    if payload.pr_number is not None:
        prior_running = list(
            (
                await db.execute(
                    select(EvalRun).where(
                        EvalRun.project_id == project.id,
                        EvalRun.pr_number == payload.pr_number,
                        EvalRun.commit_sha != new_run.commit_sha,
                        EvalRun.id != new_run.id,
                        EvalRun.verdict == "RUNNING",
                    )
                )
            )
            .scalars()
            .all()
        )
        for old_run in prior_running:
            old_run.verdict = "CANCELLED"
            old_run.superseded_by_run_id = new_run.id
            old_run.completed_at = now
            violations = list(old_run.rule_violations or [])
            violations.append(f"Superseded by newer commit {new_run.commit_sha}")
            old_run.rule_violations = violations
            cancelled_ids.append(old_run.id)

    # Commit before enqueueing so worker immediately reads persisted EvalRun.
    await db.commit()

    if cancelled_ids:
        pub_client = aioredis.Redis.from_url(settings.redis_url.get_secret_value())
        try:
            for cid in cancelled_ids:
                await publish_run_event(
                    pub_client,
                    cid,
                    "cancelled",
                    {
                        "verdict": "CANCELLED",
                        "supersededByRunId": str(new_run.id),
                    },
                )
        finally:
            await pub_client.aclose()

    try:
        await enqueue_run(str(new_run.id))
    except Exception as exc:
        err_detail = redact_secrets(str(exc).strip()) or type(exc).__name__
        new_run.verdict = "FAIL"
        new_run.completed_at = datetime.now(UTC)
        new_run.rule_violations = [f"Queue dispatch failed: {err_detail}"]
        await db.commit()
        raise APIError(
            503,
            "DEPENDENCY_UNAVAILABLE",
            "Queue dispatch failed: Redis unavailable.",
        ) from exc

    baseline_id = run_id_or_slug(baseline_run) if baseline_run is not None else None
    return TriggerEvalRunResponse(run=run_to_dto(new_run, baseline_identifier=baseline_id))


def _sse_frame(event: str, data: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/{run_id}/stream")
async def stream_run_progress(
    run_id: str,
    request: Request,
    project: Project = Depends(require_project("runs:read")),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Unbuffered SSE progress and terminal verdict stream backed by Redis Pub/Sub."""
    try:
        parsed_uuid: uuid.UUID | None = uuid.UUID(run_id)
    except ValueError:
        parsed_uuid = None

    predicate = (
        or_(EvalRun.id == parsed_uuid, EvalRun.slug == run_id)
        if parsed_uuid is not None
        else EvalRun.slug == run_id
    )
    run = (
        await db.execute(select(EvalRun).where(and_(EvalRun.project_id == project.id, predicate)))
    ).scalar_one_or_none()
    if run is None:
        raise APIError(404, "RUN_NOT_FOUND", f"Evaluation run '{run_id}' was not found.")

    run_uuid = run.id
    initial_verdict = run.verdict
    initial_eval = run.evaluated_cases
    initial_pass = run.passed_cases
    initial_total = run.total_cases
    initial_pass_rate = float(run.pass_rate)
    initial_completed = format_completed_at(
        run.verdict, run.evaluated_cases, run.total_cases, run.completed_at
    )
    initial_superseded = str(run.superseded_by_run_id) if run.superseded_by_run_id else None
    slug_or_id = run_id_or_slug(run)
    settings = get_settings()

    # Commit and release the DB transaction (including any api_keys row lock and
    # pooled connection) BEFORE returning the long-lived StreamingResponse.
    await db.commit()

    async def event_generator() -> AsyncIterator[str]:
        if initial_verdict in ("PASS", "FAIL"):
            yield _sse_frame(
                "completed",
                {
                    "id": slug_or_id,
                    "verdict": initial_verdict,
                    "passRate": initial_pass_rate,
                    "completedAt": initial_completed,
                },
            )
            return

        if initial_verdict == "CANCELLED":
            yield _sse_frame(
                "cancelled",
                {
                    "verdict": "CANCELLED",
                    "supersededByRunId": initial_superseded,
                },
            )
            return

        yield _sse_frame(
            "progress",
            {
                "evaluatedCases": initial_eval,
                "passedCases": initial_pass,
                "totalCases": initial_total,
                "completedAt": initial_completed,
            },
        )

        redis_client = aioredis.Redis.from_url(settings.redis_url.get_secret_value())
        pubsub = redis_client.pubsub()
        channel = run_events_channel(run_uuid)
        await pubsub.subscribe(channel)
        # Re-check verdict after subscribing so terminal events emitted in the
        # SELECT -> subscribe window are never dropped.
        recheck_row = (
            await db.execute(
                select(
                    EvalRun.verdict,
                    EvalRun.pass_rate,
                    EvalRun.evaluated_cases,
                    EvalRun.total_cases,
                    EvalRun.completed_at,
                    EvalRun.superseded_by_run_id,
                ).where(EvalRun.id == run_uuid)
            )
        ).one_or_none()
        await db.commit()
        if recheck_row is not None and recheck_row[0] in ("PASS", "FAIL"):
            yield _sse_frame(
                "completed",
                {
                    "id": slug_or_id,
                    "verdict": recheck_row[0],
                    "passRate": float(recheck_row[1]),
                    "completedAt": format_completed_at(
                        recheck_row[0], recheck_row[2], recheck_row[3], recheck_row[4]
                    ),
                },
            )
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await redis_client.aclose()
            return
        if recheck_row is not None and recheck_row[0] == "CANCELLED":
            yield _sse_frame(
                "cancelled",
                {
                    "verdict": "CANCELLED",
                    "supersededByRunId": str(recheck_row[5]) if recheck_row[5] else None,
                },
            )
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await redis_client.aclose()
            return
        last_emit = asyncio.get_running_loop().time()

        try:
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg is not None and msg.get("type") == "message":
                    raw_data = msg["data"]
                    decoded = (
                        raw_data.decode("utf-8") if isinstance(raw_data, bytes) else str(raw_data)
                    )
                    parsed = json.loads(decoded)
                    ev_name = str(parsed.get("event", "progress"))
                    ev_data = dict(parsed.get("data") or {})
                    yield _sse_frame(ev_name, ev_data)
                    last_emit = asyncio.get_running_loop().time()
                    if ev_name in ("completed", "cancelled"):
                        break
                elif asyncio.get_running_loop().time() - last_emit >= 15.0:
                    yield ": keepalive\n\n"
                    last_emit = asyncio.get_running_loop().time()
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await redis_client.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/{run_id}/github-sync", response_model=GitHubSyncResponse)
async def sync_run_github(
    run_id: str,
    project: Project = Depends(require_project("runs:write")),
    db: AsyncSession = Depends(get_db),
) -> GitHubSyncResponse:
    try:
        parsed_uuid: uuid.UUID | None = uuid.UUID(run_id)
    except ValueError:
        parsed_uuid = None

    predicate = (
        or_(EvalRun.id == parsed_uuid, EvalRun.slug == run_id)
        if parsed_uuid is not None
        else EvalRun.slug == run_id
    )
    run = (
        await db.execute(select(EvalRun).where(and_(EvalRun.project_id == project.id, predicate)))
    ).scalar_one_or_none()
    if run is None:
        raise APIError(404, "RUN_NOT_FOUND", f"Evaluation run '{run_id}' was not found.")

    policy = (
        await db.execute(select(GatePolicy).where(GatePolicy.project_id == project.id))
    ).scalar_one_or_none()
    if policy is None:
        raise APIError(404, "POLICY_NOT_FOUND", "Gate policy has not been configured for project.")

    suite_name, baseline_run = await fetch_suite_name_and_baseline(db, run)
    redis_client = aioredis.Redis.from_url(get_settings().redis_url.get_secret_value())
    try:
        try:
            sync_res = await sync_run_to_github(
                db,
                run=run,
                project=project,
                policy=policy,
                suite_name=suite_name,
                baseline_run=baseline_run,
                redis_client=redis_client,
            )
        except Exception as exc:
            run.github_sync_status = "failed"
            run.github_sync_payload = {
                "error": redact_secrets(str(exc)),
                "commentId": run.github_comment_id,
            }
            await db.commit()
            raise APIError(
                502,
                "UPSTREAM_ERROR",
                f"GitHub sync failed: {redact_secrets(str(exc))}",
            ) from exc
    finally:
        await redis_client.aclose()

    return GitHubSyncResponse(
        status=sync_res.status,
        comment_id=sync_res.comment_id,
        check_state=sync_res.check_state,
        context=sync_res.context,
        markdown=sync_res.markdown,
        target_url=sync_res.target_url,
    )
