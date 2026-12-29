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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.suite import DatasetVersion, TestCase


class EvalRun(Base):
    __tablename__ = "eval_runs"
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('PASS', 'FAIL', 'RUNNING', 'CANCELLED')",
            name="eval_runs_verdict_check",
        ),
        CheckConstraint(
            "github_sync_status IN ('pending', 'synced', 'dry_run', 'skipped_stale', 'failed')",
            name="eval_runs_github_sync_status_check",
        ),
        Index(
            "uq_eval_runs_project_slug",
            "project_id",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL"),
        ),
        Index("idx_eval_runs_project_created", "project_id", text("created_at DESC")),
        Index("idx_eval_runs_project_verdict", "project_id", "verdict", text("created_at DESC")),
        Index(
            "idx_eval_runs_project_branch_verdict",
            "project_id",
            "branch",
            "verdict",
            text("completed_at DESC"),
        ),
        Index(
            "idx_eval_runs_pr_created",
            "project_id",
            "pr_number",
            text("created_at DESC"),
            postgresql_where=text("pr_number IS NOT NULL"),
        ),
        Index(
            "idx_eval_runs_stale_heartbeat",
            "last_heartbeat_at",
            postgresql_where=text("verdict = 'RUNNING'"),
        ),
        Index(
            "uq_eval_runs_active_dedup",
            "project_id",
            "commit_sha",
            "dataset_version_id",
            "model",
            "chunking",
            unique=True,
            postgresql_where=text("verdict = 'RUNNING'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    slug: Mapped[str | None] = mapped_column(String(64), nullable=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_versions.id"), nullable=False
    )
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("eval_runs.id", ondelete="SET NULL"), nullable=True
    )
    superseded_by_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("eval_runs.id", ondelete="SET NULL"), nullable=True
    )
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    branch: Mapped[str] = mapped_column(String(160), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    author: Mapped[str] = mapped_column(String(120), nullable=False)
    baseline_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="main")
    baseline_sha: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="gemini")
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    chunking: Mapped[str] = mapped_column(String(80), nullable=False)
    suite_version: Mapped[str] = mapped_column(String(32), nullable=False)
    target_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    total_cases: Mapped[int] = mapped_column(Integer, nullable=False)
    evaluated_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    regressed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    critical_regressed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    improved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pass_rate: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=0.0)
    pass_rate_delta: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    p95_latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    p95_latency_delta_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0.0)
    cost_delta_usd: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    cost_delta_pct: Mapped[float | None] = mapped_column(Numeric(7, 2), nullable=True)
    avg_judge_score: Mapped[float] = mapped_column(Numeric(4, 2), nullable=False, default=0.0)
    schema_errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ungrounded_citation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    verdict: Mapped[str] = mapped_column(String(16), nullable=False, default="RUNNING")
    rule_violations: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    duration_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    github_comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    github_sync_status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    github_sync_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    last_heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="eval_runs")
    dataset_version: Mapped[DatasetVersion] = relationship(back_populates="eval_runs")
    baseline_run: Mapped[EvalRun | None] = relationship(
        remote_side=[id], foreign_keys=[baseline_run_id]
    )
    superseded_by_run: Mapped[EvalRun | None] = relationship(
        remote_side=[id], foreign_keys=[superseded_by_run_id]
    )
    results: Mapped[list[EvalResult]] = relationship(
        back_populates="eval_run", cascade="all, delete-orphan"
    )


class EvalResult(Base):
    __tablename__ = "eval_results"
    __table_args__ = (
        UniqueConstraint("eval_run_id", "test_case_id", name="uq_eval_results_run_case"),
        CheckConstraint(
            "diff_status IN ('REGRESSED', 'IMPROVED', 'PASS', 'FAIL')",
            name="eval_results_diff_status_check",
        ),
        CheckConstraint("verdict IN ('PASS', 'FAIL')", name="eval_results_verdict_check"),
        CheckConstraint(
            "judge_source IN ('llm', 'heuristic')",
            name="eval_results_judge_source_check",
        ),
        CheckConstraint("latency_ms >= 0", name="eval_results_latency_nonneg"),
        CheckConstraint("judge_score BETWEEN 1.00 AND 5.00", name="eval_results_judge_score_range"),
        Index("idx_eval_results_run_diff", "eval_run_id", "diff_status"),
        Index("idx_eval_results_run_case_key", "eval_run_id", "case_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False
    )
    test_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("test_cases.id", ondelete="RESTRICT"), nullable=False
    )
    case_key: Mapped[str] = mapped_column(String(32), nullable=False)
    baseline_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("eval_results.id", ondelete="SET NULL"), nullable=True
    )

    diff_status: Mapped[str] = mapped_column(String(16), nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    chunking: Mapped[str] = mapped_column(String(80), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0.0)
    judge_score: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False)
    judge_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="heuristic", server_default="heuristic"
    )
    judge_rationale: Mapped[str] = mapped_column(Text, nullable=False)
    schema_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    schema_errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    provider_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    citation_grounded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    output: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    eval_run: Mapped[EvalRun] = relationship(back_populates="results")
    test_case: Mapped[TestCase] = relationship(back_populates="eval_results")
    baseline_result: Mapped[EvalResult | None] = relationship(
        remote_side=[id], foreign_keys=[baseline_result_id]
    )
