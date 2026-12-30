from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import (
    OPERATOR_SCOPES,
    PROJECT_SCOPES,
    compute_key_hash,
    generate_api_key,
)
from app.db.seed_data import (
    DEFAULT_GATE_POLICY_DATA,
    GOLDEN_TEST_CASES_DATA,
    PR_42_DETAILED_CASES,
    SEED_RUNS_DATA,
)
from app.db.session import AsyncSessionLocal
from app.models.eval import EvalResult, EvalRun
from app.models.project import ApiKey, GatePolicy, Project
from app.models.suite import DatasetVersion, Suite, TestCase

logger = structlog.get_logger(__name__)

VERSION_COUNTS: list[tuple[str, int, bool]] = [
    ("v2.2", 19, False),
    ("v2.3", 22, False),
    ("v2.4", 25, True),
]


def _default_output(tc: dict[str, Any]) -> str:
    import re

    hint_files = re.findall(
        r"(?:src|migrations|tests|app)/[A-Za-z0-9_.\-/]+\.[A-Za-z]{1,5}", tc["context_hint"]
    )
    hint = hint_files[0] if hint_files else tc["context_hint"].split(" ")[0]
    joined_facts = ". ".join(tc["expected_facts"])
    if tc["contract_type"] == "JSON Schema":
        schema_title = str((tc.get("json_schema") or {}).get("title", ""))
        if schema_title.startswith("SecurityAudit") or tc["category"] == "security":
            return json.dumps(
                {
                    "vulnerable": False,
                    "cwe": "N/A",
                    "evidence_file": hint,
                    "remediation": f"Verified compliant: {joined_facts}.",
                },
                indent=2,
            )
        if schema_title.startswith("RefactorPlan") or tc["category"] == "refactor":
            affected = hint_files or [
                "src/github/client.ts",
                "src/notify/slack.ts",
                "src/lib/http.ts",
            ]
            return json.dumps(
                {
                    "summary": f"{tc['title']}: {joined_facts}",
                    "risk_level": "low",
                    "affected_files": affected,
                    "steps": [
                        f"Implement {joined_facts}",
                        "Consolidate imports cleanly without side effects",
                    ],
                },
                indent=2,
            )
        return json.dumps(
            {
                "answer": f"{joined_facts}.",
                "confidence": 0.94,
                "citations": [
                    {
                        "file_path": hint,
                        "symbol_kind": "function",
                        "line_range": [14, 44],
                    }
                ],
            },
            indent=2,
        )
    return f"{joined_facts}. Verified directly against {tc['context_hint']}."


