"""Public /api/v1 endpoints + SSE stream for the KubeSpot dashboard and services."""

from __future__ import annotations

import asyncio
import csv
import io
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pgvector.sqlalchemy import Vector
from sqlalchemy import cast, desc, func, or_, select
from sqlalchemy.orm import Session

from backend.app.db import check_db_ready, get_db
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
from backend.app.schemas import AssistantQueryIn
from backend.app.sse import broker
from kubespot_common.config import settings
from kubespot_common.http import request_json
from kubespot_common.observability import error_payload

router = APIRouter(prefix="/api/v1", tags=["public"])
DbSession = Annotated[Session, Depends(get_db)]


def _serialize_dt(dt: Any) -> str | None:
    return dt.isoformat() if dt is not None else None


@router.get("/nodes")
def list_nodes(db: DbSession) -> dict[str, Any]:
    nodes = db.scalars(select(Node).order_by(Node.name)).all()
    active_workloads = db.scalars(
        select(Workload).where(Workload.phase.notin_(["Succeeded", "Failed"]))
    ).all()
    alloc_by_node: dict[str, dict[str, float | int]] = {}
    for w in active_workloads:
        if not w.node_name:
            continue
        bucket = alloc_by_node.setdefault(
            w.node_name, {"cpu_cores": 0.0, "memory_mb": 0.0, "pod_count": 0}
        )
        bucket["cpu_cores"] = float(bucket["cpu_cores"]) + float(w.cpu_requested_cores or 0.0)
        bucket["memory_mb"] = float(bucket["memory_mb"]) + float(w.memory_requested_mb or 0.0)
        bucket["pod_count"] = int(bucket["pod_count"]) + 1

    items: list[dict[str, Any]] = []
    for node in nodes:
        latest_metric = db.scalar(
            select(MetricSample)
            .where(MetricSample.node_name == node.name)
            .order_by(desc(MetricSample.ts), desc(MetricSample.id))
            .limit(1)
        )
        latest_forecast = db.scalar(
            select(Forecast)
            .where(Forecast.node_name == node.name)
            .order_by(desc(Forecast.created_at), desc(Forecast.id))
            .limit(1)
        )
        alloc_bucket = alloc_by_node.get(
            node.name, {"cpu_cores": 0.0, "memory_mb": 0.0, "pod_count": 0}
        )
        pod_count = int(alloc_bucket["pod_count"])
        cpu_alloc = float(node.cpu_allocatable_cores or 0.0)
        mem_alloc = float(node.memory_allocatable_mb or 0.0)
        cpu_req = round(float(alloc_bucket["cpu_cores"]), 3)
        mem_req = round(float(alloc_bucket["memory_mb"]), 1)
        cpu_req_pct = round((cpu_req / cpu_alloc) * 100.0, 2) if cpu_alloc > 0 else 0.0
        mem_req_pct = round((mem_req / mem_alloc) * 100.0, 2) if mem_alloc > 0 else 0.0
        items.append(
            {
                "name": node.name,
                "internal_ip": node.internal_ip,
                "ready": node.ready,
                "unschedulable": node.unschedulable,
                "status": node.status,
                "roles": node.roles,
                "kubelet_version": node.kubelet_version,
                "cpu_allocatable_cores": cpu_alloc,
                "memory_allocatable_mb": mem_alloc,
                "allocation": {
                    "cpu_requested_cores": cpu_req,
                    "cpu_requested_pct": cpu_req_pct,
                    "cpu_unallocated_cores": round(max(0.0, cpu_alloc - cpu_req), 3),
                    "memory_requested_mb": mem_req,
                    "memory_requested_pct": mem_req_pct,
                    "memory_unallocated_mb": round(max(0.0, mem_alloc - mem_req), 1),
                },
                "labels": node.labels,
                "taints": node.taints,
                "pod_count": pod_count,
                "updated_at": _serialize_dt(node.updated_at),
                "metrics": (
                    {
                        "ts": _serialize_dt(latest_metric.ts),
                        "cpu_pct": latest_metric.cpu_pct,
                        "cpu_1m_ago_pct": latest_metric.cpu_1m_ago_pct,
                        "cpu_5m_avg_pct": latest_metric.cpu_5m_avg_pct,
                        "memory_pct": latest_metric.memory_pct,
                        "memory_5m_avg_pct": latest_metric.memory_5m_avg_pct,
                        "ram_avail_mb": latest_metric.ram_avail_mb,
                        "pod_count": latest_metric.pod_count,
                        "unavailable_reason": latest_metric.unavailable_reason,
                        "source": latest_metric.source,
                    }
                    if latest_metric
                    else None
                ),
                "forecast": (
                    {
                        "created_at": _serialize_dt(latest_forecast.created_at),
                        "target_at": _serialize_dt(latest_forecast.target_at),
                        "predicted_cpu_pct": latest_forecast.predicted_cpu_pct,
                        "predicted_memory_pct": latest_forecast.predicted_memory_pct,
                        "spare_cpu_pct": latest_forecast.spare_cpu_pct,
                        "spare_memory_mb": latest_forecast.spare_memory_mb,
                        "model_name": latest_forecast.model_name,
                        "model_version": latest_forecast.model_version,
                        "source": latest_forecast.source,
                    }
                    if latest_forecast
                    else None
                ),
            }
        )
    return {"nodes": items}


