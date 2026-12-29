from pydantic import ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.schemas.common import CamelModel


class GatePolicyDTO(CamelModel):
    min_pass_rate_pct: float = Field(ge=0.0, le=100.0)
    max_pass_drop_pct: float = Field(ge=0.0, le=50.0)
    min_avg_judge_score: float = Field(ge=1.0, le=5.0)
    block_on_critical_regression: bool
    p95_latency_ceiling_ms: int = Field(ge=100, le=30000)
    max_cost_increase_pct: float = Field(ge=0.0, le=500.0)
    strict_json_schema: bool
    require_grounded_citations: bool
    protected_branch: str = Field(min_length=1, max_length=120)
    status_check_context: str = Field(min_length=1, max_length=160)
    trigger_events: str = Field(min_length=1, max_length=255)


class UpdateGatePolicyRequest(GatePolicyDTO):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        extra="forbid",
    )
