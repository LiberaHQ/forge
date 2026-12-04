"""serving switches per GPU

Revision ID: f4a8d1c7e902
Revises: e5c3a8b1d2f4
Create Date: 2026-12-03 11:16:00.000000
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4a8d1c7e902"
down_revision: str | None = "e5c3a8b1d2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "serving_switches",
        sa.Column("node_id", sa.String(length=100), server_default="default", nullable=False),
    )
    op.drop_constraint("serving_switches_pkey", "serving_switches", type_="primary")
    op.create_primary_key("pk_serving_switches", "serving_switches", ["org_id", "node_id"])

    op.execute(
        """
        UPDATE serving_switches sw
        SET node_id = COALESCE((
            SELECT r.target_name
            FROM gpu_rentals r
            WHERE r.org_id = sw.org_id AND r.status = 'ready' AND r.is_default
            LIMIT 1
        ), 'default')
        """
    )
    op.execute(
        """
        WITH active AS (
            SELECT * FROM serving_switches WHERE desired
        ),
        default_nodes AS (
            SELECT a.org_id, COALESCE(r.target_name, 'default') AS node_id
            FROM active a
            LEFT JOIN gpu_rentals r
              ON r.org_id = a.org_id AND r.status = 'ready' AND r.is_default
        ),
        deployment_nodes AS (
            SELECT DISTINCT a.org_id,
                CASE
                    WHEN d.gpu = 'shared' THEN 'default'
                    WHEN assigned.target_name IS NOT NULL THEN assigned.target_name
                    ELSE COALESCE(default_gpu.target_name, 'default')
                END AS node_id
            FROM active a
            JOIN projects p ON p.org_id = a.org_id
            JOIN deployments d ON d.project_id = p.id
            LEFT JOIN gpu_rentals default_gpu
              ON default_gpu.org_id = a.org_id
             AND default_gpu.status = 'ready'
             AND default_gpu.is_default
            LEFT JOIN gpu_rentals assigned
              ON assigned.org_id = a.org_id
             AND assigned.target_name = d.gpu
             AND assigned.status = 'ready'
        ),
        targets AS (
            SELECT org_id, node_id FROM default_nodes
            UNION
            SELECT org_id, node_id FROM deployment_nodes
        )
        INSERT INTO serving_switches (org_id, node_id, desired, changed_at, started_by, billed_at)
        SELECT DISTINCT t.org_id, t.node_id, true, a.changed_at, a.started_by,
            CASE WHEN t.node_id = 'default' THEN a.billed_at ELSE NULL END
        FROM targets t
        JOIN active a ON a.org_id = t.org_id
        WHERE t.node_id <> a.node_id
        ON CONFLICT (org_id, node_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM serving_switches a
        USING serving_switches b
        WHERE a.org_id = b.org_id
          AND (a.desired < b.desired OR (a.desired = b.desired AND a.node_id > b.node_id))
        """
    )
    op.drop_constraint("pk_serving_switches", "serving_switches", type_="primary")
    op.create_primary_key("serving_switches_pkey", "serving_switches", ["org_id"])
    op.drop_column("serving_switches", "node_id")
