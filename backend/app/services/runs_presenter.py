from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import inspect as sa_inspect

from app.core.redaction import sanitize_provider_error
from app.models.eval import EvalResult, EvalRun
from app.models.suite import TestCase
from app.schemas.run import (
    CaseComparisonDTO,
    CaseOutcomeTickDTO,
    EvalRunDTO,
    SchemaValidationErrorDTO,
    SideResultDTO,
    TopRegressionItemDTO,
)


def format_completed_at(
    verdict: str,
    evaluated_cases: int,
    total_cases: int,
    completed_at: datetime | None,
    now: datetime | None = None,
) -> str:
    """Format run timing for EvalRun.completedAt matching RunsExplorer UI expectations."""
    if verdict == "RUNNING":
        return f"Running · {evaluated_cases}/{total_cases}"
    if verdict == "CANCELLED":
        return "Cancelled"
    if completed_at is None:
        return "—"

    ref = now or datetime.now(UTC)
    comp = completed_at if completed_at.tzinfo else completed_at.replace(tzinfo=UTC)
    delta_sec = max(0, int((ref - comp).total_seconds()))
    if delta_sec < 60:
        return "just now"
    minutes = delta_sec // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


def run_id_or_slug(run: EvalRun) -> str:
    return run.slug if run.slug else str(run.id)


_LEGACY_PROVIDER_ERROR_PREFIX = "Provider failed after retries: "


def extract_provider_error(res: EvalResult) -> str | None:
    """Return bounded, redacted provider error for current and pre-migration failed rows."""
    if res.provider_error:
        return sanitize_provider_error(res.provider_error)
    rationale = res.judge_rationale or ""
    if rationale.startswith(_LEGACY_PROVIDER_ERROR_PREFIX):
        suffix = rationale[len(_LEGACY_PROVIDER_ERROR_PREFIX) :].strip()
        if suffix:
            return sanitize_provider_error(suffix)
    return None


def run_to_dto(
    run: EvalRun,
    baseline_identifier: str | None = None,
    superseded_identifier: str | None = None,
    provider_error_count: int = 0,
) -> EvalRunDTO:
    unloaded = sa_inspect(run).unloaded

    base_id = baseline_identifier
    if base_id is None and run.baseline_run_id is not None:
        if "baseline_run" not in unloaded and run.baseline_run is not None:
            base_id = run_id_or_slug(run.baseline_run)
        else:
            base_id = str(run.baseline_run_id)

    sup_id = superseded_identifier
    if sup_id is None and run.superseded_by_run_id is not None:
        if "superseded_by_run" not in unloaded and run.superseded_by_run is not None:
            sup_id = run_id_or_slug(run.superseded_by_run)
        else:
            sup_id = str(run.superseded_by_run_id)

    return EvalRunDTO(
        id=run_id_or_slug(run),
        label=run.label,
        pr_number=run.pr_number,
        title=run.title,
        branch=run.branch,
        commit_sha=run.commit_sha,
        author=run.author,
        baseline_run_id=base_id,
        baseline_branch=run.baseline_branch,
        baseline_sha=run.baseline_sha,
        provider=run.provider,
        model=run.model,
        chunking=run.chunking,
        suite_version=run.suite_version,
        total_cases=run.total_cases,
        passed_cases=run.passed_cases,
        regressed_count=run.regressed_count,
        critical_regressed_count=int(getattr(run, "critical_regressed_count", 0) or 0),
        improved_count=run.improved_count,
        pass_rate=float(run.pass_rate),
        pass_rate_delta=float(run.pass_rate_delta) if run.pass_rate_delta is not None else None,
        p95_latency_ms=run.p95_latency_ms,
        p95_latency_delta_ms=run.p95_latency_delta_ms,
        cost_usd=float(run.cost_usd),
        cost_delta_usd=float(run.cost_delta_usd) if run.cost_delta_usd is not None else None,
        cost_delta_pct=float(run.cost_delta_pct) if run.cost_delta_pct is not None else None,
        avg_judge_score=float(run.avg_judge_score),
        schema_errors=run.schema_errors,
        provider_error_count=provider_error_count,
        ungrounded_citation_count=run.ungrounded_citation_count,
        verdict=run.verdict,  # type: ignore[arg-type]
        superseded_by_run_id=sup_id,
        github_sync_status=run.github_sync_status,
        rule_violations=list(run.rule_violations or []),
        completed_at=format_completed_at(
            run.verdict,
            run.evaluated_cases,
            run.total_cases,
            run.completed_at,
        ),
        completed_at_iso=run.completed_at,
        duration_sec=run.duration_sec,
    )


