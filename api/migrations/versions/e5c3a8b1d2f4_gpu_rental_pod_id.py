"""rented GPUs from a second source: its machines have text ids

Revision ID: e5c3a8b1d2f4
Revises: d4b2f7a9c1e3
Create Date: 2026-12-03 16:00:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5c3a8b1d2f4"
down_revision: str | None = "d4b2f7a9c1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("gpu_rentals", sa.Column("external_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("gpu_rentals", "external_id")
