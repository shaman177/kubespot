"""Add safety_eviction_events table for restart-safe reclamation rate limits.

Revision ID: 0002_safety_eviction_events
Revises: 0001_initial_schema
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_safety_eviction_events"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "safety_eviction_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action_id", sa.String(64), nullable=True),
        sa.Column("workload", sa.String(256), nullable=False, server_default=""),
        sa.Column("target_node", sa.String(128), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
    )
    op.create_index(
        "ix_safety_eviction_events_created_at",
        "safety_eviction_events",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_safety_eviction_events_created_at", table_name="safety_eviction_events")
    op.drop_table("safety_eviction_events")
