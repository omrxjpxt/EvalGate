from fastapi import APIRouter

from app.api.v1.policies import router as policies_router
from app.api.v1.runs import router as runs_router
from app.api.v1.suites import router as suites_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(runs_router)
api_v1_router.include_router(suites_router)
api_v1_router.include_router(policies_router)
