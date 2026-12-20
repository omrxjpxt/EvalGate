from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.eval import EvalRun
    from app.models.suite import Suite


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (Index("idx_projects_org_name", "org", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    slug: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    org: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    default_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    active_suite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "suites.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_projects_active_suite_id",
        ),
        nullable=True,
    )
    github_installation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    api_keys: Mapped[list[ApiKey]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    suites: Mapped[list[Suite]] = relationship(
        back_populates="project",
        foreign_keys="Suite.project_id",
        cascade="all, delete-orphan",
    )
    gate_policy: Mapped[GatePolicy | None] = relationship(
        back_populates="project", uselist=False, cascade="all, delete-orphan"
    )
    eval_runs: Mapped[list[EvalRun]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        Index(
            "idx_api_keys_prefix_active",
            "key_prefix",
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("idx_api_keys_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    key_salt: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scopes: Mapped[list[Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: [
            "runs:read",
            "runs:write",
            "suites:read",
            "suites:write",
            "policy:read",
            "policy:write",
        ],
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    project: Mapped[Project | None] = relationship(back_populates="api_keys")


class GatePolicy(Base):
    __tablename__ = "gate_policies"
    __table_args__ = (
        CheckConstraint("min_pass_rate_pct BETWEEN 0 AND 100", name="min_pass_rate_pct_range"),
        CheckConstraint("max_pass_drop_pct BETWEEN 0 AND 100", name="max_pass_drop_pct_range"),
        CheckConstraint("min_avg_judge_score BETWEEN 1 AND 5", name="min_avg_judge_score_range"),
        CheckConstraint("p95_latency_ceiling_ms >= 100", name="p95_latency_ceiling_min"),
        CheckConstraint("max_cost_increase_pct >= 0", name="max_cost_increase_pct_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    min_pass_rate_pct: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=95.0)
    max_pass_drop_pct: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=2.0)
    min_avg_judge_score: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False, default=4.0)
    block_on_critical_regression: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    p95_latency_ceiling_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    max_cost_increase_pct: Mapped[float] = mapped_column(
        Numeric(6, 2), nullable=False, default=15.0
    )
    strict_json_schema: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_grounded_citations: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    protected_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    status_check_context: Mapped[str] = mapped_column(
        String(160), nullable=False, default="evalgate / codebase-ai-core"
    )
    trigger_events: Mapped[str] = mapped_column(
        String(255), nullable=False, default="pull_request (opened, synchronize, reopened)"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="gate_policy")
