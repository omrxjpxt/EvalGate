from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import redis.asyncio as aioredis
import structlog
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.redaction import redact_secrets, sanitize_provider_error
from app.db.session import AsyncSessionLocal
from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import TestCase
from app.providers import ProviderAdapter, ProviderError, RetryableProviderError, get_provider
from app.services.diff_engine import classify_case_diff, evaluate_run_verdict
from app.services.github_reporter import fetch_suite_name_and_baseline, sync_run_to_github
from app.services.graders import grade_case
from app.services.runs_presenter import format_completed_at, run_id_or_slug

logger = structlog.get_logger(__name__)

DEFAULT_RETRY_DELAYS: tuple[float, ...] = (0.5, 2.0, 5.0)
MAX_CASE_TRIES = 4
MAX_TIMEOUT_TRIES = 2
MAX_CASE_RETRY_BUDGET_SEC = 55.0
MAX_RETRY_WAIT_SEC = 30.0
_GEMINI_PACING_LOCK_KEY = "evalgate:throttle:gemini"
_RELEASE_PACING_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""
_LOCAL_GEMINI_LOCK = asyncio.Lock()


def run_events_channel(run_id: uuid.UUID | str) -> str:
    return f"evalgate:run:{run_id}:events"


async def publish_run_event(
    redis_client: aioredis.Redis | None,
    run_id: uuid.UUID | str,
    event_name: str,
    data: dict[str, Any],
) -> None:
    if redis_client is None:
        return
    try:
        payload = json.dumps({"event": event_name, "data": data})
        await redis_client.publish(run_events_channel(run_id), payload)
    except Exception as exc:
        logger.warning(
            "redis_publish_failed",
            run_id=str(run_id),
            error=redact_secrets(str(exc)),
        )


@asynccontextmanager
async def _gemini_pacing_slot(redis_client: aioredis.Redis | None) -> AsyncIterator[None]:
    """Serialize Gemini requests worker-wide (and cross-worker via Redis) to avoid RPM bursts."""
    if redis_client is None:
        async with _LOCAL_GEMINI_LOCK:
            yield
        return

    token = uuid.uuid4().hex
    acquired = False
    deadline = asyncio.get_running_loop().time() + 60.0
    try:
        while asyncio.get_running_loop().time() < deadline:
            try:
                if await redis_client.set(_GEMINI_PACING_LOCK_KEY, token, nx=True, ex=60):
                    acquired = True
                    break
            except Exception:
                # Fall back to process-local serialization if Redis is transiently unreachable.
                async with _LOCAL_GEMINI_LOCK:
                    yield
                return
            await asyncio.sleep(0.1)
        if not acquired:
            async with _LOCAL_GEMINI_LOCK:
                yield
            return
        yield
    finally:
        if acquired:
            try:
                await redis_client.eval(  # type: ignore[misc]
                    _RELEASE_PACING_LUA, 1, _GEMINI_PACING_LOCK_KEY, token
                )
            except Exception:
                pass


async def _is_run_cancelled(
    session_factory: async_sessionmaker[AsyncSession],
    run_uuid: uuid.UUID,
) -> bool:
    async with session_factory() as check_session:
        verdict = (
            await check_session.execute(select(EvalRun.verdict).where(EvalRun.id == run_uuid))
        ).scalar_one_or_none()
        return verdict is None or verdict == "CANCELLED"


