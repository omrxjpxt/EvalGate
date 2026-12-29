from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field

from app.schemas.common import CamelModel, StrictCamelModel

TestCaseCategory = Literal[
    "citations",
    "json-schema",
    "security",
    "rag-grounding",
    "refactor",
]
ContractType = Literal["JSON Schema", "Grounded Prose", "Code Patch"]
CaseLastPrStatus = Literal["REGRESSED", "IMPROVED", "PASS", "FAIL"]


class SuiteInfoDTO(CamelModel):
    slug: str
    name: str
    active_version: str


class DatasetVersionDTO(CamelModel):
    version: str
    case_count: int
    is_active: bool
    created_at: datetime


class SuiteVersionsResponse(CamelModel):
    suite: SuiteInfoDTO
    versions: list[DatasetVersionDTO]


class GoldenTestCaseDTO(CamelModel):
    id: str
    title: str
    category: TestCaseCategory
    weight: Literal["Critical", "Standard"]
    version: str
    question: str
    context_hint: str
    expected_facts: list[str]
    contract_type: ContractType
    json_schema: str | None = None
    rubric: str
    last_pr_status: CaseLastPrStatus


class TestCaseListResponse(CamelModel):
    version: str
    items: list[GoldenTestCaseDTO]
    total: int


class CreateTestCaseRequest(StrictCamelModel):
    title: str = Field(min_length=1, max_length=200)
    category: TestCaseCategory
    weight: Literal["Critical", "Standard"] = "Standard"
    version: str | None = Field(default=None, max_length=32)
    question: str = Field(min_length=1, max_length=16000)
    context_hint: str = Field(default="src/", max_length=255)
    expected_facts: list[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list, max_length=50
    )
    contract_type: ContractType = "Grounded Prose"
    json_schema: str | dict[str, Any] | None = None
    rubric: str = Field(default="5: Accurate and grounded.", max_length=4000)


class CreateTestCaseResponse(CamelModel):
    item: GoldenTestCaseDTO


class ImportJsonlRequest(StrictCamelModel):
    jsonl: str
    version: str | None = None


class ImportJsonlResponse(CamelModel):
    imported_count: int
    items: list[GoldenTestCaseDTO]
