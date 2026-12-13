"""SQLAlchemy 2 ORM models for KubeSpot's PostgreSQL system of record."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db import Base

JSONVariant = JSON().with_variant(JSONB(), "postgresql")
EmbeddingVariant = JSON().with_variant(Vector(384), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Node(Base):
    __tablename__ = "nodes"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    internal_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ready: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    unschedulable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="Ready", nullable=False)
    roles: Mapped[str] = mapped_column(String(128), default="worker", nullable=False)
    kubelet_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cpu_allocatable_cores: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    memory_allocatable_mb: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    labels: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    taints: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class MetricSample(Base):
    __tablename__ = "metric_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_name: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    cpu_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cpu_1m_ago_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cpu_5m_avg_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_5m_avg_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ram_avail_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    pod_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unavailable_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="prometheus", nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Forecast(Base):
    __tablename__ = "forecasts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_name: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    target_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    horizon_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    predicted_cpu_pct: Mapped[float] = mapped_column(Float, nullable=False)
    predicted_memory_pct: Mapped[float] = mapped_column(Float, nullable=False)
    spare_cpu_pct: Mapped[float] = mapped_column(Float, nullable=False)
    spare_memory_mb: Mapped[float] = mapped_column(Float, nullable=False)
    model_name: Mapped[str] = mapped_column(String(32), default="xgboost", nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="real", nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ForecastEvaluation(Base):
    __tablename__ = "forecast_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    forecast_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("forecasts.id", ondelete="SET NULL"), nullable=True
    )
    node_name: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    target_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    model_name: Mapped[str] = mapped_column(String(32), default="xgboost", nullable=False)
    predicted_cpu_pct: Mapped[float] = mapped_column(Float, nullable=False)
    actual_cpu_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cpu_abs_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    predicted_memory_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_memory_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_abs_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="real", nullable=False)


class Workload(Base):
    __tablename__ = "workloads"
    __table_args__ = (UniqueConstraint("namespace", "name", name="uq_workloads_ns_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    namespace: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    uid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    node_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phase: Mapped[str] = mapped_column(String(32), default="Pending", nullable=False)
    ready: Mapped[str] = mapped_column(String(16), default="-", nullable=False)
    restarts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    scheduler_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workload_class: Mapped[str] = mapped_column(String(32), default="batch", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interruptible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    checkpointable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cpu_requested_cores: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    memory_requested_mb: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    labels: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    annotations: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Decision(Base):
    __tablename__ = "decisions"

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    pod_namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    pod_name: Mapped[str] = mapped_column(String(256), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    selected_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    winning_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    scoring_mode: Mapped[str] = mapped_column(String(32), default="ml", nullable=False)
    tie_break_rule: Mapped[str] = mapped_column(String(64), default="highest_score", nullable=False)
    safety_verdict: Mapped[str] = mapped_column(String(32), default="approved", nullable=False)
    safety_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list, nullable=False)
    filtered_out: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list, nullable=False)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)


class Action(Base):
    __tablename__ = "actions"

    action_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    decision_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    action_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    source_component: Mapped[str] = mapped_column(String(64), nullable=False)
    target_workload: Mapped[str] = mapped_column(String(256), nullable=False)
    target_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_resources: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, default="proposed", nullable=False)
    safety_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    safety_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    timeline: Mapped[list[dict[str, Any]]] = mapped_column(JSONVariant, default=list, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    actor: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="info", index=True, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="general", nullable=False)
    file_path: Mapped[str] = mapped_column(String(256), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class PolicyChunk(Base):
    __tablename__ = "policy_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    policy_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("policies.id", ondelete="CASCADE"), nullable=True
    )
    doc_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(256), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="policy", nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(EmbeddingVariant, nullable=False)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scenario_name: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scheduler_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    repeat_index: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    cpu_util_avg_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mem_util_avg_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    idle_capacity_used_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    deadline_miss_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    prod_scheduling_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    reclamation_time_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_cpu_mae: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_cpu_rmse: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_mem_mae: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_mem_rmse: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_metrics: Mapped[dict[str, Any]] = mapped_column(JSONVariant, default=dict, nullable=False)


class ClusterEvent(Base):
    __tablename__ = "cluster_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    namespace: Mapped[str] = mapped_column(String(128), default="default", nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), default="Normal", nullable=False)
    involved_object: Mapped[str] = mapped_column(String(256), nullable=False)
    reason: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="kubernetes", nullable=False)


class SafetyEvictionEvent(Base):
    __tablename__ = "safety_eviction_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    action_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workload: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    target_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
