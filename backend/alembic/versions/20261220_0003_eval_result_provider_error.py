"""Add nullable eval_results.provider_error column for redacted provider telemetry.

Revision ID: 20261220_0003
Revises: 20261220_0002
Create Date: 2026-12-20 16:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0003"
down_revision: str | None = "20261220_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "eval_results",
        sa.Column("provider_error", sa.String(length=512), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("eval_results", "provider_error")
