"""Initial KubeSpot schema (12 tables + pgvector extension).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB() if is_pg else sa.JSON()
    vec_type = Vector(384) if is_pg else sa.JSON()

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "nodes",
        sa.Column("name", sa.String(128), primary_key=True),
        sa.Column("internal_ip", sa.String(64), nullable=True),
        sa.Column("ready", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("unschedulable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(32), nullable=False, server_default="Ready"),
        sa.Column("roles", sa.String(128), nullable=False, server_default="worker"),
        sa.Column("kubelet_version", sa.String(64), nullable=True),
        sa.Column("cpu_allocatable_cores", sa.Float(), nullable=False, server_default="0"),
        sa.Column("memory_allocatable_mb", sa.Float(), nullable=False, server_default="0"),
        sa.Column("labels", json_type, nullable=False),
        sa.Column("taints", json_type, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "metric_samples",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("node_name", sa.String(128), nullable=False, index=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("cpu_pct", sa.Float(), nullable=True),
        sa.Column("cpu_1m_ago_pct", sa.Float(), nullable=True),
        sa.Column("cpu_5m_avg_pct", sa.Float(), nullable=True),
        sa.Column("memory_pct", sa.Float(), nullable=True),
        sa.Column("memory_5m_avg_pct", sa.Float(), nullable=True),
        sa.Column("ram_avail_mb", sa.Float(), nullable=True),
        sa.Column("pod_count", sa.Integer(), nullable=True),
        sa.Column("unavailable_reason", sa.String(256), nullable=True),
        sa.Column("source", sa.String(32), nullable=False, server_default="prometheus"),
        sa.Column("correlation_id", sa.String(64), nullable=True),
    )

    op.create_table(
        "forecasts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("node_name", sa.String(128), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("target_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("horizon_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("predicted_cpu_pct", sa.Float(), nullable=False),
        sa.Column("predicted_memory_pct", sa.Float(), nullable=False),
        sa.Column("spare_cpu_pct", sa.Float(), nullable=False),
        sa.Column("spare_memory_mb", sa.Float(), nullable=False),
        sa.Column("model_name", sa.String(32), nullable=False),
        sa.Column("model_version", sa.String(64), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=True),
    )

    op.create_table(
        "forecast_evaluations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "forecast_id",
            sa.Integer(),
            sa.ForeignKey("forecasts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("node_name", sa.String(128), nullable=False, index=True),
        sa.Column("target_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("model_name", sa.String(32), nullable=False),
        sa.Column("predicted_cpu_pct", sa.Float(), nullable=False),
        sa.Column("actual_cpu_pct", sa.Float(), nullable=True),
        sa.Column("cpu_abs_error", sa.Float(), nullable=True),
        sa.Column("predicted_memory_pct", sa.Float(), nullable=True),
        sa.Column("actual_memory_pct", sa.Float(), nullable=True),
        sa.Column("memory_abs_error", sa.Float(), nullable=True),
        sa.Column("source", sa.String(32), nullable=False),
    )

    op.create_table(
        "workloads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("namespace", sa.String(128), nullable=False, index=True),
        sa.Column("name", sa.String(256), nullable=False, index=True),
        sa.Column("uid", sa.String(128), nullable=True),
        sa.Column("node_name", sa.String(128), nullable=True),
        sa.Column("phase", sa.String(32), nullable=False),
        sa.Column("ready", sa.String(16), nullable=False),
        sa.Column("restarts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("scheduler_name", sa.String(64), nullable=True),
        sa.Column("workload_class", sa.String(32), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("interruptible", sa.Boolean(), nullable=False),
        sa.Column("checkpointable", sa.Boolean(), nullable=False),
        sa.Column("cpu_requested_cores", sa.Float(), nullable=False),
        sa.Column("memory_requested_mb", sa.Float(), nullable=False),
        sa.Column("labels", json_type, nullable=False),
        sa.Column("annotations", json_type, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("namespace", "name", name="uq_workloads_ns_name"),
    )

    op.create_table(
        "decisions",
        sa.Column("decision_id", sa.String(64), primary_key=True),
        sa.Column("correlation_id", sa.String(64), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("pod_namespace", sa.String(128), nullable=False),
        sa.Column("pod_name", sa.String(256), nullable=False, index=True),
        sa.Column("status", sa.String(32), nullable=False, index=True),
        sa.Column("selected_node", sa.String(128), nullable=True),
        sa.Column("winning_score", sa.Float(), nullable=True),
        sa.Column("scoring_mode", sa.String(32), nullable=False),
        sa.Column("tie_break_rule", sa.String(64), nullable=False),
        sa.Column("safety_verdict", sa.String(32), nullable=False),
        sa.Column("safety_reason", sa.Text(), nullable=True),
        sa.Column("candidates", json_type, nullable=False),
        sa.Column("filtered_out", json_type, nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
    )

    op.create_table(
        "actions",
        sa.Column("action_id", sa.String(64), primary_key=True),
        sa.Column("correlation_id", sa.String(64), nullable=False, index=True),
        sa.Column("decision_id", sa.String(64), nullable=True, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action_type", sa.String(32), nullable=False, index=True),
        sa.Column("source_component", sa.String(64), nullable=False),
        sa.Column("target_workload", sa.String(256), nullable=False),
        sa.Column("target_node", sa.String(128), nullable=True),
        sa.Column("requested_resources", json_type, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, index=True),
        sa.Column("safety_reason_code", sa.String(64), nullable=True),
        sa.Column("safety_reason", sa.Text(), nullable=True),
        sa.Column("timeline", json_type, nullable=False),
    )

    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("correlation_id", sa.String(64), nullable=False, index=True),
        sa.Column("actor", sa.String(64), nullable=False, index=True),
        sa.Column("event_type", sa.String(64), nullable=False, index=True),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(128), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False, index=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", json_type, nullable=False),
    )

    op.create_table(
        "policies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("slug", sa.String(128), unique=True, nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("file_path", sa.String(256), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("meta", json_type, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "policy_chunks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "policy_id",
            sa.Integer(),
            sa.ForeignKey("policies.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("doc_id", sa.String(128), nullable=False, index=True),
        sa.Column("source", sa.String(256), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("meta", json_type, nullable=False),
        sa.Column("embedding", vec_type, nullable=False),
    )

    op.create_table(
        "evaluation_runs",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("scenario_name", sa.String(128), nullable=False, index=True),
        sa.Column("scheduler_type", sa.String(32), nullable=False, index=True),
        sa.Column("repeat_index", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cpu_util_avg_pct", sa.Float(), nullable=True),
        sa.Column("mem_util_avg_pct", sa.Float(), nullable=True),
        sa.Column("idle_capacity_used_pct", sa.Float(), nullable=True),
        sa.Column("deadline_miss_rate", sa.Float(), nullable=True),
        sa.Column("prod_scheduling_latency_ms", sa.Float(), nullable=True),
        sa.Column("reclamation_time_ms", sa.Float(), nullable=True),
        sa.Column("forecast_cpu_mae", sa.Float(), nullable=True),
        sa.Column("forecast_cpu_rmse", sa.Float(), nullable=True),
        sa.Column("forecast_mem_mae", sa.Float(), nullable=True),
        sa.Column("forecast_mem_rmse", sa.Float(), nullable=True),
        sa.Column("raw_metrics", json_type, nullable=False),
    )

    op.create_table(
        "cluster_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("namespace", sa.String(128), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("involved_object", sa.String(256), nullable=False),
        sa.Column("reason", sa.String(128), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    for table in (
        "cluster_events",
        "evaluation_runs",
        "policy_chunks",
        "policies",
        "audit_log",
        "actions",
        "decisions",
        "workloads",
        "forecast_evaluations",
        "forecasts",
        "metric_samples",
        "nodes",
    ):
        op.drop_table(table)
