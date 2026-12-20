"""Add eval_results.judge_source column to distinguish live LLM vs heuristic grading.

Revision ID: 20261220_0004
Revises: 20261220_0003
Create Date: 2026-12-20 16:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0004"
down_revision: str | None = "20261220_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "eval_results",
        sa.Column(
            "judge_source",
            sa.String(length=16),
            nullable=False,
            server_default="heuristic",
        ),
    )
    op.create_check_constraint(
        "eval_results_judge_source_check",
        "eval_results",
        "judge_source IN ('llm', 'heuristic')",
    )


def downgrade() -> None:
    op.drop_constraint("eval_results_judge_source_check", "eval_results", type_="check")
    op.drop_column("eval_results", "judge_source")
