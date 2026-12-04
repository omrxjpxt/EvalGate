"""Initial EvalGate schema with 8 core tables and design-review guards.

Revision ID: 20261204_0001
Revises:
Create Date: 2026-12-04 00:01:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261204_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')

    op.create_table(
        "projects",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(length=160), nullable=False),
        sa.Column("org", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("default_branch", sa.String(length=120), nullable=False, server_default="main"),
        sa.Column("active_suite_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("github_installation_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_projects"),
        sa.UniqueConstraint("slug", name="uq_projects_slug"),
    )
    op.create_index("idx_projects_org_name", "projects", ["org", "name"], unique=False)

    op.create_table(
        "api_keys",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("key_prefix", sa.String(length=20), nullable=False),
        sa.Column("key_salt", sa.LargeBinary(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "scopes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text(
                '\'["runs:read","runs:write","suites:read","suites:write","policy:read","policy:write"]\'::jsonb'
            ),
            nullable=False,
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_api_keys_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_api_keys"),
        sa.UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
    )
    op.create_index(
        "idx_api_keys_prefix_active",
        "api_keys",
        ["key_prefix"],
        unique=False,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index("idx_api_keys_project_id", "api_keys", ["project_id"], unique=False)

    op.create_table(
        "suites",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_suites_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_suites"),
        sa.UniqueConstraint("project_id", "slug", name="uq_suites_project_slug"),
    )

    op.create_foreign_key(
        "fk_projects_active_suite_id",
        "projects",
        "suites",
        ["active_suite_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "dataset_versions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("suite_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("case_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("created_by", sa.String(length=120), server_default="system", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("case_count >= 0", name="ck_dataset_versions_case_count_nonneg"),
        sa.ForeignKeyConstraint(
            ["suite_id"],
            ["suites.id"],
            name="fk_dataset_versions_suite_id_suites",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_dataset_versions"),
        sa.UniqueConstraint("suite_id", "version", name="uq_dataset_versions_suite_version"),
    )
    op.create_index(
        "uq_dataset_versions_single_active",
        "dataset_versions",
        ["suite_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )

    op.create_table(
        "test_cases",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("dataset_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_key", sa.String(length=32), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("weight", sa.String(length=16), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("context_hint", sa.String(length=255), server_default="src/", nullable=False),
        sa.Column(
            "expected_facts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("contract_type", sa.String(length=32), nullable=False),
        sa.Column("json_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rubric", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category IN ('citations', 'json-schema', 'security', 'rag-grounding', 'refactor')",
            name="ck_test_cases_test_cases_category_check",
        ),
        sa.CheckConstraint(
            "weight IN ('Critical', 'Standard')",
            name="ck_test_cases_test_cases_weight_check",
        ),
        sa.CheckConstraint(
            "contract_type IN ('JSON Schema', 'Grounded Prose', 'Code Patch')",
            name="ck_test_cases_test_cases_contract_type_check",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name="fk_test_cases_dataset_version_id_dataset_versions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_test_cases"),
        sa.UniqueConstraint("dataset_version_id", "case_key", name="uq_test_cases_version_key"),
    )
    op.create_index(
        "idx_test_cases_version_order",
        "test_cases",
        ["dataset_version_id", "sort_order"],
        unique=False,
    )
    op.create_index(
        "idx_test_cases_category",
        "test_cases",
        ["dataset_version_id", "category"],
        unique=False,
    )

    op.create_table(
        "gate_policies",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "min_pass_rate_pct",
            sa.Numeric(precision=5, scale=2),
            server_default="95.00",
            nullable=False,
        ),
        sa.Column(
            "max_pass_drop_pct",
            sa.Numeric(precision=5, scale=2),
            server_default="2.00",
            nullable=False,
        ),
        sa.Column(
            "min_avg_judge_score",
            sa.Numeric(precision=3, scale=2),
            server_default="4.00",
            nullable=False,
        ),
        sa.Column(
            "block_on_critical_regression",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("p95_latency_ceiling_ms", sa.Integer(), server_default="1000", nullable=False),
        sa.Column(
            "max_cost_increase_pct",
            sa.Numeric(precision=6, scale=2),
            server_default="15.00",
            nullable=False,
        ),
        sa.Column(
            "strict_json_schema", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "require_grounded_citations",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("protected_branch", sa.String(length=120), server_default="main", nullable=False),
        sa.Column(
            "status_check_context",
            sa.String(length=160),
            server_default="evalgate / codebase-ai-core",
            nullable=False,
        ),
        sa.Column(
            "trigger_events",
            sa.String(length=255),
            server_default="pull_request (opened, synchronize, reopened)",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "min_pass_rate_pct BETWEEN 0 AND 100", name="ck_gate_policies_min_pass_rate_pct_range"
        ),
        sa.CheckConstraint(
            "max_pass_drop_pct BETWEEN 0 AND 100", name="ck_gate_policies_max_pass_drop_pct_range"
        ),
        sa.CheckConstraint(
            "min_avg_judge_score BETWEEN 1 AND 5", name="ck_gate_policies_min_avg_judge_score_range"
        ),
        sa.CheckConstraint(
            "p95_latency_ceiling_ms >= 100", name="ck_gate_policies_p95_latency_ceiling_min"
        ),
        sa.CheckConstraint(
            "max_cost_increase_pct >= 0", name="ck_gate_policies_max_cost_increase_pct_nonneg"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_gate_policies_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_gate_policies"),
        sa.UniqueConstraint("project_id", name="uq_gate_policies_project_id"),
    )

    op.create_table(
        "eval_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(length=64), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("baseline_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("superseded_by_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("branch", sa.String(length=160), nullable=False),
        sa.Column("commit_sha", sa.String(length=40), nullable=False),
        sa.Column("author", sa.String(length=120), nullable=False),
        sa.Column("baseline_branch", sa.String(length=120), server_default="main", nullable=False),
        sa.Column("baseline_sha", sa.String(length=40), server_default="", nullable=False),
        sa.Column("provider", sa.String(length=32), server_default="gemini", nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("chunking", sa.String(length=80), nullable=False),
        sa.Column("suite_version", sa.String(length=32), nullable=False),
        sa.Column("target_url", sa.Text(), nullable=True),
        sa.Column("total_cases", sa.Integer(), nullable=False),
        sa.Column("evaluated_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("passed_cases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("regressed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("improved_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "pass_rate", sa.Numeric(precision=5, scale=2), server_default="0.0", nullable=False
        ),
        sa.Column("pass_rate_delta", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("p95_latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("p95_latency_delta_ms", sa.Integer(), nullable=True),
        sa.Column(
            "cost_usd", sa.Numeric(precision=10, scale=4), server_default="0.0000", nullable=False
        ),
        sa.Column("cost_delta_usd", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("cost_delta_pct", sa.Numeric(precision=7, scale=2), nullable=True),
        sa.Column(
            "avg_judge_score",
            sa.Numeric(precision=4, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column("schema_errors", sa.Integer(), server_default="0", nullable=False),
        sa.Column("ungrounded_citation_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("verdict", sa.String(length=16), server_default="RUNNING", nullable=False),
        sa.Column(
            "rule_violations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("duration_sec", sa.Integer(), server_default="0", nullable=False),
        sa.Column("github_comment_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "github_sync_status", sa.String(length=24), server_default="pending", nullable=False
        ),
        sa.Column("github_sync_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "last_heartbeat_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "verdict IN ('PASS', 'FAIL', 'RUNNING', 'CANCELLED')",
            name="ck_eval_runs_eval_runs_verdict_check",
        ),
        sa.CheckConstraint(
            "github_sync_status IN ('pending', 'synced', 'dry_run', 'skipped_stale', 'failed')",
            name="ck_eval_runs_eval_runs_github_sync_status_check",
        ),
        sa.ForeignKeyConstraint(
            ["baseline_run_id"],
            ["eval_runs.id"],
            name="fk_eval_runs_baseline_run_id_eval_runs",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_run_id"],
            ["eval_runs.id"],
            name="fk_eval_runs_superseded_by_run_id_eval_runs",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_version_id"],
            ["dataset_versions.id"],
            name="fk_eval_runs_dataset_version_id_dataset_versions",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_eval_runs_project_id_projects",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_runs"),
    )
    op.create_index(
        "uq_eval_runs_project_slug",
        "eval_runs",
        ["project_id", "slug"],
        unique=True,
        postgresql_where=sa.text("slug IS NOT NULL"),
    )
    op.create_index(
        "idx_eval_runs_project_created",
        "eval_runs",
        ["project_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_eval_runs_project_verdict",
        "eval_runs",
        ["project_id", "verdict", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_eval_runs_project_branch_verdict",
        "eval_runs",
        ["project_id", "branch", "verdict", sa.text("completed_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_eval_runs_pr_created",
        "eval_runs",
        ["project_id", "pr_number", sa.text("created_at DESC")],
        unique=False,
        postgresql_where=sa.text("pr_number IS NOT NULL"),
    )
    op.create_index(
        "idx_eval_runs_stale_heartbeat",
        "eval_runs",
        ["last_heartbeat_at"],
        unique=False,
        postgresql_where=sa.text("verdict = 'RUNNING'"),
    )
    op.create_index(
        "uq_eval_runs_active_dedup",
        "eval_runs",
        ["project_id", "commit_sha", "dataset_version_id", "model", "chunking"],
        unique=True,
        postgresql_where=sa.text("verdict = 'RUNNING'"),
    )

    op.create_table(
        "eval_results",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("eval_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("test_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("case_key", sa.String(length=32), nullable=False),
        sa.Column("baseline_result_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("diff_status", sa.String(length=16), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("chunking", sa.String(length=80), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=10, scale=4), server_default="0.0000", nullable=False
        ),
        sa.Column("judge_score", sa.Numeric(precision=3, scale=2), nullable=False),
        sa.Column("judge_rationale", sa.Text(), nullable=False),
        sa.Column("schema_valid", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "schema_errors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "citation_grounded", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("output", sa.Text(), nullable=False),
        sa.Column("retrieved_chunks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completion_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "diff_status IN ('REGRESSED', 'IMPROVED', 'PASS', 'FAIL')",
            name="ck_eval_results_eval_results_diff_status_check",
        ),
        sa.CheckConstraint(
            "verdict IN ('PASS', 'FAIL')",
            name="ck_eval_results_eval_results_verdict_check",
        ),
        sa.CheckConstraint("latency_ms >= 0", name="ck_eval_results_eval_results_latency_nonneg"),
        sa.CheckConstraint(
            "judge_score BETWEEN 1.00 AND 5.00",
            name="ck_eval_results_eval_results_judge_score_range",
        ),
        sa.ForeignKeyConstraint(
            ["baseline_result_id"],
            ["eval_results.id"],
            name="fk_eval_results_baseline_result_id_eval_results",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["eval_run_id"],
            ["eval_runs.id"],
            name="fk_eval_results_eval_run_id_eval_runs",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["test_case_id"],
            ["test_cases.id"],
            name="fk_eval_results_test_case_id_test_cases",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_eval_results"),
        sa.UniqueConstraint("eval_run_id", "test_case_id", name="uq_eval_results_run_case"),
    )
    op.create_index(
        "idx_eval_results_run_diff", "eval_results", ["eval_run_id", "diff_status"], unique=False
    )
    op.create_index(
        "idx_eval_results_run_case_key", "eval_results", ["eval_run_id", "case_key"], unique=False
    )


def downgrade() -> None:
    op.drop_constraint("fk_projects_active_suite_id", "projects", type_="foreignkey")
    op.drop_table("eval_results")
    op.drop_table("eval_runs")
    op.drop_table("gate_policies")
    op.drop_table("test_cases")
    op.drop_table("dataset_versions")
    op.drop_table("suites")
    op.drop_table("api_keys")
    op.drop_table("projects")
