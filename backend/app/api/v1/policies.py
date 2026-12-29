from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth, require_project, resolve_authorized_project
from app.api.errors import APIError
from app.core.security import AuthContext
from app.db.session import get_db
from app.models.eval import EvalRun
from app.models.project import GatePolicy, Project
from app.models.suite import DatasetVersion, Suite
from app.schemas.policy import GatePolicyDTO, UpdateGatePolicyRequest
from app.schemas.project import ProjectMetaResponse

router = APIRouter(tags=["policies"])


def _policy_to_dto(policy: GatePolicy) -> GatePolicyDTO:
    return GatePolicyDTO(
        min_pass_rate_pct=float(policy.min_pass_rate_pct),
        max_pass_drop_pct=float(policy.max_pass_drop_pct),
        min_avg_judge_score=float(policy.min_avg_judge_score),
        block_on_critical_regression=policy.block_on_critical_regression,
        p95_latency_ceiling_ms=policy.p95_latency_ceiling_ms,
        max_cost_increase_pct=float(policy.max_cost_increase_pct),
        strict_json_schema=policy.strict_json_schema,
        require_grounded_citations=policy.require_grounded_citations,
        protected_branch=policy.protected_branch,
        status_check_context=policy.status_check_context,
        trigger_events=policy.trigger_events,
    )


async def _get_or_404_policy(db: AsyncSession, project: Project) -> GatePolicy:
    policy = (
        await db.execute(select(GatePolicy).where(GatePolicy.project_id == project.id))
    ).scalar_one_or_none()
    if policy is None:
        raise APIError(404, "POLICY_NOT_FOUND", "Gate policy has not been configured for project.")
    return policy


async def _update_policy(
    db: AsyncSession,
    project: Project,
    payload: UpdateGatePolicyRequest,
) -> GatePolicyDTO:
    policy = await _get_or_404_policy(db, project)
    policy.min_pass_rate_pct = payload.min_pass_rate_pct
    policy.max_pass_drop_pct = payload.max_pass_drop_pct
    policy.min_avg_judge_score = payload.min_avg_judge_score
    policy.block_on_critical_regression = payload.block_on_critical_regression
    policy.p95_latency_ceiling_ms = payload.p95_latency_ceiling_ms
    policy.max_cost_increase_pct = payload.max_cost_increase_pct
    policy.strict_json_schema = payload.strict_json_schema
    policy.require_grounded_citations = payload.require_grounded_citations
    policy.protected_branch = payload.protected_branch.strip()
    policy.status_check_context = payload.status_check_context.strip()
    policy.trigger_events = payload.trigger_events.strip()
    await db.flush()
    return _policy_to_dto(policy)


@router.get("/policies", response_model=GatePolicyDTO)
async def get_policy(
    project: Project = Depends(require_project("policy:read")),
    db: AsyncSession = Depends(get_db),
) -> GatePolicyDTO:
    policy = await _get_or_404_policy(db, project)
    return _policy_to_dto(policy)


@router.put("/policies", response_model=GatePolicyDTO)
async def put_policy(
    payload: UpdateGatePolicyRequest,
    project: Project = Depends(require_project("policy:write")),
    db: AsyncSession = Depends(get_db),
) -> GatePolicyDTO:
    return await _update_policy(db, project, payload)


@router.get("/projects/{project_slug:path}/policy", response_model=GatePolicyDTO)
async def get_project_policy(
    project_slug: str,
    ctx: AuthContext = Depends(require_auth("policy:read")),
    db: AsyncSession = Depends(get_db),
) -> GatePolicyDTO:
    project = await resolve_authorized_project(db, ctx, project_slug)
    policy = await _get_or_404_policy(db, project)
    return _policy_to_dto(policy)


@router.put("/projects/{project_slug:path}/policy", response_model=GatePolicyDTO)
async def put_project_policy(
    project_slug: str,
    payload: UpdateGatePolicyRequest,
    ctx: AuthContext = Depends(require_auth("policy:write")),
    db: AsyncSession = Depends(get_db),
) -> GatePolicyDTO:
    project = await resolve_authorized_project(db, ctx, project_slug)
    return await _update_policy(db, project, payload)


@router.get("/projects/{project_slug:path}", response_model=ProjectMetaResponse)
async def get_project_meta(
    project_slug: str,
    ctx: AuthContext = Depends(require_auth("runs:read")),
    db: AsyncSession = Depends(get_db),
) -> ProjectMetaResponse:
    project = await resolve_authorized_project(db, ctx, project_slug)
    suite: Suite | None = None
    if project.active_suite_id is not None:
        suite = (
            await db.execute(
                select(Suite).where(
                    Suite.id == project.active_suite_id,
                    Suite.project_id == project.id,
                )
            )
        ).scalar_one_or_none()
    if suite is None:
        suite = (
            await db.execute(
                select(Suite)
                .where(Suite.project_id == project.id)
                .order_by(Suite.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    active_ver = "v1.0"
    suite_slug = suite.slug if suite else "codebase-ai-core"
    if suite is not None:
        dv = (
            await db.execute(
                select(DatasetVersion)
                .where(DatasetVersion.suite_id == suite.id, DatasetVersion.is_active.is_(True))
                .limit(1)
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
        if dv is not None:
            active_ver = dv.version

    latest_main = (
        await db.execute(
            select(EvalRun.commit_sha)
            .where(
                EvalRun.project_id == project.id,
                EvalRun.branch == project.default_branch,
                EvalRun.verdict == "PASS",
            )
            .order_by(EvalRun.completed_at.desc().nulls_last(), EvalRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return ProjectMetaResponse(
        org=project.org,
        name=project.display_name or project.name,
        full_name=project.slug,
        suite_name=suite_slug,
        suite_version=active_ver,
        default_branch=project.default_branch,
        baseline_sha=latest_main,
    )
