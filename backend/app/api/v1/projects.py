from __future__ import annotations

import re
import uuid

import structlog
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth
from app.api.errors import APIError
from app.core.security import (
    PROJECT_SCOPES,
    AuthContext,
    generate_api_key,
)
from app.db.seed_data import DEFAULT_GATE_POLICY_DATA
from app.db.session import get_db
from app.models.eval import EvalRun
from app.models.project import ApiKey, GatePolicy, Project
from app.models.suite import DatasetVersion, Suite
from app.schemas.project import (
    CreateProjectRequest,
    CreateProjectResponse,
    ProjectListResponse,
    ProjectSummaryDTO,
)

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/projects", tags=["projects"])

_NON_SLUG_CHARS_RE = re.compile(r"[^a-z0-9._-]+")


def _derive_suite_slug(repo_name: str) -> str:
    base = _NON_SLUG_CHARS_RE.sub("-", repo_name.lower()).strip(".-_")
    candidate = f"{base or 'suite'}-core"
    return candidate[:120]


async def _build_project_summaries(
    db: AsyncSession,
    projects: list[Project],
) -> list[ProjectSummaryDTO]:
    if not projects:
        return []

    project_ids = [p.id for p in projects]

    # Load suites & active dataset versions in batches.
    suites = list(
        (
            await db.execute(
                select(Suite)
                .where(Suite.project_id.in_(project_ids))
                .order_by(Suite.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    suite_by_id: dict[uuid.UUID, Suite] = {s.id: s for s in suites}
    first_suite_by_project: dict[uuid.UUID, Suite] = {}
    for s in suites:
        first_suite_by_project.setdefault(s.project_id, s)

    chosen_suite_ids: dict[uuid.UUID, Suite] = {}
    for p in projects:
        chosen = (
            suite_by_id.get(p.active_suite_id) if p.active_suite_id is not None else None
        ) or first_suite_by_project.get(p.id)
        if chosen is not None:
            chosen_suite_ids[p.id] = chosen

    active_versions: dict[uuid.UUID, str] = {}
    if chosen_suite_ids:
        suite_ids = [s.id for s in chosen_suite_ids.values()]
        dv_rows = list(
            (
                await db.execute(
                    select(DatasetVersion)
                    .where(DatasetVersion.suite_id.in_(suite_ids))
                    .order_by(DatasetVersion.is_active.desc(), DatasetVersion.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        for dv in dv_rows:
            active_versions.setdefault(dv.suite_id, dv.version)

    # Run counts per project.
    count_rows = await db.execute(
        select(EvalRun.project_id, func.count(EvalRun.id))
        .where(EvalRun.project_id.in_(project_ids))
        .group_by(EvalRun.project_id)
    )
    run_counts: dict[uuid.UUID, int] = {row[0]: int(row[1]) for row in count_rows.all()}

    # Latest PASS baseline SHA per project on default branch (1 row each via DISTINCT ON).
    pass_rows = await db.execute(
        select(EvalRun.project_id, EvalRun.commit_sha)
        .join(Project, Project.id == EvalRun.project_id)
        .where(
            EvalRun.project_id.in_(project_ids),
            EvalRun.verdict == "PASS",
            EvalRun.branch == Project.default_branch,
        )
        .distinct(EvalRun.project_id)
        .order_by(
            EvalRun.project_id.asc(),
            EvalRun.completed_at.desc().nulls_last(),
            EvalRun.created_at.desc(),
        )
    )
    baseline_by_pid: dict[uuid.UUID, str] = {row[0]: row[1] for row in pass_rows.all()}

    summaries: list[ProjectSummaryDTO] = []
    for p in projects:
        suite = chosen_suite_ids.get(p.id)
        suite_slug = suite.slug if suite is not None else _derive_suite_slug(p.name)
        suite_version = active_versions.get(suite.id, "v1.0") if suite is not None else "v1.0"
        summaries.append(
            ProjectSummaryDTO(
                slug=p.slug,
                org=p.org,
                name=p.display_name or p.name,
                default_branch=p.default_branch,
                default_suite_slug=suite_slug,
                suite_version=suite_version,
                baseline_sha=baseline_by_pid.get(p.id),
                run_count=run_counts.get(p.id, 0),
            )
        )
    return summaries


@router.get("", response_model=ProjectListResponse)
async def list_projects(
    ctx: AuthContext = Depends(require_auth(allowed_scopes=("projects:read", "runs:read"))),
    db: AsyncSession = Depends(get_db),
) -> ProjectListResponse:
    """List all projects for operator keys, or only the single bound project for CI keys."""
    if ctx.is_operator:
        scopes = ctx.api_key.scopes if isinstance(ctx.api_key.scopes, list) else []
        if "projects:read" not in scopes:
            raise APIError(
                403,
                "INSUFFICIENT_SCOPE",
                "API key lacks required scope 'projects:read'.",
            )
        projects = list(
            (await db.execute(select(Project).order_by(Project.created_at.asc()))).scalars().all()
        )
    else:
        assert ctx.bound_project is not None
        projects = [ctx.bound_project]

    items = await _build_project_summaries(db, projects)
    return ProjectListResponse(items=items, total=len(items), is_operator=ctx.is_operator)


@router.post("", status_code=201, response_model=CreateProjectResponse)
async def create_project(
    payload: CreateProjectRequest,
    ctx: AuthContext = Depends(require_auth(required_scope="projects:write")),
    db: AsyncSession = Depends(get_db),
) -> CreateProjectResponse:
    """Transactionally create a project, initial empty suite/v1.0, policy, and CI API key."""
    if not ctx.is_operator:
        raise APIError(
            403,
            "INSUFFICIENT_SCOPE",
            "An operator API key is required to create projects.",
        )

    existing = (
        await db.execute(select(Project.id).where(Project.slug == payload.slug))
    ).scalar_one_or_none()
    if existing is not None:
        raise APIError(
            409,
            "PROJECT_ALREADY_EXISTS",
            f"Project '{payload.slug}' already exists.",
        )

    org, repo_name = payload.slug.split("/", 1)
    suite_slug = payload.default_suite_slug or _derive_suite_slug(repo_name)
    display_name = payload.name.strip()

    project = Project(
        slug=payload.slug,
        org=org,
        name=repo_name,
        display_name=display_name,
        default_branch=payload.default_branch,
    )
    db.add(project)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise APIError(
            409,
            "PROJECT_ALREADY_EXISTS",
            f"Project '{payload.slug}' already exists.",
        ) from exc

    suite = Suite(
        project_id=project.id,
        slug=suite_slug,
        name=f"{display_name} Core",
        description=f"Golden evaluation suite for {payload.slug}.",
    )
    db.add(suite)
    await db.flush()

    project.active_suite_id = suite.id

    initial_version = DatasetVersion(
        suite_id=suite.id,
        version="v1.0",
        is_active=True,
        case_count=0,
        created_by="operator",
    )
    db.add(initial_version)

    policy_defaults = {
        **DEFAULT_GATE_POLICY_DATA,
        "protected_branch": payload.default_branch,
        "status_check_context": f"evalgate / {suite_slug}",
    }
    db.add(GatePolicy(project_id=project.id, **policy_defaults))

    raw_key, key_prefix, key_salt, key_hash = generate_api_key()
    db.add(
        ApiKey(
            project_id=project.id,
            name=f"CI Key ({payload.slug})",
            key_prefix=key_prefix,
            key_salt=key_salt,
            key_hash=key_hash,
            scopes=list(PROJECT_SCOPES),
        )
    )
    await db.flush()

    logger.info(
        "project_created",
        project_slug=project.slug,
        suite_slug=suite_slug,
        key_prefix=key_prefix,
    )

    summary = ProjectSummaryDTO(
        slug=project.slug,
        org=project.org,
        name=display_name,
        default_branch=project.default_branch,
        default_suite_slug=suite_slug,
        suite_version="v1.0",
        baseline_sha=None,
        run_count=0,
    )
    return CreateProjectResponse(
        project=summary,
        api_key=raw_key,
        api_key_prefix=key_prefix,
    )
