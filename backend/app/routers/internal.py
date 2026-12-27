"""Token-protected /internal/v1 ingestion endpoints (single writer to PostgreSQL)."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app import db as backend_db
from backend.app.db import get_db
from backend.app.models import (
    Action,
    AuditLog,
    ClusterEvent,
    Decision,
    EvaluationRun,
    Forecast,
    ForecastEvaluation,
    MetricSample,
    Node,
    Policy,
    PolicyChunk,
    Workload,
)
from backend.app.schemas import (
    ActionIn,
    ActionUpdateIn,
    AuditLogIn,
    ClusterEventBatchIn,
    DecisionIn,
    EvaluationRunIn,
    ForecastEvaluationIn,
    ForecastIn,
    MetricBatchIn,
    NodeSyncRequest,
    PolicySyncRequest,
    TerminalEventIn,
    WorkloadSyncRequest,
)
from backend.app.sse import broker
from backend.app.terminal import terminal_buffer
from kubespot_common.config import settings
from kubespot_common.observability import error_payload
from services.safety.engine import DatabaseEvictionRateStore, SafetyEngine

DbSession = Annotated[Session, Depends(get_db)]

_db_safety_engine: SafetyEngine | None = None


def get_db_safety_engine() -> SafetyEngine:
    global _db_safety_engine
    if _db_safety_engine is None:
        _db_safety_engine = SafetyEngine(
            eviction_store=DatabaseEvictionRateStore(lambda: backend_db.SessionLocal())
        )
    return _db_safety_engine


def require_internal_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail=error_payload("unauthorized", "Missing internal bearer token"),
        )
    token = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token, settings.internal_token):
        raise HTTPException(
            status_code=403,
            detail=error_payload("forbidden", "Invalid internal bearer token"),
        )


router = APIRouter(
    prefix="/internal/v1",
    tags=["internal"],
    dependencies=[Depends(require_internal_token)],
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@router.post("/nodes/sync")
def sync_nodes(payload: NodeSyncRequest, db: DbSession) -> dict[str, Any]:
    now = _utcnow()
    for item in payload.nodes:
        existing = db.get(Node, item.name)
        if existing is None:
            existing = Node(name=item.name)
            db.add(existing)
        existing.internal_ip = item.internal_ip
        existing.ready = item.ready
        existing.unschedulable = item.unschedulable
        existing.status = item.status
        existing.roles = item.roles
        existing.kubelet_version = item.kubelet_version
        existing.cpu_allocatable_cores = item.cpu_allocatable_cores
        existing.memory_allocatable_mb = item.memory_allocatable_mb
        existing.labels = item.labels
        existing.taints = item.taints
        existing.updated_at = now
    db.commit()
    broker.publish("nodes", {"count": len(payload.nodes)})
    return {"synced": len(payload.nodes)}


@router.post("/workloads/sync")
def sync_workloads(
    payload: WorkloadSyncRequest, db: DbSession
) -> dict[str, Any]:
    now = _utcnow()
    seen: set[tuple[str, str]] = set()
    for item in payload.workloads:
        seen.add((item.namespace, item.name))
        existing = db.scalar(
            select(Workload).where(
                Workload.namespace == item.namespace, Workload.name == item.name
            )
        )
        if existing is None:
            existing = Workload(namespace=item.namespace, name=item.name)
            db.add(existing)
        existing.uid = item.uid
        existing.node_name = item.node_name
        existing.phase = item.phase
        existing.ready = item.ready
        existing.restarts = item.restarts
        existing.scheduler_name = item.scheduler_name
        existing.workload_class = item.workload_class
        existing.priority = item.priority
        existing.deadline_at = item.deadline_at
        existing.interruptible = item.interruptible
        existing.checkpointable = item.checkpointable
        existing.cpu_requested_cores = item.cpu_requested_cores
        existing.memory_requested_mb = item.memory_requested_mb
        existing.labels = item.labels
        existing.annotations = item.annotations
        existing.updated_at = now

    if payload.replace_all:
        existing_rows = db.scalars(select(Workload)).all()
        for row in existing_rows:
            if (row.namespace, row.name) not in seen:
                db.delete(row)

    db.commit()
    broker.publish("workloads", {"count": len(payload.workloads)})
    return {"synced": len(payload.workloads)}


@router.post("/metrics")
def ingest_metrics(payload: MetricBatchIn, db: DbSession) -> dict[str, Any]:
    rows = []
    for item in payload.samples:
        row = MetricSample(
            node_name=item.node_name,
            ts=item.ts or _utcnow(),
            cpu_pct=item.cpu_pct,
            cpu_1m_ago_pct=item.cpu_1m_ago_pct,
            cpu_5m_avg_pct=item.cpu_5m_avg_pct,
            memory_pct=item.memory_pct,
            memory_5m_avg_pct=item.memory_5m_avg_pct,
            ram_avail_mb=item.ram_avail_mb,
            pod_count=item.pod_count,
            unavailable_reason=item.unavailable_reason,
            source=item.source,
            correlation_id=item.correlation_id,
        )
        db.add(row)
        rows.append(row)
    db.commit()
    broker.publish(
        "metric",
        {
            "count": len(rows),
            "nodes": [r.node_name for r in rows],
        },
    )
    return {"inserted": len(rows)}


@router.post("/events")
def ingest_events(
    payload: ClusterEventBatchIn, db: DbSession
) -> dict[str, Any]:
    for item in payload.events:
        db.add(
            ClusterEvent(
                ts=item.ts or _utcnow(),
                namespace=item.namespace,
                event_type=item.event_type,
                involved_object=item.involved_object,
                reason=item.reason,
                message=item.message,
                source=item.source,
            )
        )
    db.commit()
    if payload.events:
        broker.publish("event", {"count": len(payload.events)})
    return {"inserted": len(payload.events)}


@router.post("/forecasts")
def ingest_forecast(payload: ForecastIn, db: DbSession) -> dict[str, Any]:
    row = Forecast(
        node_name=payload.node_name,
        created_at=payload.created_at or _utcnow(),
        target_at=payload.target_at,
        horizon_seconds=payload.horizon_seconds,
        predicted_cpu_pct=payload.predicted_cpu_pct,
        predicted_memory_pct=payload.predicted_memory_pct,
        spare_cpu_pct=payload.spare_cpu_pct,
        spare_memory_mb=payload.spare_memory_mb,
        model_name=payload.model_name,
        model_version=payload.model_version,
        source=payload.source,
        correlation_id=payload.correlation_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    broker.publish(
        "forecast",
        {
            "id": row.id,
            "node_name": row.node_name,
            "predicted_cpu_pct": row.predicted_cpu_pct,
            "predicted_memory_pct": row.predicted_memory_pct,
            "model_name": row.model_name,
            "source": row.source,
        },
    )
    return {"id": row.id}


@router.post("/forecast-evaluations")
def ingest_forecast_evaluation(
    payload: ForecastEvaluationIn, db: DbSession
) -> dict[str, Any]:
    row = ForecastEvaluation(
        forecast_id=payload.forecast_id,
        node_name=payload.node_name,
        target_at=payload.target_at,
        evaluated_at=payload.evaluated_at or _utcnow(),
        model_name=payload.model_name,
        predicted_cpu_pct=payload.predicted_cpu_pct,
        actual_cpu_pct=payload.actual_cpu_pct,
        cpu_abs_error=payload.cpu_abs_error,
        predicted_memory_pct=payload.predicted_memory_pct,
        actual_memory_pct=payload.actual_memory_pct,
        memory_abs_error=payload.memory_abs_error,
        source=payload.source,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    broker.publish(
        "evaluation",
        {"id": row.id, "node_name": row.node_name, "model_name": row.model_name},
    )
    return {"id": row.id}


@router.post("/decisions")
def ingest_decision(payload: DecisionIn, db: DbSession) -> dict[str, Any]:
    existing = db.get(Decision, payload.decision_id)
    if existing is None:
        existing = Decision(decision_id=payload.decision_id)
        db.add(existing)
    existing.correlation_id = payload.correlation_id
    existing.created_at = payload.created_at or _utcnow()
    existing.pod_namespace = payload.pod_namespace
    existing.pod_name = payload.pod_name
    existing.status = payload.status
    existing.selected_node = payload.selected_node
    existing.winning_score = payload.winning_score
    existing.scoring_mode = payload.scoring_mode
    existing.tie_break_rule = payload.tie_break_rule
    existing.safety_verdict = payload.safety_verdict
    existing.safety_reason = payload.safety_reason
    existing.candidates = payload.candidates
    existing.filtered_out = payload.filtered_out
    existing.duration_ms = payload.duration_ms
    existing.explanation = payload.explanation

    severity = "ok" if payload.status == "scheduled" else (
        "warn" if payload.status in ("dry_run", "rejected") else "error"
    )
    message = (
        f"Pod {payload.pod_namespace}/{payload.pod_name} {payload.status}"
        + (f" on {payload.selected_node}" if payload.selected_node else "")
        + (f" (score {payload.winning_score:.2f}, mode={payload.scoring_mode})" if payload.winning_score is not None else "")
    )
    db.add(
        AuditLog(
            correlation_id=payload.correlation_id,
            actor="scheduler",
            event_type=f"decision.{payload.status}",
            entity_type="pod",
            entity_id=f"{payload.pod_namespace}/{payload.pod_name}",
            severity=severity,
            message=message,
            details={
                "decision_id": payload.decision_id,
                "selected_node": payload.selected_node,
                "winning_score": payload.winning_score,
                "scoring_mode": payload.scoring_mode,
                "safety_verdict": payload.safety_verdict,
            },
        )
    )
    db.commit()
    broker.publish(
        "decision",
        {
            "decision_id": payload.decision_id,
            "pod": f"{payload.pod_namespace}/{payload.pod_name}",
            "status": payload.status,
            "selected_node": payload.selected_node,
            "winning_score": payload.winning_score,
            "scoring_mode": payload.scoring_mode,
        },
    )
    return {"decision_id": payload.decision_id}


@router.post("/actions")
def create_action(payload: ActionIn, db: DbSession) -> dict[str, Any]:
    now = _utcnow()
    row = db.get(Action, payload.action_id)
    if row is None:
        row = Action(action_id=payload.action_id, created_at=now)
        db.add(row)
    row.correlation_id = payload.correlation_id
    row.decision_id = payload.decision_id
    row.updated_at = now
    row.action_type = payload.action_type
    row.source_component = payload.source_component
    row.target_workload = payload.target_workload
    row.target_node = payload.target_node
    row.requested_resources = payload.requested_resources
    row.status = payload.status
    row.safety_reason_code = payload.safety_reason_code
    row.safety_reason = payload.safety_reason
    row.timeline = payload.timeline or [
        {"step": payload.status, "ts": now.isoformat(), "detail": payload.safety_reason or ""}
    ]

    db.add(
        AuditLog(
            correlation_id=payload.correlation_id,
            actor=payload.source_component,
            event_type=f"action.{payload.action_type}.{payload.status}",
            entity_type="action",
            entity_id=payload.action_id,
            severity="error" if payload.status in ("rejected", "failed") else "info",
            message=f"{payload.action_type} for {payload.target_workload} -> {payload.status}",
            details={
                "target_node": payload.target_node,
                "safety_reason_code": payload.safety_reason_code,
                "safety_reason": payload.safety_reason,
            },
        )
    )
    db.commit()
    broker.publish(
        "action",
        {
            "action_id": payload.action_id,
            "action_type": payload.action_type,
            "status": payload.status,
            "target_workload": payload.target_workload,
            "target_node": payload.target_node,
        },
    )
    return {"action_id": payload.action_id, "status": payload.status}


@router.patch("/actions/{action_id}")
def update_action(
    action_id: str, payload: ActionUpdateIn, db: DbSession
) -> dict[str, Any]:
    row = db.get(Action, action_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=error_payload("not_found", f"Action {action_id!r} not found"),
        )
    now = _utcnow()
    row.status = payload.status
    row.updated_at = now
    if payload.safety_reason_code is not None:
        row.safety_reason_code = payload.safety_reason_code
    if payload.safety_reason is not None:
        row.safety_reason = payload.safety_reason

    timeline = list(row.timeline or [])
    if payload.timeline_step is not None:
        step = dict(payload.timeline_step)
        step.setdefault("ts", now.isoformat())
        timeline.append(step)
    else:
        timeline.append(
            {
                "step": payload.status,
                "ts": now.isoformat(),
                "detail": payload.safety_reason or "",
            }
        )
    row.timeline = timeline

    db.add(
        AuditLog(
            correlation_id=row.correlation_id,
            actor=row.source_component,
            event_type=f"action.{row.action_type}.{payload.status}",
            entity_type="action",
            entity_id=action_id,
            severity="ok"
            if payload.status in ("approved", "executed")
            else ("error" if payload.status in ("rejected", "failed") else "info"),
            message=f"Action {action_id} ({row.action_type} on {row.target_workload}) -> {payload.status}",
            details={
                "safety_reason_code": row.safety_reason_code,
                "safety_reason": row.safety_reason,
            },
        )
    )
    db.commit()
    broker.publish(
        "action",
        {
            "action_id": action_id,
            "action_type": row.action_type,
            "status": row.status,
            "target_workload": row.target_workload,
            "target_node": row.target_node,
        },
    )
    return {"action_id": action_id, "status": row.status}


@router.post("/audit")
def append_audit(payload: AuditLogIn, db: DbSession) -> dict[str, Any]:
    row = AuditLog(
        correlation_id=payload.correlation_id,
        actor=payload.actor,
        event_type=payload.event_type,
        entity_type=payload.entity_type,
        entity_id=payload.entity_id,
        severity=payload.severity,
        message=payload.message,
        details=payload.details,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": row.id}


@router.post("/policies/sync")
def sync_policies(
    payload: PolicySyncRequest, db: DbSession
) -> dict[str, Any]:
    now = _utcnow()
    upserted_policies = 0
    upserted_chunks = 0
    for pol in payload.policies:
        row = db.scalar(select(Policy).where(Policy.slug == pol.slug))
        if row is None:
            row = Policy(slug=pol.slug)
            db.add(row)
        row.title = pol.title
        row.category = pol.category
        row.file_path = pol.file_path
        row.content_hash = pol.content_hash
        row.content = pol.content
        row.meta = pol.meta
        row.updated_at = now
        db.flush()
        upserted_policies += 1

        db.execute(delete(PolicyChunk).where(PolicyChunk.policy_id == row.id))
        for ch in pol.chunks:
            db.add(
                PolicyChunk(
                    policy_id=row.id,
                    doc_id=ch.doc_id,
                    source=ch.source,
                    kind=ch.kind,
                    chunk_index=ch.chunk_index,
                    content=ch.content,
                    meta=ch.meta,
                    embedding=ch.embedding,
                )
            )
            upserted_chunks += 1

    for ch in payload.decision_chunks:
        db.execute(delete(PolicyChunk).where(PolicyChunk.doc_id == ch.doc_id))
        db.add(
            PolicyChunk(
                policy_id=None,
                doc_id=ch.doc_id,
                source=ch.source,
                kind=ch.kind,
                chunk_index=ch.chunk_index,
                content=ch.content,
                meta=ch.meta,
                embedding=ch.embedding,
            )
        )
        upserted_chunks += 1

    db.commit()
    return {"policies": upserted_policies, "chunks": upserted_chunks}


@router.post("/evaluation-runs")
def store_evaluation_run(
    payload: EvaluationRunIn, db: DbSession
) -> dict[str, Any]:
    now = _utcnow()
    row = db.get(EvaluationRun, payload.run_id)
    if row is None:
        row = EvaluationRun(run_id=payload.run_id)
        db.add(row)
    row.scenario_name = payload.scenario_name
    row.scheduler_type = payload.scheduler_type
    row.repeat_index = payload.repeat_index
    row.started_at = payload.started_at or now
    row.finished_at = payload.finished_at or now
    row.cpu_util_avg_pct = payload.cpu_util_avg_pct
    row.mem_util_avg_pct = payload.mem_util_avg_pct
    row.idle_capacity_used_pct = payload.idle_capacity_used_pct
    row.deadline_miss_rate = payload.deadline_miss_rate
    row.prod_scheduling_latency_ms = payload.prod_scheduling_latency_ms
    row.reclamation_time_ms = payload.reclamation_time_ms
    row.forecast_cpu_mae = payload.forecast_cpu_mae
    row.forecast_cpu_rmse = payload.forecast_cpu_rmse
    row.forecast_mem_mae = payload.forecast_mem_mae
    row.forecast_mem_rmse = payload.forecast_mem_rmse
    row.raw_metrics = payload.raw_metrics
    db.commit()
    return {"run_id": row.run_id}


@router.post("/safety/validate")
def validate_safety_action(payload: dict[str, Any], db: DbSession) -> dict[str, Any]:
    eng = get_db_safety_engine()
    cid = str(payload.get("correlation_id") or uuid.uuid4())
    action_id = str(payload.get("action_id") or f"act-{uuid.uuid4().hex[:10]}")
    req = {**payload, "action_id": action_id, "correlation_id": cid}
    result = eng.validate(req)
    db.add(
        AuditLog(
            correlation_id=cid,
            actor="safety-engine",
            event_type=f"safety.{req.get('action_type', 'unknown')}.{result['verdict']}",
            entity_type="action",
            entity_id=action_id,
            severity="ok" if result["verdict"] == "approved" else "warn",
            message=result["message"],
            details={
                "source": req.get("source", "unknown"),
                "target_node": req.get("target_node"),
                "reason_code": result["reason_code"],
            },
        )
    )
    db.commit()
    workload_meta = req.get("workload") or {}
    w_label = f"{workload_meta.get('namespace', 'default')}/{workload_meta.get('name', '-')}"
    terminal_buffer.append(
        {
            "category": "SAFETY",
            "source": "safety-engine",
            "workload": w_label,
            "node": str(req.get("target_node") or "-"),
            "operation": "POST /internal/v1/safety/validate",
            "outcome": str(result["verdict"]),
            "correlation_id": cid,
            "message": f"action={req.get('action_type')} reason_code={result['reason_code']} {result['message']}",
        }
    )
    return {"action_id": action_id, "correlation_id": cid, **result}


@router.post("/safety/evictions/reset")
def reset_safety_evictions() -> dict[str, Any]:
    get_db_safety_engine().reset_window()
    return {"reset": True, "recent_evictions": get_db_safety_engine().recent_evictions()}


@router.post("/terminal")
def ingest_terminal_event(payload: TerminalEventIn) -> dict[str, Any]:
    stored = terminal_buffer.append(payload.model_dump())
    return {"accepted": stored is not None, "event": stored}
