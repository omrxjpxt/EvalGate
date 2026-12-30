from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.eval import EvalResult, EvalRun
from app.models.project import GatePolicy
from app.models.suite import TestCase

_MAX_COST_DELTA_PCT = 99999.99


def _clamp_cost_delta_pct(value: float) -> float:
    return max(-_MAX_COST_DELTA_PCT, min(_MAX_COST_DELTA_PCT, round(value, 2)))


@dataclass(frozen=True)
class RunAggregates:
    evaluated_cases: int
    passed_cases: int
    regressed_count: int
    critical_regressed_count: int
    improved_count: int
    pass_rate: float
    pass_rate_delta: float | None
    p95_latency_ms: int
    p95_latency_delta_ms: int | None
    cost_usd: float
    cost_delta_usd: float | None
    cost_delta_pct: float | None
    avg_judge_score: float
    schema_errors: int
    ungrounded_citation_count: int
    verdict: Literal["PASS", "FAIL"]
    rule_violations: list[str]


async def resolve_baseline_run(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    protected_branch: str,
    dataset_version_id: uuid.UUID,
    provider: str | None = None,
    exclude_run_id: uuid.UUID | None = None,
) -> EvalRun | None:
    """Resolve baseline strictly to latest PASS run matching dataset version and provider class."""
    stmt = select(EvalRun).where(
        EvalRun.project_id == project_id,
        EvalRun.branch == protected_branch,
        EvalRun.verdict == "PASS",
        EvalRun.dataset_version_id == dataset_version_id,
    )
    if provider is not None and provider != "mock-deterministic":
        stmt = stmt.where(EvalRun.provider != "mock-deterministic")
    if exclude_run_id is not None:
        stmt = stmt.where(EvalRun.id != exclude_run_id)

    stmt = stmt.order_by(
        EvalRun.completed_at.desc().nulls_last(),
        EvalRun.created_at.desc(),
    ).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


def classify_case_diff(
    baseline_verdict: str | None,
    candidate_verdict: str,
) -> Literal["REGRESSED", "IMPROVED", "PASS", "FAIL"]:
    if baseline_verdict == "PASS" and candidate_verdict == "FAIL":
        return "REGRESSED"
    if baseline_verdict == "FAIL" and candidate_verdict == "PASS":
        return "IMPROVED"
    return "PASS" if candidate_verdict == "PASS" else "FAIL"


def compute_nearest_rank_p95(latencies: list[int]) -> int:
    if not latencies:
        return 0
    ordered = sorted(latencies)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return int(ordered[rank - 1])


