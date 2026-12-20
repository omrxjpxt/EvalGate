"""Support nullable api_keys.project_id for operator keys and projects.display_name.

Revision ID: 20261220_0002
Revises: 20261204_0001
Create Date: 2026-12-20 15:52:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261220_0002"
down_revision: str | None = "20261204_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("display_name", sa.String(length=120), nullable=True),
    )
    op.alter_column(
        "api_keys",
        "project_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM api_keys WHERE project_id IS NULL")
    op.alter_column(
        "api_keys",
        "project_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.drop_column("projects", "display_name")
