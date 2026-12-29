"""Add eval_runs.critical_regressed_count for cross-surface verdict parity.

Revision ID: 20261229_0005
Revises: 20261220_0004
Create Date: 2026-12-29 23:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261229_0005"
down_revision: str | None = "20261220_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "eval_runs",
        sa.Column(
            "critical_regressed_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("eval_runs", "critical_regressed_count")