def evaluate_run_verdict(
    *,
    results: list[EvalResult],
    total_cases: int,
    test_cases_by_id: dict[uuid.UUID, TestCase],
    policy: GatePolicy,
    baseline_run: EvalRun | None,
) -> RunAggregates:
    """Aggregate case metrics and evaluate GatePolicy rules against optional baseline."""
    evaluated = len(results)
    passed_cases = sum(1 for r in results if r.verdict == "PASS")
    regressed_count = sum(1 for r in results if r.diff_status == "REGRESSED")
    improved_count = sum(1 for r in results if r.diff_status == "IMPROVED")
    denom = max(1, total_cases)
    pass_rate = round((passed_cases / denom) * 100.0, 1)

    # Exclude provider/transport timeout durations from model p95 latency;
    # failed retry-loop elapsed times stay preserved on eval_results.latency_ms.
    model_latencies = [r.latency_ms for r in results if not r.provider_error]
    p95_latency = compute_nearest_rank_p95(model_latencies)
    total_cost = round(sum(float(r.cost_usd) for r in results), 4)
    avg_judge = (
        round(sum(float(r.judge_score) for r in results) / evaluated, 2) if evaluated else 1.0
    )
    schema_error_total = sum(len(r.schema_errors or []) for r in results)
    provider_error_total = sum(1 for r in results if r.provider_error)
    ungrounded_total = sum(
        1 for r in results if not r.citation_grounded and not r.provider_error
    )

    critical_regressions: list[str] = []
    for res in results:
        if res.diff_status == "REGRESSED" and not res.provider_error:
            tc = test_cases_by_id.get(res.test_case_id)
            if tc is not None and tc.weight == "Critical":
                critical_regressions.append(res.case_key)

    pass_rate_delta: float | None = None
    p95_latency_delta: int | None = None
    cost_delta_usd: float | None = None
    cost_delta_pct: float | None = None
    cost_from_zero = False

    if baseline_run is not None:
        base_pass = float(baseline_run.pass_rate)
        base_lat = int(baseline_run.p95_latency_ms)
        base_cost = float(baseline_run.cost_usd)
        pass_rate_delta = round(pass_rate - base_pass, 1)
        p95_latency_delta = p95_latency - base_lat
        cost_delta_usd = round(total_cost - base_cost, 4)
        if base_cost > 0:
            raw_pct = ((total_cost - base_cost) / base_cost) * 100.0
            cost_delta_pct = _clamp_cost_delta_pct(raw_pct) if math.isfinite(raw_pct) else None
        elif total_cost == 0:
            cost_delta_pct = 0.0
        else:
            cost_from_zero = True

    violations: list[str] = []
    min_pass = float(policy.min_pass_rate_pct)
    max_drop = float(policy.max_pass_drop_pct)
    min_judge = float(policy.min_avg_judge_score)
    max_cost_pct = float(policy.max_cost_increase_pct)

    if total_cases <= 0 or evaluated == 0:
        violations.append("No test cases were evaluated")
    if pass_rate < min_pass:
        delta_prefix = f"{pass_rate_delta:+.1f}%" if pass_rate_delta is not None else "bootstrap"
        violations.append(
            f"Pass rate {pass_rate:.1f}% ({delta_prefix}) below {min_pass:.1f}% policy floor"
        )
    if pass_rate_delta is not None and max(0.0, -pass_rate_delta) > max_drop:
        violations.append(
            f"Pass rate drop {-pass_rate_delta:.1f}% exceeded {max_drop:.1f}% max drop limit"
        )
    if provider_error_total > 0:
        noun = "error" if provider_error_total == 1 else "errors"
        violations.append(
            f"{provider_error_total} provider execution {noun} (endpoint or auth failure)"
        )
    if policy.strict_json_schema and schema_error_total > 0:
        noun = "error" if schema_error_total == 1 else "errors"
        violations.append(
            f"{schema_error_total} JSON schema {noun} (strict schema validation enabled)"
        )
    if p95_latency > policy.p95_latency_ceiling_ms:
        delta_ms = f" ({p95_latency_delta:+d}ms)" if p95_latency_delta is not None else ""
        ceiling_ms = policy.p95_latency_ceiling_ms
        violations.append(
            f"p95 latency {p95_latency:,}ms exceeded {ceiling_ms:,}ms ceiling{delta_ms}"
        )
    if cost_from_zero:
        violations.append(
            f"Cost increased from $0.0000 baseline to ${total_cost:.4f} "
            f"(exceeds +{max_cost_pct:.1f}% ceiling)"
        )
    elif cost_delta_pct is not None and cost_delta_pct > max_cost_pct:
        violations.append(
            f"Cost delta +{cost_delta_pct:.1f}% exceeded +{max_cost_pct:.1f}% ceiling"
        )
    if avg_judge < min_judge:
        violations.append(f"Avg judge score {avg_judge:.2f} below {min_judge:.2f} minimum")
    if policy.require_grounded_citations and ungrounded_total > 0:
        violations.append(
            f"{ungrounded_total} ungrounded citation(s) detected against repository paths"
        )
    if policy.block_on_critical_regression and critical_regressions:
        joined = ", ".join(sorted(critical_regressions)[:4])
        base_branch = baseline_run.branch if baseline_run else "baseline"
        violations.append(
            f"{len(critical_regressions)} critical regressions on {base_branch} baseline ({joined})"
        )

    verdict: Literal["PASS", "FAIL"] = "FAIL" if violations else "PASS"

    return RunAggregates(
        evaluated_cases=evaluated,
        passed_cases=passed_cases,
        regressed_count=regressed_count,
        critical_regressed_count=len(critical_regressions),
        improved_count=improved_count,
        pass_rate=pass_rate,
        pass_rate_delta=pass_rate_delta,
        p95_latency_ms=p95_latency,
        p95_latency_delta_ms=p95_latency_delta,
        cost_usd=total_cost,
        cost_delta_usd=cost_delta_usd,
        cost_delta_pct=cost_delta_pct,
        avg_judge_score=avg_judge,
        schema_errors=schema_error_total,
        ungrounded_citation_count=ungrounded_total,
        verdict=verdict,
        rule_violations=violations,
    )
