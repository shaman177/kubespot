"""Pydantic v2 contracts for Backend public and internal APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class NodeSyncItem(BaseModel):
    name: str
    internal_ip: str | None = None
    ready: bool = True
    unschedulable: bool = False
    status: str = "Ready"
    roles: str = "worker"
    kubelet_version: str | None = None
    cpu_allocatable_cores: float = 0.0
    memory_allocatable_mb: float = 0.0
    labels: dict[str, Any] = Field(default_factory=dict)
    taints: list[dict[str, Any]] = Field(default_factory=list)


class NodeSyncRequest(BaseModel):
    nodes: list[NodeSyncItem]


class WorkloadSyncItem(BaseModel):
    namespace: str
    name: str
    uid: str | None = None
    node_name: str | None = None
    phase: str = "Pending"
    ready: str = "-"
    restarts: int = 0
    scheduler_name: str | None = None
    workload_class: str = "batch"
    priority: int = 10
    deadline_at: datetime | None = None
    interruptible: bool = True
    checkpointable: bool = False
    cpu_requested_cores: float = 0.0
    memory_requested_mb: float = 0.0
    labels: dict[str, Any] = Field(default_factory=dict)
    annotations: dict[str, Any] = Field(default_factory=dict)


class WorkloadSyncRequest(BaseModel):
    workloads: list[WorkloadSyncItem]
    replace_all: bool = True


class MetricSampleIn(BaseModel):
    node_name: str
    ts: datetime | None = None
    cpu_pct: float | None = None
    cpu_1m_ago_pct: float | None = None
    cpu_5m_avg_pct: float | None = None
    memory_pct: float | None = None
    memory_5m_avg_pct: float | None = None
    ram_avail_mb: float | None = None
    pod_count: int | None = None
    unavailable_reason: str | None = None
    source: str = "prometheus"
    correlation_id: str | None = None


class MetricBatchIn(BaseModel):
    samples: list[MetricSampleIn]


class ClusterEventIn(BaseModel):
    ts: datetime | None = None
    namespace: str = "default"
    event_type: str = "Normal"
    involved_object: str
    reason: str
    message: str
    source: str = "kubernetes"


class ClusterEventBatchIn(BaseModel):
    events: list[ClusterEventIn]


class ForecastIn(BaseModel):
    node_name: str
    created_at: datetime | None = None
    target_at: datetime
    horizon_seconds: int = 300
    predicted_cpu_pct: float
    predicted_memory_pct: float
    spare_cpu_pct: float
    spare_memory_mb: float
    model_name: str = "xgboost"
    model_version: str = "xgboost-v2"
    source: str = "real"
    correlation_id: str | None = None


class ForecastEvaluationIn(BaseModel):
    forecast_id: int | None = None
    node_name: str
    target_at: datetime
    evaluated_at: datetime | None = None
    model_name: str = "xgboost"
    predicted_cpu_pct: float
    actual_cpu_pct: float | None = None
    cpu_abs_error: float | None = None
    predicted_memory_pct: float | None = None
    actual_memory_pct: float | None = None
    memory_abs_error: float | None = None
    source: str = "real"


class DecisionIn(BaseModel):
    decision_id: str
    correlation_id: str
    created_at: datetime | None = None
    pod_namespace: str
    pod_name: str
    status: str
    selected_node: str | None = None
    winning_score: float | None = None
    scoring_mode: str = "ml"
    tie_break_rule: str = "highest_score"
    safety_verdict: str = "approved"
    safety_reason: str | None = None
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    filtered_out: list[dict[str, Any]] = Field(default_factory=list)
    duration_ms: float | None = None
    explanation: str | None = None


class ActionIn(BaseModel):
    action_id: str
    correlation_id: str
    decision_id: str | None = None
    action_type: Literal["schedule", "reclaim", "admit"]
    source_component: str
    target_workload: str
    target_node: str | None = None
    requested_resources: dict[str, Any] = Field(default_factory=dict)
    status: Literal[
        "proposed", "validated", "approved", "rejected", "executed", "failed"
    ] = "proposed"
    safety_reason_code: str | None = None
    safety_reason: str | None = None
    timeline: list[dict[str, Any]] = Field(default_factory=list)


class ActionUpdateIn(BaseModel):
    status: Literal[
        "proposed", "validated", "approved", "rejected", "executed", "failed"
    ]
    safety_reason_code: str | None = None
    safety_reason: str | None = None
    timeline_step: dict[str, Any] | None = None


class AuditLogIn(BaseModel):
    correlation_id: str
    actor: str
    event_type: str
    entity_type: str
    entity_id: str
    severity: Literal["info", "warn", "error", "ok"] = "info"
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class PolicyChunkIn(BaseModel):
    doc_id: str
    source: str
    kind: str = "policy"
    chunk_index: int = 0
    content: str
    meta: dict[str, Any] = Field(default_factory=dict)
    embedding: list[float]


class PolicyIn(BaseModel):
    slug: str
    title: str
    category: str = "general"
    file_path: str
    content_hash: str
    content: str
    meta: dict[str, Any] = Field(default_factory=dict)
    chunks: list[PolicyChunkIn] = Field(default_factory=list)


class PolicySyncRequest(BaseModel):
    policies: list[PolicyIn] = Field(default_factory=list)
    decision_chunks: list[PolicyChunkIn] = Field(default_factory=list)


class EvaluationRunIn(BaseModel):
    run_id: str
    scenario_name: str
    scheduler_type: Literal["default", "kubespot"]
    repeat_index: int = 1
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cpu_util_avg_pct: float | None = None
    mem_util_avg_pct: float | None = None
    idle_capacity_used_pct: float | None = None
    deadline_miss_rate: float | None = None
    prod_scheduling_latency_ms: float | None = None
    reclamation_time_ms: float | None = None
    forecast_cpu_mae: float | None = None
    forecast_cpu_rmse: float | None = None
    forecast_mem_mae: float | None = None
    forecast_mem_rmse: float | None = None
    raw_metrics: dict[str, Any] = Field(default_factory=dict)


class AssistantQueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    decision_id: str | None = None
    backend: str | None = None


class TerminalEventIn(BaseModel):
    event_id: str | None = None
    ts: str | None = None
    category: str = "WATCH"
    source: str = "controller"
    workload: str = "-"
    node: str = "-"
    operation: str = "-"
    outcome: str = "-"
    correlation_id: str = "-"
    message: str = ""
