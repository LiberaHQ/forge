"""per-deployment serving controls

Revision ID: a6b93c1e4f20
Revises: f4a8d1c7e902
Create Date: 2026-12-03 12:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a6b93c1e4f20"
down_revision: str | None = "f4a8d1c7e902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deployments",
        sa.Column("serving_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("deployments", "serving_enabled")
