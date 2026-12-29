import re
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.providers.gemini import DEFAULT_GEMINI_MODEL
from app.schemas.common import CamelModel, StrictCamelModel
from app.schemas.suite import TestCaseCategory

_COMMIT_SHA_RE = re.compile(r"^[A-Za-z0-9._\-]{1,40}$")
_SAFE_MODEL_RE = re.compile(r"^[^\s?#\x00-\x1f\x7f]{1,120}$")

ProviderName = Literal["gemini", "openai-compatible", "mock-deterministic", "http-endpoint"]

RunVerdict = Literal["PASS", "FAIL", "RUNNING", "CANCELLED"]
CaseDiffStatus = Literal["REGRESSED", "IMPROVED", "PASS", "FAIL"]
SideVerdict = Literal["PASS", "FAIL"]
JudgeSource = Literal["llm", "heuristic"]
CaseWeight = Literal["Critical", "Standard"]


class SchemaValidationErrorDTO(CamelModel):
    path: str
    expected: str
    actual: str
    message: str


class SideResultDTO(CamelModel):
    verdict: SideVerdict
    model: str
    chunking: str
    latency_ms: int
    cost_usd: float
    judge_score: float
    judge_source: JudgeSource = "heuristic"
    judge_rationale: str
    schema_valid: bool
    schema_errors: list[SchemaValidationErrorDTO] = Field(default_factory=list)
    provider_error: str | None = None
    output: str
    retrieved_chunks: int
    prompt_tokens: int


class CaseComparisonDTO(CamelModel):
    case_id: str
    title: str
    category: TestCaseCategory
    weight: CaseWeight
    diff_status: CaseDiffStatus
    prompt: str
    expected_summary: str
    baseline: SideResultDTO | None = None
    candidate: SideResultDTO


class CaseOutcomeTickDTO(CamelModel):
    case_id: str
    title: str
    status: CaseDiffStatus | Literal["PENDING"]
    latency_ms: int | None = None
    judge_score: float | None = None


class TopRegressionItemDTO(CamelModel):
    case_id: str
    reason: str
    latency_delta_ms: int | None = None
    diff_status: CaseDiffStatus


class EvalRunDTO(CamelModel):
    id: str
    label: str
    pr_number: int | None = None
    title: str
    branch: str
    commit_sha: str
    author: str
    baseline_run_id: str | None = None
    baseline_branch: str
    baseline_sha: str
    provider: str = "gemini"
    model: str
    chunking: str
    suite_version: str
    total_cases: int
    passed_cases: int
    regressed_count: int
    critical_regressed_count: int = 0
    improved_count: int
    pass_rate: float
    pass_rate_delta: float | None = None
    p95_latency_ms: int
    p95_latency_delta_ms: int | None = None
    cost_usd: float
    cost_delta_usd: float | None = None
    cost_delta_pct: float | None = None
    avg_judge_score: float
    schema_errors: int
    provider_error_count: int = 0
    ungrounded_citation_count: int
    verdict: RunVerdict
    superseded_by_run_id: str | None = None
    github_sync_status: str
    rule_violations: list[str] = Field(default_factory=list)
    completed_at: str
    completed_at_iso: datetime | None = None
    duration_sec: int


class RunListItemDTO(EvalRunDTO):
    outcome_track: list[CaseOutcomeTickDTO] = Field(default_factory=list)
    top_regressions: list[TopRegressionItemDTO] = Field(default_factory=list)


class RunFilterCountsDTO(CamelModel):
    all: int
    pr: int
    main: int
    failed: int


class RunListResponse(CamelModel):
    items: list[RunListItemDTO]
    counts: RunFilterCountsDTO
    next_cursor: str | None = None
    total: int


class RunDetailResponse(CamelModel):
    run: EvalRunDTO
    baseline_run: EvalRunDTO | None = None
    ungrounded_citation_count: int
    outcome_track: list[CaseOutcomeTickDTO]
    comparisons: list[CaseComparisonDTO]


class CreateEvalRunRequest(StrictCamelModel):
    branch: str = Field(min_length=1, max_length=160)
    commit_sha: str = Field(min_length=1, max_length=40)
    pr_number: int | None = Field(default=None, ge=1)
    label: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=255)
    author: str = Field(default="evalgate-bot", min_length=1, max_length=120)
    suite_name: str | None = Field(default=None, max_length=120)
    suite_version: str | None = Field(default=None, max_length=32)
    provider: ProviderName | None = None
    model: str = Field(default=DEFAULT_GEMINI_MODEL, min_length=1, max_length=120)
    chunking: str = Field(default="default", min_length=1, max_length=80)
    config_variant: str | None = Field(default=None, min_length=1, max_length=80)
    target_url: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="before")
    @classmethod
    def _normalize_variant_alias(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        raw = dict(data)
        chunking_val = raw.get("chunking")
        variant_val = raw.get("configVariant", raw.get("config_variant"))
        chunking_empty = chunking_val is None or (
            isinstance(chunking_val, str) and not chunking_val.strip()
        )
        if chunking_empty and isinstance(variant_val, str) and variant_val.strip():
            raw["chunking"] = variant_val.strip()
        elif isinstance(chunking_val, str):
            trimmed = chunking_val.strip()
            raw["chunking"] = trimmed if trimmed else "default"
        return raw

    @field_validator("commit_sha")
    @classmethod
    def _validate_commit_sha(cls, value: str) -> str:
        cleaned = value.strip()
        if not _COMMIT_SHA_RE.match(cleaned) or ".." in cleaned:
            raise ValueError(
                "commitSha must contain only alphanumeric, '.', '_', or '-' characters."
            )
        return cleaned

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        cleaned = value.strip()
        if not _SAFE_MODEL_RE.match(cleaned) or ".." in cleaned:
            raise ValueError("model contains disallowed path or query characters.")
        return cleaned


class TriggerEvalRunResponse(CamelModel):
    run: EvalRunDTO


class GitHubSyncResponse(CamelModel):
    status: str
    comment_id: int | None = None
    check_state: str
    context: str
    markdown: str
    target_url: str
