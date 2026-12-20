from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Any
from urllib.parse import unquote

import redis.asyncio as aioredis
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import Depends, Header, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import APIError
from app.core.config import get_settings
from app.core.security import (
    AuthContext,
    AuthFailure,
    authenticate_api_key_context,
    is_valid_project_slug,
)
from app.db.session import get_db
from app.models.project import Project


def _extract_raw_token(authorization: str | None, x_api_key: str | None) -> str | None:
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    return None


def require_auth(
    required_scope: str | None = None,
    allowed_scopes: Sequence[str] | None = None,
) -> Callable[..., Coroutine[Any, Any, AuthContext]]:
    """Dependency authenticating either a project-scoped or operator API key."""

    async def _dependency(
        db: AsyncSession = Depends(get_db),
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> AuthContext:
        raw_token = _extract_raw_token(authorization, x_api_key)
        if raw_token is None:
            raise APIError(401, "UNAUTHORIZED", "Missing Bearer or X-API-Key header.")
        try:
            return await authenticate_api_key_context(
                db,
                raw_token,
                required_scope=required_scope,
                allowed_scopes=allowed_scopes,
            )
        except AuthFailure as exc:
            raise APIError(exc.status_code, exc.code, exc.message) from exc

    return _dependency


async def resolve_authorized_project(
    db: AsyncSession,
    ctx: AuthContext,
    requested_slug: str | None,
) -> Project:
    """Resolve the active project enforcing 404 anti-enumeration for project-scoped keys."""
    cleaned = unquote(requested_slug).strip().strip("/") if requested_slug else None
    if cleaned is not None and not cleaned:
        cleaned = None

    if cleaned is not None and not is_valid_project_slug(cleaned):
        raise APIError(404, "PROJECT_NOT_FOUND", "Requested project was not found.")

    if not ctx.is_operator:
        assert ctx.bound_project is not None
        if cleaned is not None and cleaned != ctx.bound_project.slug:
            raise APIError(404, "PROJECT_NOT_FOUND", f"Project '{cleaned}' was not found.")
        return ctx.bound_project

    target_slug = cleaned or get_settings().default_project_slug
    project = (
        await db.execute(select(Project).where(Project.slug == target_slug))
    ).scalar_one_or_none()
    if project is None:
        raise APIError(404, "PROJECT_NOT_FOUND", f"Project '{target_slug}' was not found.")
    return project


def require_project(
    required_scope: str | None = None,
) -> Callable[..., Coroutine[Any, Any, Project]]:
    """Dependency enforcing salted SHA-256 API key auth, scope, and project selection."""
    auth_dep = require_auth(required_scope=required_scope)

    async def _dependency(
        ctx: AuthContext = Depends(auth_dep),
        db: AsyncSession = Depends(get_db),
        project_query: str | None = Query(default=None, alias="project", max_length=200),
        x_evalgate_project: str | None = Header(
            default=None, alias="X-EvalGate-Project", max_length=200
        ),
    ) -> Project:
        requested = project_query or x_evalgate_project
        return await resolve_authorized_project(db, ctx, requested)

    return _dependency


async def check_redis_health(max_ping_ms: float = 200.0) -> tuple[bool, str]:
    """Verify Redis responds cleanly to PING within latency threshold."""
    settings = get_settings()
    client = aioredis.Redis.from_url(
        settings.redis_url.get_secret_value(),
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )
    try:
        start = time.monotonic()
        pong = await client.ping()
        elapsed_ms = (time.monotonic() - start) * 1000.0
        if not pong:
            return False, "ping returned falsy"
        if elapsed_ms > max_ping_ms:
            return False, f"ping exceeded {max_ping_ms:.0f}ms ({elapsed_ms:.1f}ms)"
        return True, "ok"
    except Exception as exc:
        return False, type(exc).__name__
    finally:
        await client.aclose()


async def _enqueue_eval_run_arq(run_id: str) -> None:
    settings = get_settings()
    pool = await create_pool(RedisSettings.from_dsn(settings.redis_url.get_secret_value()))
    try:
        await pool.enqueue_job("run_evaluation", run_id, _queue_name="evalgate")
    finally:
        await pool.close()


async def get_enqueue_eval_run() -> Callable[[str], Awaitable[None]]:
    """Dependency returning ARQ run enqueue callable (overridable in tests)."""
    return _enqueue_eval_run_arq
