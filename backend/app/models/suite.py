from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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
    from app.models.eval import EvalResult, EvalRun
    from app.models.project import Project


class Suite(Base):
    __tablename__ = "suites"
    __table_args__ = (UniqueConstraint("project_id", "slug", name="uq_suites_project_slug"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="suites", foreign_keys=[project_id])
    versions: Mapped[list[DatasetVersion]] = relationship(
        back_populates="suite", cascade="all, delete-orphan"
    )


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("suite_id", "version", name="uq_dataset_versions_suite_version"),
        CheckConstraint("case_count >= 0", name="case_count_nonneg"),
        Index(
            "uq_dataset_versions_single_active",
            "suite_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suites.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    suite: Mapped[Suite] = relationship(back_populates="versions")
    test_cases: Mapped[list[TestCase]] = relationship(
        back_populates="dataset_version", cascade="all, delete-orphan"
    )
    eval_runs: Mapped[list[EvalRun]] = relationship(back_populates="dataset_version")


class TestCase(Base):
    __test__ = False
    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint("dataset_version_id", "case_key", name="uq_test_cases_version_key"),
        CheckConstraint(
            "category IN ('citations', 'json-schema', 'security', 'rag-grounding', 'refactor')",
            name="test_cases_category_check",
        ),
        CheckConstraint("weight IN ('Critical', 'Standard')", name="test_cases_weight_check"),
        CheckConstraint(
            "contract_type IN ('JSON Schema', 'Grounded Prose', 'Code Patch')",
            name="test_cases_contract_type_check",
        ),
        Index("idx_test_cases_version_order", "dataset_version_id", "sort_order"),
        Index("idx_test_cases_category", "dataset_version_id", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_versions.id", ondelete="CASCADE"), nullable=False
    )
    case_key: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    weight: Mapped[str] = mapped_column(String(16), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    context_hint: Mapped[str] = mapped_column(String(255), nullable=False, default="src/")
    expected_facts: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    contract_type: Mapped[str] = mapped_column(String(32), nullable=False)
    json_schema: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    rubric: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    dataset_version: Mapped[DatasetVersion] = relationship(back_populates="test_cases")
    eval_results: Mapped[list[EvalResult]] = relationship(back_populates="test_case")
