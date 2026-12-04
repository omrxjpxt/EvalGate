from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_redis_health
from app.core.config import get_settings
from app.db.session import check_postgres, get_db

router = APIRouter(tags=["health"])


async def _run_readiness(request: Request, db: AsyncSession) -> JSONResponse:
    req_id = str(getattr(request.state, "request_id", "req_health"))
    pg_ok = False
    pg_msg = "error"
    try:
        pg_ok = await check_postgres(db)
        pg_msg = "ok" if pg_ok else "select 1 failed"
    except Exception as exc:
        pg_msg = type(exc).__name__

    redis_ok, redis_msg = await check_redis_health(max_ping_ms=200.0)
    checks = {"postgres": pg_msg, "redis": redis_msg}

    if pg_ok and redis_ok:
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "checks": checks},
            headers={"X-Request-Id": req_id},
        )

    return JSONResponse(
        status_code=503,
        content={
            "status": "degraded",
            "checks": checks,
            "error": {
                "code": "DEPENDENCY_UNAVAILABLE",
                "message": "One or more backing dependencies are unavailable.",
                "requestId": req_id,
                "details": [checks],
            },
        },
        headers={"X-Request-Id": req_id},
    )


@router.get("/health")
async def health_check(request: Request, db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Verify PostgreSQL and Redis connectivity."""
    return await _run_readiness(request, db)


@router.get("/readyz")
async def readiness_check(request: Request, db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """Readiness probe checking PostgreSQL and Redis (< 200ms)."""
    return await _run_readiness(request, db)


@router.get("/healthz")
async def liveness_check() -> dict[str, str]:
    settings = get_settings()
    return {"status": "ok", "version": settings.app_version}
