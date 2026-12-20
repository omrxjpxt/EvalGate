from fastapi import APIRouter

from app.api.v1.policies import router as policies_router
from app.api.v1.projects import router as projects_router
from app.api.v1.providers import router as providers_router
from app.api.v1.runs import router as runs_router
from app.api.v1.suites import router as suites_router

api_v1_router = APIRouter(prefix="/api/v1")
# Register exact /projects and /providers routes before catch-all /projects/{project_slug:path}.
api_v1_router.include_router(projects_router)
api_v1_router.include_router(providers_router)
api_v1_router.include_router(runs_router)
api_v1_router.include_router(suites_router)
api_v1_router.include_router(policies_router)
