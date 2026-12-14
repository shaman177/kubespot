"""The four strictly bounded tools exposed to the KubeSpot ADK Agent.

No shell execution and no direct Kubernetes API writes are permitted.
Every proposed action is routed through the deterministic Safety Engine.
"""

from __future__ import annotations

import uuid
from typing import Any

from kubespot_common.config import settings
from kubespot_common.http import post_internal, request_json
from kubespot_common.observability import correlation_id_ctx


def get_cluster_metrics() -> dict[str, Any]:
    """Fetch live measured node metrics, pod inventory, and cluster counts from Backend."""
    ok_n, _, nodes_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/nodes", timeout=3.0
    )
    ok_p, _, pods_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/pods", timeout=3.0
    )
    ok_h, _, health_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/health", timeout=3.0
    )
    return {
        "cluster": (health_body or {}).get("cluster", {}) if ok_h and isinstance(health_body, dict) else {},
        "nodes": (nodes_body or {}).get("nodes", []) if ok_n and isinstance(nodes_body, dict) else [],
        "pods": (pods_body or {}).get("pods", []) if ok_p and isinstance(pods_body, dict) else [],
    }


def get_resource_forecast(node_name: str = "") -> dict[str, Any]:
    """Fetch 5-minute CPU and memory forecasts and evaluation metrics from Backend/ML."""
    suffix = f"?node_name={node_name}" if node_name else ""
    ok_f, _, f_body = request_json(
        "GET", settings.backend_url.rstrip("/") + f"/api/v1/forecasts{suffix}", timeout=3.0
    )
    ok_e, _, e_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/evaluation", timeout=3.0
    )
    return {
        "forecasts": ((f_body or {}).get("forecasts") or [])[:10] if ok_f and isinstance(f_body, dict) else [],
        "evaluation_summary": (e_body or {}).get("summary", {}) if ok_e and isinstance(e_body, dict) else {},
    }


def retrieve_scheduling_policy(query: str) -> dict[str, Any]:
    """Retrieve relevant scheduling/safety policies and decision records from RAG."""
    ok, _, body = request_json(
        "POST",
        settings.rag_url.rstrip("/") + "/retrieve",
        json_body={"query": query, "top_k": 4},
        timeout=2.0,
        retries=0,
    )
    if ok and isinstance(body, dict):
        return body
    try:
        from services.rag.engine import RagPolicyEngine

        return RagPolicyEngine().retrieve(query, top_k=4)
    except Exception:  # noqa: BLE001
        return {"relevant": False, "chunks": []}


def propose_scheduling_action(
    action_type: str,
    target_workload: str,
    target_node: str,
    reason: str,
    victims: list[dict[str, Any]] | None = None,
    workload_class: str = "batch",
    cpu_cores: float = 0.5,
    memory_mb: float = 256.0,
) -> dict[str, Any]:
    """Propose an admit/schedule/reclaim action and validate it via the Safety Engine."""
    cid = correlation_id_ctx.get("") or str(uuid.uuid4())
    action_id = f"agent-{uuid.uuid4().hex[:10]}"
    ns, _, name = target_workload.partition("/")
    if not name:
        ns, name = "default", target_workload

    # 1. Persist proposal in Backend
    post_internal(
        "/internal/v1/actions",
        {
            "action_id": action_id,
            "correlation_id": cid,
            "action_type": action_type,
            "source_component": "adk-agent",
            "target_workload": f"{ns}/{name}",
            "target_node": target_node,
            "requested_resources": {"cpu_cores": cpu_cores, "memory_mb": memory_mb},
            "status": "proposed",
            "safety_reason": reason,
        },
    )

    # Gather live node context for Safety Engine capacity checks
    context: dict[str, Any] = {}
    ok_n, _, nodes_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/nodes", timeout=3.0
    )
    if ok_n and isinstance(nodes_body, dict):
        for n in nodes_body.get("nodes", []):
            if n.get("name") == target_node:
                m = n.get("metrics") or {}
                roles = [
                    k.split("/", 1)[1]
                    for k in (n.get("labels") or {})
                    if k.startswith("node-role.kubernetes.io/")
                ]
                context = {
                    "node_roles": roles,
                    "current_cpu_pct": m.get("cpu_pct"),
                    "current_memory_pct": m.get("memory_pct"),
                    "allocatable_cpu_cores": n.get("cpu_allocatable_cores", 0.0),
                    "allocatable_memory_mb": n.get("memory_allocatable_mb", 0.0),
                }
                break

    # 2. Validate via deterministic Safety Engine (:8003 or embedded Backend endpoint)
    safety_payload = {
        "action_id": action_id,
        "correlation_id": cid,
        "action_type": action_type,
        "source": "agent",
        "target_node": target_node,
        "workload": {
            "namespace": ns,
            "name": name,
            "workload_class": workload_class,
            "cpu_requested_cores": cpu_cores,
            "memory_requested_mb": memory_mb,
        },
        "requested_resources": {"cpu_cores": cpu_cores, "memory_mb": memory_mb},
        "victims": victims or [],
        "context": context,
    }
    ok_s, _, safety_body = request_json(
        "POST",
        settings.safety_url.rstrip("/") + "/validate",
        json_body=safety_payload,
        timeout=2.0,
        retries=0,
    )
    if not ok_s:
        ok_s, _, safety_body = post_internal(
            "/internal/v1/safety/validate", safety_payload, timeout=3.0
        )

    verdict = "rejected"
    reason_code = "safety_unavailable"
    safety_msg = "Safety Engine unreachable"
    if ok_s and isinstance(safety_body, dict):
        verdict = str(safety_body.get("verdict", "rejected"))
        reason_code = str(safety_body.get("reason_code", "unknown"))
        safety_msg = str(safety_body.get("message", ""))

    # 3. Record verdict in Backend
    request_json(
        "PATCH",
        settings.backend_url.rstrip("/") + f"/internal/v1/actions/{action_id}",
        json_body={
            "status": "approved" if verdict == "approved" else "rejected",
            "safety_reason_code": reason_code,
            "safety_reason": safety_msg,
        },
        bearer_token=settings.internal_token,
        timeout=3.0,
    )

    return {
        "action_id": action_id,
        "correlation_id": cid,
        "verdict": verdict,
        "reason_code": reason_code,
        "message": safety_msg,
    }


ALLOWED_TOOLS = [
    get_cluster_metrics,
    get_resource_forecast,
    retrieve_scheduling_policy,
    propose_scheduling_action,
]