async def _execute_with_per_case_retries(
    provider: ProviderAdapter,
    *,
    tc: TestCase,
    run: EvalRun,
    retry_delays: tuple[float, ...],
    redis_client: aioredis.Redis | None,
) -> tuple[bool, Any, str | None]:
    last_err: str | None = None
    retry_start = time.monotonic()
    for attempt in range(MAX_CASE_TRIES):
        try:
            if run.provider == "gemini":
                async with _gemini_pacing_slot(redis_client):
                    result = await provider.generate(
                        case_key=tc.case_key,
                        title=tc.title,
                        category=tc.category,
                        question=tc.question,
                        context_hint=tc.context_hint,
                        expected_facts=list(tc.expected_facts or []),
                        contract_type=tc.contract_type,
                        json_schema=tc.json_schema,
                        model=run.model,
                        chunking=run.chunking,
                        branch=run.branch,
                        commit_sha=run.commit_sha,
                        target_url=run.target_url,
                    )
            else:
                result = await provider.generate(
                    case_key=tc.case_key,
                    title=tc.title,
                    category=tc.category,
                    question=tc.question,
                    context_hint=tc.context_hint,
                    expected_facts=list(tc.expected_facts or []),
                    contract_type=tc.contract_type,
                    json_schema=tc.json_schema,
                    model=run.model,
                    chunking=run.chunking,
                    branch=run.branch,
                    commit_sha=run.commit_sha,
                    target_url=run.target_url,
                )
            return True, result, None
        except RetryableProviderError as exc:
            last_err = redact_secrets(str(exc))
            is_timeout = isinstance(exc.__cause__, httpx.TimeoutException)
            max_attempts = MAX_TIMEOUT_TRIES if is_timeout else MAX_CASE_TRIES
            if attempt + 1 >= max_attempts:
                break
            if (time.monotonic() - retry_start) >= MAX_CASE_RETRY_BUDGET_SEC:
                break
            if exc.retry_after_sec is not None:
                bounded_wait = min(MAX_RETRY_WAIT_SEC, max(0.0, exc.retry_after_sec))
                jitter = 0.25 * random.random() if bounded_wait > 0 else 0.0
                await asyncio.sleep(bounded_wait + jitter)
            else:
                base_delay = retry_delays[min(attempt, len(retry_delays) - 1)]
                jitter = base_delay * (0.2 * random.random()) if base_delay > 0 else 0.0
                await asyncio.sleep(base_delay + jitter)
        except ProviderError as exc:
            return False, None, redact_secrets(str(exc))
    return False, None, last_err or "Provider exhausted retry budget"


async def _sync_run_github_isolated(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    run_uuid: uuid.UUID,
    redis_client: aioredis.Redis | None,
    github_client: httpx.AsyncClient | None,
) -> None:
    """Run GitHub PR sync in its own transaction so failures never roll back finalized verdicts."""
    try:
        async with session_factory() as gh_session:
            run = (
                await gh_session.execute(select(EvalRun).where(EvalRun.id == run_uuid))
            ).scalar_one_or_none()
            if run is None or run.pr_number is None:
                return
            project = (
                await gh_session.execute(select(Project).where(Project.id == run.project_id))
            ).scalar_one()
            policy = (
                await gh_session.execute(
                    select(GatePolicy).where(GatePolicy.project_id == run.project_id)
                )
            ).scalar_one()
            suite_name, baseline_run = await fetch_suite_name_and_baseline(gh_session, run)
            try:
                await sync_run_to_github(
                    gh_session,
                    run=run,
                    project=project,
                    policy=policy,
                    suite_name=suite_name,
                    baseline_run=baseline_run,
                    redis_client=redis_client,
                    http_client=github_client,
                )
            except Exception as exc:
                run.github_sync_status = "failed"
                run.github_sync_payload = {
                    "error": redact_secrets(str(exc)),
                    "commentId": run.github_comment_id,
                }
                logger.error(
                    "github_sync_isolated_failed",
                    run_id=str(run_uuid),
                    error=redact_secrets(str(exc)),
                )
            await gh_session.commit()
    except Exception as exc:
        logger.error(
            "github_sync_session_error",
            run_id=str(run_uuid),
            error=redact_secrets(str(exc)),
        )