def result_to_side_dto(res: EvalResult) -> SideResultDTO:
    schema_errs = [
        SchemaValidationErrorDTO(
            path=str(err.get("path", "$")),
            expected=str(err.get("expected", "")),
            actual=str(err.get("actual", "")),
            message=str(err.get("message", "")),
        )
        for err in (res.schema_errors or [])
    ]
    return SideResultDTO(
        verdict=res.verdict,  # type: ignore[arg-type]
        model=res.model,
        chunking=res.chunking,
        latency_ms=res.latency_ms,
        cost_usd=float(res.cost_usd),
        judge_score=float(res.judge_score),
        judge_source=(
            "llm" if getattr(res, "judge_source", "heuristic") == "llm" else "heuristic"
        ),
        judge_rationale=res.judge_rationale,
        schema_valid=res.schema_valid,
        schema_errors=schema_errs,
        provider_error=extract_provider_error(res),
        output=res.output,
        retrieved_chunks=res.retrieved_chunks,
        prompt_tokens=res.prompt_tokens,
    )


def build_outcome_track(
    test_cases: list[TestCase],
    results_by_case_id: dict[object, EvalResult],
    total_cases: int,
) -> list[CaseOutcomeTickDTO]:
    """Build exact totalCases outcome barcode ticks, padding remaining cases as PENDING."""
    ticks: list[CaseOutcomeTickDTO] = []
    for tc in test_cases[:total_cases]:
        res = results_by_case_id.get(tc.id)
        if res is None:
            ticks.append(
                CaseOutcomeTickDTO(
                    case_id=tc.case_key,
                    title=tc.title,
                    status="PENDING",
                )
            )
        else:
            ticks.append(
                CaseOutcomeTickDTO(
                    case_id=tc.case_key,
                    title=tc.title,
                    status=res.diff_status,  # type: ignore[arg-type]
                    latency_ms=res.latency_ms,
                    judge_score=float(res.judge_score),
                )
            )
    return ticks


def _short_failure_reason(res: EvalResult) -> str:
    prov_err = extract_provider_error(res)
    if prov_err:
        # Split only on sentence boundary (". ") so IPs/versions like 127.0.0.1 or v1.0 stay intact.
        first_part = re.split(r"\.\s+", prov_err, maxsplit=1)[0].strip().rstrip(".")
        short = f"{first_part[:23]}…" if len(first_part) > 24 else first_part
        return f"Provider: {short}"
    if res.schema_errors:
        path = str(res.schema_errors[0].get("path", "$"))
        clean = path.removeprefix("$.")
        short_key = clean.split(".")[-1] if clean else "$"
        return f"Schema: {short_key}"
    if not res.citation_grounded:
        return "Ungrounded context"
    first_sentence = res.judge_rationale.split(".")[0].strip()
    return f"{first_sentence[:23]}…" if len(first_sentence) > 26 else first_sentence


def build_top_regressions(
    results: list[EvalResult],
    baseline_latencies_by_id: dict[object, int],
    limit: int = 3,
) -> list[TopRegressionItemDTO]:
    failing = [r for r in results if r.diff_status == "REGRESSED" or r.verdict == "FAIL"]
    failing.sort(key=lambda r: (0 if r.diff_status == "REGRESSED" else 1, r.case_key))

    items: list[TopRegressionItemDTO] = []
    for res in failing[:limit]:
        base_lat = (
            baseline_latencies_by_id.get(res.baseline_result_id)
            if res.baseline_result_id is not None
            else None
        )
        lat_delta = (res.latency_ms - base_lat) if base_lat is not None else None
        items.append(
            TopRegressionItemDTO(
                case_id=res.case_key,
                reason=_short_failure_reason(res),
                latency_delta_ms=lat_delta,
                diff_status=res.diff_status,  # type: ignore[arg-type]
            )
        )
    return items


def build_comparisons(
    test_cases: list[TestCase],
    results_by_case_id: dict[object, EvalResult],
    baseline_results_by_id: dict[object, EvalResult],
) -> list[CaseComparisonDTO]:
    comparisons: list[CaseComparisonDTO] = []
    for tc in test_cases:
        cand = results_by_case_id.get(tc.id)
        if cand is None:
            continue
        base_row = (
            baseline_results_by_id.get(cand.baseline_result_id)
            if cand.baseline_result_id is not None
            else None
        )
        expected_summary = " · ".join(tc.expected_facts)
        comparisons.append(
            CaseComparisonDTO(
                case_id=tc.case_key,
                title=tc.title,
                category=tc.category,  # type: ignore[arg-type]
                weight=tc.weight,  # type: ignore[arg-type]
                diff_status=cand.diff_status,  # type: ignore[arg-type]
                prompt=tc.question,
                expected_summary=expected_summary,
                baseline=result_to_side_dto(base_row) if base_row is not None else None,
                candidate=result_to_side_dto(cand),
            )
        )
    return comparisons