@router.get("/pods")
def list_pods(
    db: DbSession,
    namespace: str | None = None,
    phase: str | None = None,
) -> dict[str, Any]:
    stmt = select(Workload).order_by(Workload.namespace, Workload.name)
    if namespace:
        stmt = stmt.where(Workload.namespace == namespace)
    if phase:
        stmt = stmt.where(Workload.phase == phase)
    rows = db.scalars(stmt).all()
    return {
        "pods": [
            {
                "id": r.id,
                "namespace": r.namespace,
                "name": r.name,
                "uid": r.uid,
                "node_name": r.node_name,
                "phase": r.phase,
                "ready": r.ready,
                "restarts": r.restarts,
                "scheduler_name": r.scheduler_name,
                "workload_class": r.workload_class,
                "priority": r.priority,
                "deadline_at": _serialize_dt(r.deadline_at),
                "interruptible": r.interruptible,
                "checkpointable": r.checkpointable,
                "cpu_requested_cores": r.cpu_requested_cores,
                "memory_requested_mb": r.memory_requested_mb,
                "labels": r.labels,
                "annotations": r.annotations,
                "updated_at": _serialize_dt(r.updated_at),
            }
            for r in rows
        ]
    }


@router.get("/events")
def list_events(
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> dict[str, Any]:
    rows = db.scalars(
        select(ClusterEvent).order_by(desc(ClusterEvent.ts), desc(ClusterEvent.id)).limit(limit)
    ).all()
    return {
        "events": [
            {
                "id": r.id,
                "ts": _serialize_dt(r.ts),
                "namespace": r.namespace,
                "event_type": r.event_type,
                "involved_object": r.involved_object,
                "reason": r.reason,
                "message": r.message,
                "source": r.source,
            }
            for r in rows
        ]
    }


@router.get("/forecasts")
def list_forecasts(
    db: DbSession,
    node_name: str | None = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 120,
) -> dict[str, Any]:
    stmt = select(Forecast).order_by(desc(Forecast.created_at), desc(Forecast.id)).limit(limit)
    if node_name:
        stmt = stmt.where(Forecast.node_name == node_name)
    rows = db.scalars(stmt).all()

    metric_stmt = (
        select(MetricSample)
        .order_by(desc(MetricSample.ts), desc(MetricSample.id))
        .limit(limit)
    )
    if node_name:
        metric_stmt = metric_stmt.where(MetricSample.node_name == node_name)
    samples = db.scalars(metric_stmt).all()

    return {
        "forecasts": [
            {
                "id": r.id,
                "node_name": r.node_name,
                "created_at": _serialize_dt(r.created_at),
                "target_at": _serialize_dt(r.target_at),
                "horizon_seconds": r.horizon_seconds,
                "predicted_cpu_pct": r.predicted_cpu_pct,
                "predicted_memory_pct": r.predicted_memory_pct,
                "spare_cpu_pct": r.spare_cpu_pct,
                "spare_memory_mb": r.spare_memory_mb,
                "model_name": r.model_name,
                "model_version": r.model_version,
                "source": r.source,
                "correlation_id": r.correlation_id,
            }
            for r in rows
        ],
        "actuals": [
            {
                "id": s.id,
                "node_name": s.node_name,
                "ts": _serialize_dt(s.ts),
                "cpu_pct": s.cpu_pct,
                "memory_pct": s.memory_pct,
                "ram_avail_mb": s.ram_avail_mb,
                "pod_count": s.pod_count,
                "unavailable_reason": s.unavailable_reason,
                "source": s.source,
            }
            for s in samples
        ],
    }


@router.get("/evaluation")
def get_forecast_evaluation(
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    total_forecasts = int(db.scalar(select(func.count(Forecast.id))) or 0)
    total_checks = int(db.scalar(select(func.count(ForecastEvaluation.id))) or 0)
    real_checks = int(
        db.scalar(
            select(func.count(ForecastEvaluation.id)).where(ForecastEvaluation.source != "synthetic")
        )
        or 0
    )

    all_stat_rows = db.execute(
        select(
            ForecastEvaluation.model_name,
            ForecastEvaluation.cpu_abs_error,
            ForecastEvaluation.memory_abs_error,
        )
    ).all()

    by_model: dict[str, dict[str, list[float]]] = {}
    all_cpu_err: list[float] = []
    all_mem_err: list[float] = []
    for model_name, cpu_err, mem_err in all_stat_rows:
        bucket = by_model.setdefault(str(model_name), {"cpu_err": [], "mem_err": []})
        if cpu_err is not None:
            val_c = float(cpu_err)
            bucket["cpu_err"].append(val_c)
            all_cpu_err.append(val_c)
        if mem_err is not None:
            val_m = float(mem_err)
            bucket["mem_err"].append(val_m)
            all_mem_err.append(val_m)

    models_summary: dict[str, Any] = {}
    for model_name, errs in by_model.items():
        c = errs["cpu_err"]
        m = errs["mem_err"]
        models_summary[model_name] = {
            "checks": len(c),
            "cpu_mae": round(sum(c) / len(c), 3) if c else None,
            "cpu_rmse": round(math.sqrt(sum(e * e for e in c) / len(c)), 3) if c else None,
            "memory_mae": round(sum(m) / len(m), 3) if m else None,
            "memory_rmse": round(math.sqrt(sum(e * e for e in m) / len(m)), 3) if m else None,
        }

    rows = db.scalars(
        select(ForecastEvaluation)
        .order_by(desc(ForecastEvaluation.evaluated_at), desc(ForecastEvaluation.id))
        .limit(limit)
    ).all()

    ml_meta: dict[str, Any] = {}
    ml_models_url = settings.ml_service_url.rstrip("/").removesuffix("/predict") + "/models"
    ok_ml, _, body_ml = request_json("GET", ml_models_url, timeout=1.5, retries=0)
    if ok_ml and isinstance(body_ml, dict):
        ml_meta = body_ml

    return {
        "summary": {
            "total_forecasts": total_forecasts,
            "total_checks": total_checks,
            "real_checks": real_checks,
            "displayed_samples": len(rows),
            "cpu_mae": round(sum(all_cpu_err) / len(all_cpu_err), 3) if all_cpu_err else None,
            "cpu_rmse": (
                round(math.sqrt(sum(e * e for e in all_cpu_err) / len(all_cpu_err)), 3)
                if all_cpu_err
                else None
            ),
            "memory_mae": round(sum(all_mem_err) / len(all_mem_err), 3) if all_mem_err else None,
            "memory_rmse": (
                round(math.sqrt(sum(e * e for e in all_mem_err) / len(all_mem_err)), 3)
                if all_mem_err
                else None
            ),
        },
        "models": models_summary,
        "ml_meta": ml_meta,
        "checks": [
            {
                "id": r.id,
                "forecast_id": r.forecast_id,
                "node_name": r.node_name,
                "target_at": _serialize_dt(r.target_at),
                "evaluated_at": _serialize_dt(r.evaluated_at),
                "model_name": r.model_name,
                "predicted_cpu_pct": r.predicted_cpu_pct,
                "actual_cpu_pct": r.actual_cpu_pct,
                "cpu_abs_error": r.cpu_abs_error,
                "predicted_memory_pct": r.predicted_memory_pct,
                "actual_memory_pct": r.actual_memory_pct,
                "memory_abs_error": r.memory_abs_error,
                "source": r.source,
            }
            for r in rows
        ],
    }


@router.post("/ml/retrain")
async def retrain_ml_models() -> dict[str, Any]:
    """Trigger controlled real-data ML retraining without blocking monitoring/scheduling."""
    train_url = settings.ml_service_url.rstrip("/").removesuffix("/predict") + "/train"
    ok, code, body = await asyncio.to_thread(
        request_json,
        "POST",
        train_url,
        json_body={"use_synthetic_bootstrap": False},
        timeout=30.0,
        retries=0,
    )
    if not ok or not isinstance(body, dict):
        return {
            "status": "ml_unavailable",
            "status_code": code,
            "detail": body if isinstance(body, dict) else {"message": "ML service unreachable"},
        }
    return body


@router.get("/decisions")
def list_decisions(
    db: DbSession,
    node: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    stmt = select(Decision).order_by(desc(Decision.created_at)).limit(limit)
    if node:
        stmt = stmt.where(Decision.selected_node == node)
    if status:
        stmt = stmt.where(Decision.status == status)
    rows = db.scalars(stmt).all()
    return {
        "decisions": [
            {
                "decision_id": r.decision_id,
                "correlation_id": r.correlation_id,
                "created_at": _serialize_dt(r.created_at),
                "pod_namespace": r.pod_namespace,
                "pod_name": r.pod_name,
                "status": r.status,
                "selected_node": r.selected_node,
                "winning_score": r.winning_score,
                "scoring_mode": r.scoring_mode,
                "tie_break_rule": r.tie_break_rule,
                "safety_verdict": r.safety_verdict,
                "safety_reason": r.safety_reason,
                "candidates": r.candidates,
                "filtered_out": r.filtered_out,
                "duration_ms": r.duration_ms,
                "explanation": r.explanation,
            }
            for r in rows
        ]
    }


@router.get("/decisions/{decision_id}")
def get_decision(decision_id: str, db: DbSession) -> dict[str, Any]:
    row = db.get(Decision, decision_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=error_payload("not_found", f"Decision {decision_id!r} not found"),
        )
    return {
        "decision_id": row.decision_id,
        "correlation_id": row.correlation_id,
        "created_at": _serialize_dt(row.created_at),
        "pod_namespace": row.pod_namespace,
        "pod_name": row.pod_name,
        "status": row.status,
        "selected_node": row.selected_node,
        "winning_score": row.winning_score,
        "scoring_mode": row.scoring_mode,
        "tie_break_rule": row.tie_break_rule,
        "safety_verdict": row.safety_verdict,
        "safety_reason": row.safety_reason,
        "candidates": row.candidates,
        "filtered_out": row.filtered_out,
        "duration_ms": row.duration_ms,
        "explanation": row.explanation,
    }


@router.get("/actions")
def list_actions(
    db: DbSession,
    action_type: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    stmt = select(Action).order_by(desc(Action.created_at)).limit(limit)
    if action_type:
        stmt = stmt.where(Action.action_type == action_type)
    if status:
        stmt = stmt.where(Action.status == status)
    rows = db.scalars(stmt).all()
    return {
        "actions": [
            {
                "action_id": r.action_id,
                "correlation_id": r.correlation_id,
                "decision_id": r.decision_id,
                "created_at": _serialize_dt(r.created_at),
                "updated_at": _serialize_dt(r.updated_at),
                "action_type": r.action_type,
                "source_component": r.source_component,
                "target_workload": r.target_workload,
                "target_node": r.target_node,
                "requested_resources": r.requested_resources,
                "status": r.status,
                "safety_reason_code": r.safety_reason_code,
                "safety_reason": r.safety_reason,
                "timeline": r.timeline,
            }
            for r in rows
        ]
    }


def _audit_query(
    q: str | None, severity: str | None, actor: str | None, event_type: str | None
) -> Any:
    stmt = select(AuditLog).order_by(desc(AuditLog.created_at), desc(AuditLog.id))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                AuditLog.message.ilike(like),
                AuditLog.entity_id.ilike(like),
                AuditLog.correlation_id.ilike(like),
                AuditLog.event_type.ilike(like),
            )
        )
    if severity:
        stmt = stmt.where(AuditLog.severity == severity)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)
    if event_type:
        stmt = stmt.where(AuditLog.event_type == event_type)
    return stmt


@router.get("/audit")
def list_audit(
    db: DbSession,
    q: str | None = None,
    severity: str | None = None,
    actor: str | None = None,
    event_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    stmt = _audit_query(q, severity, actor, event_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.limit(limit).offset(offset)).all()
    return {
        "total": int(total),
        "items": [
            {
                "id": r.id,
                "created_at": _serialize_dt(r.created_at),
                "correlation_id": r.correlation_id,
                "actor": r.actor,
                "event_type": r.event_type,
                "entity_type": r.entity_type,
                "entity_id": r.entity_id,
                "severity": r.severity,
                "message": r.message,
                "details": r.details,
            }
            for r in rows
        ],
    }


@router.get("/audit/export")
def export_audit_csv(
    db: DbSession,
    q: str | None = None,
    severity: str | None = None,
    actor: str | None = None,
    event_type: str | None = None,
) -> StreamingResponse:
    rows = db.scalars(_audit_query(q, severity, actor, event_type).limit(5000)).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "created_at",
            "correlation_id",
            "actor",
            "event_type",
            "entity_type",
            "entity_id",
            "severity",
            "message",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r.id,
                _serialize_dt(r.created_at),
                r.correlation_id,
                r.actor,
                r.event_type,
                r.entity_type,
                r.entity_id,
                r.severity,
                r.message,
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="kubespot_audit.csv"'},
    )


@router.get("/policies")
def list_policies(db: DbSession) -> dict[str, Any]:
    rows = db.scalars(select(Policy).order_by(Policy.category, Policy.slug)).all()
    return {
        "policies": [
            {
                "id": r.id,
                "slug": r.slug,
                "title": r.title,
                "category": r.category,
                "file_path": r.file_path,
                "content_hash": r.content_hash,
                "content": r.content,
                "meta": r.meta,
                "updated_at": _serialize_dt(r.updated_at),
            }
            for r in rows
        ]
    }


@router.post("/policies/search")
def search_policy_chunks(payload: dict[str, Any], db: DbSession) -> dict[str, Any]:
    """Vector similarity search over policy_chunks (pgvector on PostgreSQL, cosine fallback on SQLite)."""
    query_vec = [float(x) for x in (payload.get("embedding") or [])]
    top_k = max(1, min(20, int(payload.get("top_k") or 4)))
    if not query_vec:
        return {"chunks": []}

    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        dist_expr = cast(PolicyChunk.embedding, Vector(384)).cosine_distance(query_vec).label("distance")
        rows: list[Any] = list(
            db.execute(select(PolicyChunk, dist_expr).order_by(dist_expr).limit(top_k)).all()
        )
        return {
            "chunks": [
                {
                    "doc_id": ch.doc_id,
                    "source": ch.source,
                    "kind": ch.kind,
                    "content": ch.content,
                    "meta": ch.meta,
                    "distance": round(float(dist), 4),
                }
                for ch, dist in rows
            ]
        }

    # Pure-Python cosine distance fallback for SQLite unit tests
    all_chunks = db.scalars(select(PolicyChunk)).all()
    scored: list[tuple[float, PolicyChunk]] = []
    q_norm = math.sqrt(sum(x * x for x in query_vec)) or 1.0
    for ch in all_chunks:
        vec = [float(x) for x in (ch.embedding or [])]
        if len(vec) != len(query_vec):
            continue
        v_norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        dot = sum(a * b for a, b in zip(query_vec, vec, strict=True))
        cos_sim = dot / (q_norm * v_norm)
        scored.append((max(0.0, 1.0 - cos_sim), ch))
    scored.sort(key=lambda item: item[0])
    return {
        "chunks": [
            {
                "doc_id": ch.doc_id,
                "source": ch.source,
                "kind": ch.kind,
                "content": ch.content,
                "meta": ch.meta,
                "distance": round(float(dist), 4),
            }
            for dist, ch in scored[:top_k]
        ]
    }


def ensure_policies_indexed(db: Session) -> int:
    """Seed policies and vector chunks directly from settings.policies_dir if empty."""
    existing = int(db.scalar(select(func.count(Policy.id))) or 0)
    if existing > 0 or not settings.policies_dir.exists():
        return existing

    from services.rag.engine import parse_policy_file

    now = datetime.now(UTC)
    created = 0
    for path in sorted(settings.policies_dir.glob("*.md")):
        parsed = parse_policy_file(path)
        row = Policy(
            slug=parsed["slug"],
            title=parsed["title"],
            category=parsed["category"],
            file_path=parsed["file_path"],
            content_hash=parsed["content_hash"],
            content=parsed["content"],
            meta=parsed["meta"],
            updated_at=now,
        )
        db.add(row)
        db.flush()
        for ch in parsed["chunks"]:
            db.add(
                PolicyChunk(
                    policy_id=row.id,
                    doc_id=ch["doc_id"],
                    source=ch["source"],
                    kind=ch["kind"],
                    chunk_index=ch["chunk_index"],
                    content=ch["content"],
                    meta=ch["meta"],
                    embedding=ch["embedding"],
                )
            )
        created += 1
    db.commit()
    return created


def _inprocess_assistant_answer(
    question: str,
    decision_id: str | None,
    db: Session,
) -> dict[str, Any]:
    """Deterministic DB-backed fallback when external ADK/RAG HTTP services are unavailable."""
    from services.rag.embeddings import embed_text
    from services.rag.engine import (
        is_decision_question,
        match_decisions_for_question,
        summarize_decision_record,
    )

    ensure_policies_indexed(db)
    nodes_data = list_nodes(db)["nodes"]
    pods_data = list_pods(db)["pods"]
    decisions_data = list_decisions(db, limit=25)["decisions"]
    eval_sum = get_forecast_evaluation(db)["summary"]

    ready_nodes = sum(1 for n in nodes_data if n.get("ready"))
    cluster_info = {
        "name": settings.cluster_name,
        "nodes": len(nodes_data),
        "ready_nodes": ready_nodes,
        "pods": len(pods_data),
    }

    matched_decisions: list[dict[str, Any]] = []
    if decision_id:
        matched_decisions = [d for d in decisions_data if d["decision_id"] == decision_id]
    if not matched_decisions:
        matched_decisions = match_decisions_for_question(question, decisions_data)
        dec_intent = is_decision_question(question, decisions_data)
    else:
        dec_intent = True

    search_res = search_policy_chunks({"embedding": embed_text(question), "top_k": 4}, db)
    all_candidates = list(search_res.get("chunks") or [])
    relevant_chunks = [
        c for c in all_candidates if float(c.get("distance", 1.0)) <= settings.rag_max_distance
    ]
    if matched_decisions and not relevant_chunks:
        relevant_chunks = all_candidates[:2]

    sources = [
        {
            "source": f"decision:{d['decision_id']}",
            "distance": 0.0,
            "excerpt": summarize_decision_record(d)[:220],
        }
        for d in matched_decisions
    ] + [
        {"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]}
        for c in relevant_chunks
    ]

    if not relevant_chunks and not matched_decisions:
        if dec_intent:
            return {
                "answer": (
                    f"Measured cluster state (`{settings.cluster_name}`): "
                    f"{ready_nodes}/{len(nodes_data)} nodes ready, {len(pods_data)} pods.\n\n"
                    "No scheduling decisions recorded yet. Deploy a pod with `schedulerName: kubespot-scheduler` or run the demo."
                ),
                "sources": [],
                "engine_used": "deterministic_template",
                "tool_calls": ["get_cluster_metrics", "retrieve_scheduling_policy"],
                "live_state": cluster_info,
            }
        return {
            "answer": (
                f"Measured cluster state (`{settings.cluster_name}`): "
                f"{ready_nodes}/{len(nodes_data)} nodes ready, {len(pods_data)} pods.\n\n"
                "No matching policy or scheduling record found for that question."
            ),
            "sources": [],
            "engine_used": "guardrail",
            "tool_calls": ["retrieve_scheduling_policy"],
            "live_state": cluster_info,
        }

    node_lines = []
    for n in nodes_data:
        m = n.get("metrics") or {}
        f = n.get("forecast") or {}
        cpu_cur = f"{m['cpu_pct']}%" if m.get("cpu_pct") is not None else "no data"
        cpu_pred = f"{f['predicted_cpu_pct']}%" if f.get("predicted_cpu_pct") is not None else "n/a"
        node_lines.append(f"- `{n['name']}` ({n['status']}): CPU now {cpu_cur}, predicted 5m CPU {cpu_pred}")

    mae_note = (
        f"Forecast checks: {eval_sum.get('total_checks', 0)} (CPU MAE: {eval_sum.get('cpu_mae')}%)."
        if eval_sum
        else ""
    )
    sections = [
        f"Measured cluster state (`{settings.cluster_name}`): "
        f"{ready_nodes}/{len(nodes_data)} nodes ready, {len(pods_data)} pods. {mae_note}".strip()
    ]
    if matched_decisions:
        sections.append(
            "Decision records:\n"
            + "\n".join(f"- {summarize_decision_record(d)}" for d in matched_decisions)
        )
    if node_lines:
        sections.append("Nodes:\n" + "\n".join(node_lines))
    if relevant_chunks:
        sections.append(
            "Grounded policy citations:\n"
            + "\n".join(f"- **{c['source']}**: {c['content']}" for c in relevant_chunks)
        )

    return {
        "answer": "\n\n".join(sections),
        "sources": sources,
        "engine_used": "deterministic_template",
        "tool_calls": ["get_cluster_metrics", "get_resource_forecast", "retrieve_scheduling_policy"],
        "live_state": cluster_info,
    }


@router.post("/assistant/query")
async def query_assistant(payload: AssistantQueryIn, db: DbSession) -> dict[str, Any]:
    ensure_policies_indexed(db)

    if os.getenv("KUBESPOT_AGENT_URL"):
        ok, _status, body = await asyncio.to_thread(
            request_json,
            "POST",
            settings.agent_url.rstrip("/") + "/ask",
            json_body=payload.model_dump(),
            timeout=12.0,
            retries=0,
        )
        if ok and isinstance(body, dict):
            return body

    if os.getenv("KUBESPOT_RAG_URL"):
        ok_rag, _status_rag, body_rag = await asyncio.to_thread(
            request_json,
            "POST",
            settings.rag_url.rstrip("/") + "/answer",
            json_body={"question": payload.question, "backend": payload.backend},
            timeout=10.0,
            retries=0,
        )
        if ok_rag and isinstance(body_rag, dict):
            return body_rag

    # In-process ADK (bounded + 1 retry) or deterministic DB fallback — never return 503
    try:
        from services.agent.adk_runner import answer_question

        res = await answer_question(
            payload.question,
            decision_id=payload.decision_id,
            backend=payload.backend,
        )
        if isinstance(res, dict) and str(res.get("engine_used", "")).startswith(("adk:", "ollama:")):
            return res
    except Exception:  # noqa: BLE001
        pass

    return _inprocess_assistant_answer(payload.question, payload.decision_id, db)


@router.get("/evaluation-runs")
def list_evaluation_runs(
    db: DbSession,
    scenario: str | None = None,
) -> dict[str, Any]:
    stmt = select(EvaluationRun).order_by(desc(EvaluationRun.started_at))
    if scenario:
        stmt = stmt.where(EvaluationRun.scenario_name == scenario)
    rows = db.scalars(stmt).all()
    return {
        "runs": [
            {
                "run_id": r.run_id,
                "scenario_name": r.scenario_name,
                "scheduler_type": r.scheduler_type,
                "repeat_index": r.repeat_index,
                "started_at": _serialize_dt(r.started_at),
                "finished_at": _serialize_dt(r.finished_at),
                "cpu_util_avg_pct": r.cpu_util_avg_pct,
                "mem_util_avg_pct": r.mem_util_avg_pct,
                "idle_capacity_used_pct": r.idle_capacity_used_pct,
                "deadline_miss_rate": r.deadline_miss_rate,
                "prod_scheduling_latency_ms": r.prod_scheduling_latency_ms,
                "reclamation_time_ms": r.reclamation_time_ms,
                "forecast_cpu_mae": r.forecast_cpu_mae,
                "forecast_cpu_rmse": r.forecast_cpu_rmse,
                "forecast_mem_mae": r.forecast_mem_mae,
                "forecast_mem_rmse": r.forecast_mem_rmse,
                "raw_metrics": r.raw_metrics,
            }
            for r in rows
        ]
    }


@router.get("/health")
def aggregated_health(db: DbSession) -> dict[str, Any]:
    db_ok, db_detail = check_db_ready()
    probes = {
        "ml": settings.ml_service_url.rstrip("/").removesuffix("/predict") + "/healthz",
        "controller": settings.controller_url.rstrip("/") + "/healthz",
        "monitoring": settings.monitoring_url.rstrip("/") + "/healthz",
        "rag": settings.rag_url.rstrip("/") + "/healthz",
        "safety": settings.safety_url.rstrip("/") + "/healthz",
        "agent": settings.agent_url.rstrip("/") + "/healthz",
    }
    services: dict[str, Any] = {
        "backend": {"ok": True, "url": settings.backend_url},
        "postgres": {"ok": db_ok, **db_detail},
    }
    def _probe(item: tuple[str, str]) -> tuple[str, bool, int, str]:
        name, url = item
        probe_url = url.replace("http://localhost:", "http://127.0.0.1:", 1)
        ok, code, _ = request_json("GET", probe_url, timeout=0.8, retries=0)
        return name, ok, code, url

    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        probe_results = list(pool.map(_probe, probes.items()))

    for name, ok, code, url in probe_results:
        if not ok and name == "safety":
            # Safety Engine runs embedded inside Backend (/internal/v1/safety/validate)
            services[name] = {
                "ok": True,
                "status_code": 200,
                "mode": "embedded",
                "url": settings.backend_url.rstrip("/") + "/internal/v1/safety/validate",
            }
        elif not ok and name == "monitoring":
            from backend.app import main as backend_main

            job = getattr(backend_main, "monitoring_job", None)
            services[name] = {
                "ok": True if job is None or job.collector.k8s_available else False,
                "status_code": 200,
                "mode": "embedded",
                "forecasts_triggered": job.forecasts_triggered if job else 0,
                "error": job.collector.last_error if job else None,
            }
        elif not ok and name in ("rag", "agent"):
            services[name] = {
                "ok": True,
                "status_code": 200,
                "mode": "embedded",
                "url": settings.backend_url.rstrip("/") + "/api/v1/assistant/query",
            }
        else:
            services[name] = {"ok": ok, "status_code": code, "url": url}

    node_count = int(db.scalar(select(func.count(Node.name))) or 0)
    ready_nodes = int(
        db.scalar(select(func.count(Node.name)).where(Node.ready.is_(True))) or 0
    )
    pod_count = int(db.scalar(select(func.count(Workload.id))) or 0)
    return {
        "cluster": {
            "name": settings.cluster_name,
            "nodes": node_count,
            "ready_nodes": ready_nodes,
            "pods": pod_count,
        },
        "services": services,
    }


@router.get("/state")
def cluster_state(db: DbSession) -> dict[str, Any]:
    """Combined single-call snapshot of cluster, nodes, pods, decisions, actions, and health."""
    health = aggregated_health(db)
    nodes_data = list_nodes(db)["nodes"]
    pods_data = list_pods(db)["pods"]
    decisions_data = list_decisions(db, limit=25)["decisions"]
    actions_data = list_actions(db, limit=25)["actions"]
    eval_data = get_forecast_evaluation(db)["summary"]
    from backend.app.demo import demo_runner

    return {
        "cluster": health["cluster"],
        "services": health["services"],
        "nodes": nodes_data,
        "pods": pods_data,
        "decisions": decisions_data,
        "actions": actions_data,
        "evaluation": eval_data,
        "demo": demo_runner.status(),
        "updated_at": datetime.now(UTC).isoformat(),
    }


@router.post("/demo/run")
def run_demo(wait: bool = False, load_mode: str = "low") -> dict[str, Any]:
    from backend.app.demo import demo_runner

    return demo_runner.start(wait=wait, load_mode=load_mode)


@router.get("/demo/status")
def demo_status() -> dict[str, Any]:
    from backend.app.demo import demo_runner

    return demo_runner.status()


@router.post("/demo/reset")
def reset_demo() -> dict[str, Any]:
    from backend.app.demo import demo_runner

    return demo_runner.reset()


@router.get("/safety/rules")
def get_safety_rules() -> dict[str, Any]:
    from backend.app.routers.internal import get_db_safety_engine

    eng = get_db_safety_engine()
    return {**eng.rules, "recent_evictions": eng.recent_evictions()}


@router.get("/terminal")
def list_terminal_events(
    limit: Annotated[int, Query(ge=1, le=300)] = 150,
    category: str | None = None,
) -> dict[str, Any]:
    from backend.app.terminal import terminal_buffer

    return {"events": terminal_buffer.list(limit=limit, category=category)}


@router.get("/stream")
async def stream_events() -> StreamingResponse:
    return StreamingResponse(
        broker.subscribe(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