async def run_evaluation(ctx: dict[str, Any], run_id: str) -> str:
    """Execute evaluation cases with bounded concurrency, idempotent resume, and cancellation."""
    run_uuid = uuid.UUID(run_id)
    session_factory: async_sessionmaker[AsyncSession] = ctx.get(
        "session_factory", AsyncSessionLocal
    )
    settings = get_settings()
    redis_client: aioredis.Redis | None = ctx.get("redis")
    owns_redis = False
    if redis_client is None:
        redis_client = aioredis.Redis.from_url(settings.redis_url.get_secret_value())
        owns_redis = True

    provider_override: ProviderAdapter | None = ctx.get("provider")
    github_client: httpx.AsyncClient | None = ctx.get("github_client")
    retry_delays: tuple[float, ...] = tuple(ctx.get("retry_delays", DEFAULT_RETRY_DELAYS))

    try:
        async with session_factory() as session:
            run = (
                await session.execute(select(EvalRun).where(EvalRun.id == run_uuid))
            ).scalar_one_or_none()
            if run is None or run.verdict == "CANCELLED":
                return "cancelled"

            policy = (
                await session.execute(
                    select(GatePolicy).where(GatePolicy.project_id == run.project_id)
                )
            ).scalar_one()
            test_cases = list(
                (
                    await session.execute(
                        select(TestCase)
                        .where(TestCase.dataset_version_id == run.dataset_version_id)
                        .order_by(TestCase.sort_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            existing_case_ids = set(
                (
                    await session.execute(
                        select(EvalResult.test_case_id).where(EvalResult.eval_run_id == run_uuid)
                    )
                )
                .scalars()
                .all()
            )

            baseline_results: dict[uuid.UUID, EvalResult] = {}
            if run.baseline_run_id is not None:
                base_rows = list(
                    (
                        await session.execute(
                            select(EvalResult).where(EvalResult.eval_run_id == run.baseline_run_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                baseline_results = {r.test_case_id: r for r in base_rows}

            provider = provider_override or get_provider(run.provider)
            run_snapshot = run

        pending_cases = [tc for tc in test_cases if tc.id not in existing_case_ids]
        concurrency = 1 if run_snapshot.provider == "gemini" else max(1, settings.case_concurrency)
        semaphore = asyncio.Semaphore(concurrency)
        db_lock = asyncio.Lock()

        async def _run_case(tc: TestCase) -> None:
            async with semaphore:
                if await _is_run_cancelled(session_factory, run_uuid):
                    return

                base_res = baseline_results.get(tc.id)
                base_verdict = base_res.verdict if base_res is not None else None
                case_start = time.monotonic()

                try:
                    ok, prov_res, err_msg = await _execute_with_per_case_retries(
                        provider,
                        tc=tc,
                        run=run_snapshot,
                        retry_delays=retry_delays,
                        redis_client=redis_client,
                    )
                    if await _is_run_cancelled(session_factory, run_uuid):
                        return

                    if ok and prov_res is not None:
                        outcome = await grade_case(
                            case_key=tc.case_key,
                            question=tc.question,
                            context_hint=tc.context_hint,
                            expected_facts=list(tc.expected_facts or []),
                            contract_type=tc.contract_type,
                            json_schema=tc.json_schema,
                            rubric=tc.rubric,
                            output=prov_res.output,
                            provider_name=run_snapshot.provider,
                            strict_json_schema=policy.strict_json_schema,
                            require_grounded_citations=policy.require_grounded_citations,
                            gemini_pacing_ctx=lambda: _gemini_pacing_slot(redis_client),
                        )
                        diff_status = classify_case_diff(base_verdict, outcome.verdict)
                        values: dict[str, Any] = {
                            "eval_run_id": run_uuid,
                            "test_case_id": tc.id,
                            "case_key": tc.case_key,
                            "baseline_result_id": base_res.id if base_res is not None else None,
                            "diff_status": diff_status,
                            "verdict": outcome.verdict,
                            "model": run_snapshot.model,
                            "chunking": run_snapshot.chunking,
                            "latency_ms": prov_res.latency_ms,
                            "cost_usd": prov_res.cost_usd,
                            "judge_score": outcome.judge_score,
                            "judge_source": outcome.judge_source,
                            "judge_rationale": outcome.judge_rationale,
                            "schema_valid": outcome.schema_valid,
                            "schema_errors": outcome.schema_errors,
                            "provider_error": None,
                            "citation_grounded": outcome.citation_grounded,
                            "output": outcome.output,
                            "retrieved_chunks": prov_res.retrieved_chunks,
                            "prompt_tokens": prov_res.prompt_tokens,
                            "completion_tokens": prov_res.completion_tokens,
                        }
                        tick_latency = prov_res.latency_ms
                        tick_score = outcome.judge_score
                        tick_status = diff_status
                    else:
                        elapsed_ms = max(1, int((time.monotonic() - case_start) * 1000))
                        diff_status = classify_case_diff(base_verdict, "FAIL")
                        safe_err = sanitize_provider_error(
                            err_msg or "Provider failed after retries"
                        )
                        values = {
                            "eval_run_id": run_uuid,
                            "test_case_id": tc.id,
                            "case_key": tc.case_key,
                            "baseline_result_id": base_res.id if base_res is not None else None,
                            "diff_status": diff_status,
                            "verdict": "FAIL",
                            "model": run_snapshot.model,
                            "chunking": run_snapshot.chunking,
                            "latency_ms": elapsed_ms,
                            "cost_usd": 0.0,
                            "judge_score": 1.0,
                            "judge_source": "heuristic",
                            "judge_rationale": f"Provider failed after retries: {safe_err}",
                            "schema_valid": True,
                            "schema_errors": [],
                            "provider_error": safe_err,
                            "citation_grounded": True,
                            "output": "",
                            "retrieved_chunks": 0,
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                        }
                        tick_latency = elapsed_ms
                        tick_score = 1.0
                        tick_status = diff_status
                except Exception as exc:
                    elapsed_ms = max(1, int((time.monotonic() - case_start) * 1000))
                    diff_status = classify_case_diff(base_verdict, "FAIL")
                    safe_err = sanitize_provider_error(
                        f"Case execution error ({type(exc).__name__}): {exc}"
                    )
                    logger.exception(
                        "eval_case_unexpected_error",
                        run_id=str(run_uuid),
                        case_key=tc.case_key,
                        error=safe_err,
                    )
                    values = {
                        "eval_run_id": run_uuid,
                        "test_case_id": tc.id,
                        "case_key": tc.case_key,
                        "baseline_result_id": base_res.id if base_res is not None else None,
                        "diff_status": diff_status,
                        "verdict": "FAIL",
                        "model": run_snapshot.model,
                        "chunking": run_snapshot.chunking,
                        "latency_ms": elapsed_ms,
                        "cost_usd": 0.0,
                        "judge_score": 1.0,
                        "judge_source": "heuristic",
                        "judge_rationale": f"Provider failed after retries: {safe_err}",
                        "schema_valid": True,
                        "schema_errors": [],
                        "provider_error": safe_err,
                        "citation_grounded": True,
                        "output": "",
                        "retrieved_chunks": 0,
                        "prompt_tokens": 0,
                        "completion_tokens": 0,
                    }
                    tick_latency = elapsed_ms
                    tick_score = 1.0
                    tick_status = diff_status

                async with db_lock:
                    async with session_factory() as w_session:
                        stmt = (
                            pg_insert(EvalResult)
                            .values(**values)
                            .on_conflict_do_nothing(index_elements=["eval_run_id", "test_case_id"])
                        )
                        insert_res = await w_session.execute(stmt)
                        inserted = bool(getattr(insert_res, "rowcount", 0))

                        counts_row = (
                            await w_session.execute(
                                select(
                                    func.count(EvalResult.id),
                                    func.coalesce(
                                        func.sum(case((EvalResult.verdict == "PASS", 1), else_=0)),
                                        0,
                                    ),
                                ).where(EvalResult.eval_run_id == run_uuid)
                            )
                        ).one()
                        run_row = (
                            await w_session.execute(
                                select(EvalRun).where(EvalRun.id == run_uuid).with_for_update()
                            )
                        ).scalar_one()
                        if run_row.verdict == "CANCELLED":
                            await w_session.rollback()
                            return

                        eval_cnt = int(counts_row[0] or 0)
                        pass_cnt = int(counts_row[1] or 0)
                        run_row.evaluated_cases = eval_cnt
                        run_row.passed_cases = pass_cnt
                        run_row.pass_rate = (
                            round((pass_cnt / eval_cnt) * 100.0, 1) if eval_cnt > 0 else 0.0
                        )
                        run_row.last_heartbeat_at = datetime.now(UTC)
                        await w_session.commit()

                    if inserted:
                        await publish_run_event(
                            redis_client,
                            run_uuid,
                            "progress",
                            {
                                "evaluatedCases": eval_cnt,
                                "passedCases": pass_cnt,
                                "totalCases": run_snapshot.total_cases,
                                "completedAt": format_completed_at(
                                    "RUNNING", eval_cnt, run_snapshot.total_cases, None
                                ),
                                "latestTick": {
                                    "caseId": tc.case_key,
                                    "title": tc.title,
                                    "status": tick_status,
                                    "latencyMs": tick_latency,
                                    "judgeScore": tick_score,
                                },
                            },
                        )

        await asyncio.gather(*(_run_case(tc) for tc in pending_cases))

        should_sync_github = False
        final_verdict = "cancelled"
        final_slug_or_id = run_id
        final_pass_rate = 0.0
        superseded_by: str | None = None

        async with session_factory() as f_session:
            run = (
                await f_session.execute(
                    select(EvalRun).where(EvalRun.id == run_uuid).with_for_update()
                )
            ).scalar_one_or_none()
            if run is None or run.verdict != "RUNNING":
                if run is not None and run.verdict == "CANCELLED":
                    superseded_by = (
                        str(run.superseded_by_run_id) if run.superseded_by_run_id else None
                    )
                    await publish_run_event(
                        redis_client,
                        run_uuid,
                        "cancelled",
                        {
                            "verdict": "CANCELLED",
                            "supersededByRunId": superseded_by,
                        },
                    )
                    return "cancelled"
                return run.verdict if run is not None else "cancelled"

            results = list(
                (
                    await f_session.execute(
                        select(EvalResult).where(EvalResult.eval_run_id == run_uuid)
                    )
                )
                .scalars()
                .all()
            )
            policy = (
                await f_session.execute(
                    select(GatePolicy).where(GatePolicy.project_id == run.project_id)
                )
            ).scalar_one()
            tc_map = {tc.id: tc for tc in test_cases}
            _suite_name, baseline_run = await fetch_suite_name_and_baseline(f_session, run)

            summary = evaluate_run_verdict(
                results=results,
                total_cases=run.total_cases,
                test_cases_by_id=tc_map,
                policy=policy,
                baseline_run=baseline_run,
            )

            now = datetime.now(UTC)
            started = (
                run.started_at
                if run.started_at.tzinfo is not None
                else run.started_at.replace(tzinfo=UTC)
            )
            run.evaluated_cases = summary.evaluated_cases
            run.passed_cases = summary.passed_cases
            run.regressed_count = summary.regressed_count
            run.critical_regressed_count = summary.critical_regressed_count
            run.improved_count = summary.improved_count
            run.pass_rate = summary.pass_rate
            run.pass_rate_delta = summary.pass_rate_delta
            run.p95_latency_ms = summary.p95_latency_ms
            run.p95_latency_delta_ms = summary.p95_latency_delta_ms
            run.cost_usd = summary.cost_usd
            run.cost_delta_usd = summary.cost_delta_usd
            run.cost_delta_pct = summary.cost_delta_pct
            run.avg_judge_score = summary.avg_judge_score
            run.schema_errors = summary.schema_errors
            run.ungrounded_citation_count = summary.ungrounded_citation_count
            run.verdict = summary.verdict
            run.rule_violations = summary.rule_violations
            run.completed_at = now
            run.last_heartbeat_at = now
            run.duration_sec = max(1, int((now - started).total_seconds()))

            final_verdict = summary.verdict
            final_slug_or_id = run_id_or_slug(run)
            final_pass_rate = float(run.pass_rate)
            should_sync_github = run.pr_number is not None

            # Commit finalized verdict BEFORE emitting SSE or calling GitHub.
            await f_session.commit()

        await publish_run_event(
            redis_client,
            run_uuid,
            "completed",
            {
                "id": final_slug_or_id,
                "verdict": final_verdict,
                "passRate": final_pass_rate,
                "completedAt": "just now",
            },
        )

        if should_sync_github:
            await _sync_run_github_isolated(
                session_factory,
                run_uuid=run_uuid,
                redis_client=redis_client,
                github_client=github_client,
            )

        return final_verdict
    finally:
        if owns_redis and redis_client is not None:
            await redis_client.aclose()


async def reap_stale_runs(ctx: dict[str, Any]) -> int:
    """Cron job failing RUNNING jobs whose heartbeat expired (crashed/OOMKilled worker)."""
    session_factory: async_sessionmaker[AsyncSession] = ctx.get(
        "session_factory", AsyncSessionLocal
    )
    stale_minutes = int(ctx.get("stale_minutes", 5))
    cutoff = datetime.now(UTC) - timedelta(minutes=stale_minutes)
    redis_client: aioredis.Redis | None = ctx.get("redis")
    owns_redis = False
    if redis_client is None:
        settings = get_settings()
        redis_client = aioredis.Redis.from_url(settings.redis_url.get_secret_value())
        owns_redis = True
    github_client: httpx.AsyncClient | None = ctx.get("github_client")

    reaped_items: list[tuple[uuid.UUID, str, bool]] = []
    try:
        async with session_factory() as session:
            stale_runs = list(
                (
                    await session.execute(
                        select(EvalRun)
                        .where(
                            EvalRun.verdict == "RUNNING",
                            EvalRun.last_heartbeat_at < cutoff,
                            EvalRun.slug.is_distinct_from("run-canary-43"),
                        )
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            now = datetime.now(UTC)
            for run in stale_runs:
                started = (
                    run.started_at
                    if run.started_at.tzinfo is not None
                    else run.started_at.replace(tzinfo=UTC)
                )
                run.verdict = "FAIL"
                run.completed_at = now
                run.duration_sec = max(1, int((now - started).total_seconds()))
                violations = list(run.rule_violations or [])
                msg = "Worker heartbeat expired after unexpected crash/timeout"
                if msg not in violations:
                    violations.append(msg)
                run.rule_violations = violations
                reaped_items.append((run.id, run_id_or_slug(run), run.pr_number is not None))

            if reaped_items:
                await session.commit()

        # Publish SSE and run GitHub sync strictly after committing reaped verdicts.
        for run_uuid, slug_or_id, has_pr in reaped_items:
            await publish_run_event(
                redis_client,
                run_uuid,
                "completed",
                {
                    "id": slug_or_id,
                    "verdict": "FAIL",
                    "completedAt": "just now",
                },
            )
            if has_pr:
                await _sync_run_github_isolated(
                    session_factory,
                    run_uuid=run_uuid,
                    redis_client=redis_client,
                    github_client=github_client,
                )

        return len(reaped_items)
    finally:
        if owns_redis and redis_client is not None:
            await redis_client.aclose()
