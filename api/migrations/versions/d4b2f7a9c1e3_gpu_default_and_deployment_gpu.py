"""several GPUs per workspace: a default GPU, and the GPU each deployment is served on

Revision ID: d4b2f7a9c1e3
Revises: c3a9e1f4d2b7
Create Date: 2026-12-03 10:30:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4b2f7a9c1e3"
down_revision: str | None = "c3a9e1f4d2b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("gpu_rentals", sa.Column("is_default", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("deployments", sa.Column("gpu", sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column("deployments", "gpu")
    op.drop_column("gpu_rentals", "is_default")
