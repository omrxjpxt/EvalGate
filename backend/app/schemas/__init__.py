"""Pydantic v2 CamelCase schema definitions."""

from app.schemas.common import CamelModel, ErrorDetail, ErrorResponse
from app.schemas.policy import GatePolicyDTO, UpdateGatePolicyRequest
from app.schemas.project import ProjectMetaResponse
from app.schemas.run import (
    CaseComparisonDTO,
    CaseOutcomeTickDTO,
    CreateEvalRunRequest,
    EvalRunDTO,
    GitHubSyncResponse,
    RunDetailResponse,
    RunFilterCountsDTO,
    RunListItemDTO,
    RunListResponse,
    SchemaValidationErrorDTO,
    SideResultDTO,
    TopRegressionItemDTO,
    TriggerEvalRunResponse,
)
from app.schemas.suite import (
    CreateTestCaseRequest,
    CreateTestCaseResponse,
    DatasetVersionDTO,
    GoldenTestCaseDTO,
    ImportJsonlResponse,
    SuiteVersionsResponse,
    TestCaseListResponse,
)

__all__ = [
    "CamelModel",
    "CaseComparisonDTO",
    "CaseOutcomeTickDTO",
    "CreateEvalRunRequest",
    "CreateTestCaseRequest",
    "CreateTestCaseResponse",
    "DatasetVersionDTO",
    "ErrorDetail",
    "ErrorResponse",
    "EvalRunDTO",
    "GatePolicyDTO",
    "GitHubSyncResponse",
    "GoldenTestCaseDTO",
    "ImportJsonlResponse",
    "ProjectMetaResponse",
    "RunDetailResponse",
    "RunFilterCountsDTO",
    "RunListItemDTO",
    "RunListResponse",
    "SchemaValidationErrorDTO",
    "SideResultDTO",
    "SuiteVersionsResponse",
    "TestCaseListResponse",
    "TopRegressionItemDTO",
    "TriggerEvalRunResponse",
    "UpdateGatePolicyRequest",
]