def _version_checksum(cases: list[dict[str, Any]]) -> str:
    payload = json.dumps(cases, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _schema_error_for_case(tc: dict[str, Any]) -> dict[str, str]:
    category = tc["category"]
    if category == "security":
        return {
            "path": "$.evidence_file",
            "expected": "string (valid repo path)",
            "actual": "invalid / missing field",
            "message": "Schema format violation detected during run",
        }
    if category == "refactor":
        return {
            "path": "$.affected_files",
            "expected": "array[string] (minItems: 1)",
            "actual": "invalid / missing field",
            "message": "Schema format violation detected during run",
        }
    return {
        "path": "$.citations[0].line_range",
        "expected": "array[integer, integer]",
        "actual": "invalid / missing field",
        "message": "Schema format violation detected during run",
    }


def _build_seed_result_fields(
    run_spec: dict[str, Any],
    tc_spec: dict[str, Any],
    idx: int,
    baseline_res: EvalResult | None,
) -> dict[str, Any]:
    slug = run_spec["slug"]
    case_key = tc_spec["case_key"]

    if slug == "run-pr-42" and case_key in PR_42_DETAILED_CASES:
        cand = PR_42_DETAILED_CASES[case_key]["candidate"]
        return {
            "diff_status": PR_42_DETAILED_CASES[case_key]["diff_status"],
            "verdict": cand["verdict"],
            "latency_ms": cand["latency_ms"],
            "cost_usd": cand["cost_usd"],
            "judge_score": cand["judge_score"],
            "judge_rationale": cand["judge_rationale"],
            "schema_valid": cand["schema_valid"],
            "schema_errors": cand["schema_errors"],
            "citation_grounded": cand["citation_grounded"],
            "output": cand["output"],
            "retrieved_chunks": cand["retrieved_chunks"],
            "prompt_tokens": cand["prompt_tokens"],
            "completion_tokens": 240,
        }

    # Align run-main-41's 1 failing case on TC-006 so PR #42's baseline_result_id matches 1:1.
    if slug == "run-main-41" and case_key == "TC-006":
        base_detail = PR_42_DETAILED_CASES["TC-006"]["baseline"]
        return {
            "diff_status": "FAIL",
            "verdict": "FAIL",
            "latency_ms": base_detail["latency_ms"],
            "cost_usd": base_detail["cost_usd"],
            "judge_score": base_detail["judge_score"],
            "judge_rationale": base_detail["judge_rationale"],
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "output": base_detail["output"],
            "retrieved_chunks": base_detail["retrieved_chunks"],
            "prompt_tokens": base_detail["prompt_tokens"],
            "completion_tokens": 180,
        }

    base_latency = 510 + ((idx * 37) % 270)
    cand_latency = base_latency + 115 if idx % 4 == 0 else max(390, base_latency - 45)
    base_cost = round(0.0015 + (idx % 5) * 0.0001, 4)
    cost_usd = (
        round(base_cost * 0.61, 4)
        if "flash" in run_spec["model"]
        else round(run_spec["cost_usd"] / max(1, run_spec["evaluated_cases"]), 4)
    )
    output = _default_output(tc_spec)
    latency_ms = base_latency if run_spec["branch"] == "main" else cand_latency

    failed_target = max(0, run_spec["evaluated_cases"] - run_spec["passed_cases"])
    # Pick non-TC-006 failure slots for runs other than run-main-41/run-pr-42.
    is_fail_slot = (idx < failed_target) if slug not in ("run-main-41", "run-pr-42") else False
    if is_fail_slot:
        is_regression = idx < run_spec["regressed_count"]
        has_schema_err = idx < run_spec["schema_errors"]
        schema_errors = [_schema_error_for_case(tc_spec)] if has_schema_err else []
        rationale = (
            f"Schema check failed at {schema_errors[0]['path']}."
            if has_schema_err
            else (
                "Regressed from baseline: omitted required grounded fact from context."
                if is_regression
                else "Persisting failure: omitted required grounded fact from context."
            )
        )
        return {
            "diff_status": "REGRESSED" if is_regression else "FAIL",
            "verdict": "FAIL",
            "latency_ms": latency_ms,
            "cost_usd": cost_usd,
            "judge_score": 2.0,
            "judge_rationale": rationale,
            "schema_valid": not has_schema_err,
            "schema_errors": schema_errors,
            "citation_grounded": has_schema_err,
            "output": (
                f"{output}\n\n[Note: Missing verification detail in {run_spec['commit_sha']}]"
            ),
            "retrieved_chunks": 3,
            "prompt_tokens": 1490 + idx * 14,
            "completion_tokens": 195,
        }

    is_improved = (
        baseline_res is not None
        and baseline_res.verdict == "FAIL"
        and run_spec["improved_count"] > 0
    ) or (failed_target <= idx < failed_target + run_spec["improved_count"] and slug != "run-pr-42")
    if is_improved:
        return {
            "diff_status": "IMPROVED",
            "verdict": "PASS",
            "latency_ms": latency_ms,
            "cost_usd": cost_usd,
            "judge_score": 4.8,
            "judge_rationale": "Resolved prior context truncation failure.",
            "schema_valid": True,
            "schema_errors": [],
            "citation_grounded": True,
            "output": output,
            "retrieved_chunks": 4,
            "prompt_tokens": 1720 + idx * 12,
            "completion_tokens": 220,
        }

    return {
        "diff_status": "PASS",
        "verdict": "PASS",
        "latency_ms": latency_ms,
        "cost_usd": cost_usd,
        "judge_score": 4.7 if idx % 2 == 0 else 4.5,
        "judge_rationale": f"Consistent pass for {run_spec['label']} ({run_spec['model']}).",
        "schema_valid": True,
        "schema_errors": [],
        "citation_grounded": True,
        "output": output,
        "retrieved_chunks": 4 if run_spec["branch"] == "main" else 3,
        "prompt_tokens": 1780 + idx * 19 if run_spec["branch"] == "main" else 1490 + idx * 14,
        "completion_tokens": 210,
    }


async def seed_database(
    session: AsyncSession,
    *,
    raw_api_key: str | None = None,
    issue_new_key: bool = False,
    issue_operator_key: bool = False,
) -> str | None:
    """Idempotently populate acme/codebase-ai project, versions, policy, runs, and results.

    Returns a newly minted raw key only when generated via `raw_api_key`, `issue_new_key=True`,
    or `issue_operator_key=True`.
    """
    project = (
        await session.execute(select(Project).where(Project.slug == "acme/codebase-ai"))
    ).scalar_one_or_none()
    if project is None:
        project = Project(
            slug="acme/codebase-ai",
            org="acme",
            name="codebase-ai",
            default_branch="main",
        )
        session.add(project)
        await session.flush()

    suite = (
        await session.execute(
            select(Suite).where(Suite.project_id == project.id, Suite.slug == "codebase-ai-core")
        )
    ).scalar_one_or_none()
    if suite is None:
        suite = Suite(
            project_id=project.id,
            slug="codebase-ai-core",
            name="Codebase AI Core",
            description=(
                "Golden regression suite for acme/codebase-ai prompt, RAG, and JSON contracts."
            ),
        )
        session.add(suite)
        await session.flush()

    if project.active_suite_id != suite.id:
        project.active_suite_id = suite.id

    version_map: dict[str, DatasetVersion] = {}
    cases_by_version: dict[str, dict[str, TestCase]] = {}
    for ver_tag, count, is_active in VERSION_COUNTS:
        dv = (
            await session.execute(
                select(DatasetVersion).where(
                    DatasetVersion.suite_id == suite.id,
                    DatasetVersion.version == ver_tag,
                )
            )
        ).scalar_one_or_none()
        slice_cases = GOLDEN_TEST_CASES_DATA[:count]
        if dv is None:
            dv = DatasetVersion(
                suite_id=suite.id,
                version=ver_tag,
                is_active=is_active,
                case_count=len(slice_cases),
                checksum_sha256=_version_checksum(slice_cases),
                created_by="maya.chen",
            )
            session.add(dv)
            await session.flush()
        version_map[ver_tag] = dv

        existing_tcs = {
            tc.case_key: tc
            for tc in (
                await session.execute(select(TestCase).where(TestCase.dataset_version_id == dv.id))
            ).scalars()
        }
        for order_idx, tc_data in enumerate(slice_cases, start=1):
            if tc_data["case_key"] not in existing_tcs:
                tc = TestCase(
                    dataset_version_id=dv.id,
                    case_key=tc_data["case_key"],
                    sort_order=order_idx,
                    title=tc_data["title"],
                    category=tc_data["category"],
                    weight=tc_data["weight"],
                    question=tc_data["question"],
                    context_hint=tc_data["context_hint"],
                    expected_facts=tc_data["expected_facts"],
                    contract_type=tc_data["contract_type"],
                    json_schema=tc_data["json_schema"],
                    rubric=tc_data["rubric"],
                )
                session.add(tc)
                existing_tcs[tc.case_key] = tc
        await session.flush()
        cases_by_version[ver_tag] = existing_tcs

    policy = (
        await session.execute(select(GatePolicy).where(GatePolicy.project_id == project.id))
    ).scalar_one_or_none()
    if policy is None:
        policy = GatePolicy(project_id=project.id, **DEFAULT_GATE_POLICY_DATA)
        session.add(policy)
        await session.flush()

    now = datetime.now(UTC)
    v24 = version_map["v2.4"]
    v24_cases = cases_by_version["v2.4"]

    existing_runs = {
        run.slug: run
        for run in (
            await session.execute(
                select(EvalRun).where(EvalRun.project_id == project.id, EvalRun.slug.is_not(None))
            )
        ).scalars()
    }
    results_by_run_slug: dict[str, dict[str, EvalResult]] = {}

    for run_spec in SEED_RUNS_DATA:
        slug = run_spec["slug"]
        baseline_run = (
            existing_runs.get(run_spec["baseline_slug"]) if run_spec["baseline_slug"] else None
        )
        run_obj = existing_runs.get(slug)
        if run_obj is None:
            age_delta = timedelta(minutes=run_spec["age_minutes"])
            ts = now - age_delta
            is_running = run_spec["verdict"] == "RUNNING"
            run_obj = EvalRun(
                slug=slug,
                project_id=project.id,
                dataset_version_id=v24.id,
                baseline_run_id=baseline_run.id if baseline_run else None,
                label=run_spec["label"],
                pr_number=run_spec["pr_number"],
                title=run_spec["title"],
                branch=run_spec["branch"],
                commit_sha=run_spec["commit_sha"],
                author=run_spec["author"],
                baseline_branch=run_spec["baseline_branch"],
                baseline_sha=run_spec["baseline_sha"],
                provider="gemini",
                model=run_spec["model"],
                chunking=run_spec["chunking"],
                suite_version=run_spec["suite_version"],
                total_cases=run_spec["total_cases"],
                evaluated_cases=run_spec["evaluated_cases"],
                passed_cases=run_spec["passed_cases"],
                regressed_count=run_spec["regressed_count"],
                critical_regressed_count=int(run_spec.get("critical_regressed_count", 0)),
                improved_count=run_spec["improved_count"],
                pass_rate=run_spec["pass_rate"],
                pass_rate_delta=run_spec["pass_rate_delta"],
                p95_latency_ms=run_spec["p95_latency_ms"],
                p95_latency_delta_ms=run_spec["p95_latency_delta_ms"],
                cost_usd=run_spec["cost_usd"],
                cost_delta_usd=run_spec["cost_delta_usd"],
                cost_delta_pct=run_spec["cost_delta_pct"],
                avg_judge_score=run_spec["avg_judge_score"],
                schema_errors=run_spec["schema_errors"],
                ungrounded_citation_count=run_spec["ungrounded_citation_count"],
                verdict=run_spec["verdict"],
                rule_violations=run_spec["rule_violations"],
                duration_sec=run_spec["duration_sec"],
                github_sync_status="synced" if run_spec["pr_number"] else "pending",
                last_heartbeat_at=now if is_running else ts,
                started_at=ts - timedelta(seconds=run_spec["duration_sec"]),
                completed_at=None if is_running else ts,
                created_at=ts,
            )
            session.add(run_obj)
            await session.flush()
            existing_runs[slug] = run_obj

        existing_res = {
            r.case_key: r
            for r in (
                await session.execute(
                    select(EvalResult).where(EvalResult.eval_run_id == run_obj.id)
                )
            ).scalars()
        }
        baseline_slug = run_spec["baseline_slug"]
        baseline_map = results_by_run_slug.get(baseline_slug, {}) if baseline_slug else {}
        if not baseline_map and baseline_run is not None:
            baseline_map = {
                r.case_key: r
                for r in (
                    await session.execute(
                        select(EvalResult).where(EvalResult.eval_run_id == baseline_run.id)
                    )
                ).scalars()
            }
            if baseline_slug:
                results_by_run_slug[baseline_slug] = baseline_map

        for idx, tc_spec in enumerate(GOLDEN_TEST_CASES_DATA[: run_spec["evaluated_cases"]]):
            ckey = tc_spec["case_key"]
            if ckey in existing_res:
                continue
            tc_row = v24_cases[ckey]
            base_res_row = baseline_map.get(ckey)
            fields = _build_seed_result_fields(run_spec, tc_spec, idx, base_res_row)
            res = EvalResult(
                eval_run_id=run_obj.id,
                test_case_id=tc_row.id,
                case_key=ckey,
                baseline_result_id=base_res_row.id if base_res_row else None,
                model=run_spec["model"],
                chunking=run_spec["chunking"],
                **fields,
            )
            session.add(res)
            existing_res[ckey] = res
        await session.flush()
        results_by_run_slug[slug] = existing_res

    issued_key: str | None = None
    existing_key = (
        (
            await session.execute(
                select(ApiKey).where(ApiKey.project_id == project.id, ApiKey.revoked_at.is_(None))
            )
        )
        .scalars()
        .first()
    )
    env_override = (
        os.environ.get("EVALGATE_API_KEY", "").strip()
        or get_settings().evalgate_api_key.get_secret_value().strip()
    )
    effective_raw = raw_api_key or (env_override if env_override.startswith("eg_live_") else None)

    if issue_operator_key:
        raw_op, op_prefix, op_salt, op_digest = generate_api_key()
        session.add(
            ApiKey(
                project_id=None,
                name="Local Dev Operator Key",
                key_prefix=op_prefix,
                key_salt=op_salt,
                key_hash=op_digest,
                scopes=list(OPERATOR_SCOPES),
            )
        )
        await session.flush()
        logger.info("seeded_operator_api_key", key_prefix=op_prefix)
        issued_key = raw_op
    elif existing_key is None or issue_new_key or effective_raw is not None:
        if effective_raw is not None:
            raw_k, prefix, salt, digest = generate_api_key(effective_raw)

            active_same_prefix = (
                (
                    await session.execute(
                        select(ApiKey).where(
                            (ApiKey.project_id == project.id) | (ApiKey.project_id.is_(None)),
                            ApiKey.key_prefix == prefix,
                            ApiKey.revoked_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            already_registered = any(
                compute_key_hash(row.key_salt, effective_raw) == row.key_hash
                for row in active_same_prefix
            )
            if not already_registered:
                session.add(
                    ApiKey(
                        project_id=project.id,
                        name="Local Dev & CI Seed",
                        key_prefix=prefix,
                        key_salt=salt,
                        key_hash=digest,
                        scopes=list(PROJECT_SCOPES),
                    )
                )
                await session.flush()
                logger.info("seeded_api_key", key_prefix=prefix, project_slug=project.slug)
            if raw_api_key is not None:
                issued_key = raw_k
        elif existing_key is None or issue_new_key:
            raw_k, prefix, salt, digest = generate_api_key()
            session.add(
                ApiKey(
                    project_id=project.id,
                    name="Local Dev & CI Seed" if existing_key is None else "CLI Issued Key",
                    key_prefix=prefix,
                    key_salt=salt,
                    key_hash=digest,
                    scopes=list(PROJECT_SCOPES),
                )
            )
            await session.flush()
            logger.info("seeded_api_key", key_prefix=prefix, project_slug=project.slug)
            if issue_new_key:
                issued_key = raw_k

    await session.commit()
    return issued_key


async def _main(issue_key: bool, project_key: bool) -> None:
    async with AsyncSessionLocal() as session:
        issued = await seed_database(
            session,
            issue_new_key=project_key,
            issue_operator_key=issue_key and not project_key,
        )
    print("Seeded EvalGate database (acme/codebase-ai, v2.2/v2.3/v2.4, gate_policy, 10 runs).")
    if issued:
        kind = "project-scoped CI" if project_key else "operator/workspace"
        print(f"Issued {kind} API key (store in frontend/.env.local as EVALGATE_API_KEY): {issued}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed EvalGate PostgreSQL database idempotently.")
    parser.add_argument(
        "--issue-key",
        action="store_true",
        help="Mint and print a fresh eg_live_ operator/workspace API key to stdout.",
    )
    parser.add_argument(
        "--project-key",
        action="store_true",
        help="With --issue-key, mint a single-project CI key bound to acme/codebase-ai.",
    )
    args = parser.parse_args()
    asyncio.run(_main(issue_key=args.issue_key, project_key=args.project_key))
