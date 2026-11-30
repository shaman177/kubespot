"""Google ADK Agent wrapper with bounded 4-tool execution and deterministic fallback."""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any

from kubespot_common.config import settings
from kubespot_common.http import request_json
from services.agent.tools import (
    ALLOWED_TOOLS,
    get_cluster_metrics,
    get_resource_forecast,
    retrieve_scheduling_policy,
)

AGENT_INSTRUCTION = (
    "You are the KubeSpot Policy Assistant. You explain Kubernetes scheduling and reclamation "
    "decisions using measured metrics, 5-minute resource forecasts, and retrieved policy documents. "
    "You may only use your four tools: get_cluster_metrics, get_resource_forecast, "
    "retrieve_scheduling_policy, and propose_scheduling_action. "
    "You never schedule pods or evict pods directly; proposals must go through propose_scheduling_action "
    "and are subject to deterministic Safety Engine validation. Always cite policy sources and exact numbers."
)


def build_adk_agent() -> Any:
    """Construct a Google ADK Agent bound strictly to the four allowed tools."""
    from google.adk.agents import Agent

    return Agent(
        name="kubespot_policy_assistant",
        model=settings.gemini_model,
        description="Explains KubeSpot scheduling/reclamation decisions and proposes safety-validated actions.",
        instruction=AGENT_INSTRUCTION,
        tools=ALLOWED_TOOLS,
    )


async def _run_adk_async(prompt: str) -> str | None:
    if not os.environ.get("GEMINI_API_KEY"):
        return None
    try:
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService
        from google.genai import types

        agent = build_adk_agent()
        session_service = InMemorySessionService()
        app_name = "kubespot"
        user_id = "operator"
        session_id = str(uuid.uuid4())
        await session_service.create_session(app_name=app_name, user_id=user_id, session_id=session_id)
        runner = Runner(agent=agent, app_name=app_name, session_service=session_service)
        content = types.Content(role="user", parts=[types.Part(text=prompt)])

        final_text = ""
        async for event in runner.run_async(user_id=user_id, session_id=session_id, new_message=content):
            if event.is_final_response() and event.content and event.content.parts:
                final_text = "\n".join(
                    p.text for p in event.content.parts if getattr(p, "text", None)
                ).strip()
        return final_text or None
    except Exception:  # noqa: BLE001
        return None


def deterministic_fallback_explain(
    question: str,
    decision_id: str | None = None,
) -> dict[str, Any]:
    """Deterministic explanation when Gemini/Ollama are unavailable."""
    metrics = get_cluster_metrics()
    forecast_data = get_resource_forecast()
    policy_res = retrieve_scheduling_policy(question)
    chunks = policy_res.get("chunks") or []
    cluster = metrics.get("cluster") or {}
    nodes = metrics.get("nodes") or []

    decision_block = ""
    if decision_id:
        ok_d, _, d_body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + f"/api/v1/decisions/{decision_id}",
            timeout=2.5,
        )
        if ok_d and isinstance(d_body, dict):
            decision_block = (
                f"Decision `{decision_id}` for pod `{d_body.get('pod_namespace')}/{d_body.get('pod_name')}`: "
                f"status={d_body.get('status')}, selected_node={d_body.get('selected_node') or 'none'}, "
                f"score={d_body.get('winning_score')}, mode={d_body.get('scoring_mode')}, "
                f"safety={d_body.get('safety_verdict')} ({d_body.get('safety_reason') or 'ok'}).\n\n"
            )
    else:
        ok_dl, _, dl_body = request_json(
            "GET", settings.backend_url.rstrip("/") + "/api/v1/decisions?limit=1", timeout=2.5
        )
        if ok_dl and isinstance(dl_body, dict) and dl_body.get("decisions"):
            latest = dl_body["decisions"][0]
            decision_block = (
                f"Latest decision `{latest.get('decision_id')}` (`{latest.get('pod_namespace')}/{latest.get('pod_name')}`): "
                f"status={latest.get('status')}, node={latest.get('selected_node') or 'none'}, "
                f"score={latest.get('winning_score')}, mode={latest.get('scoring_mode')}.\n\n"
            )

    node_lines = []
    for n in nodes:
        m = n.get("metrics") or {}
        f = n.get("forecast") or {}
        cpu_cur = f"{m['cpu_pct']}%" if m.get("cpu_pct") is not None else "no data"
        cpu_pred = f"{f['predicted_cpu_pct']}%" if f.get("predicted_cpu_pct") is not None else "n/a"
        node_lines.append(f"- `{n['name']}` ({n['status']}): CPU now {cpu_cur}, predicted 5m CPU {cpu_pred}")

    if not chunks:
        answer = (
            f"Cluster `{cluster.get('name', settings.cluster_name)}`: "
            f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
            f"{cluster.get('pods', 0)} pods.\n\n"
            + decision_block
            + ("No matching policy found for that question." if not decision_block else "")
        ).strip()
        return {
            "answer": answer,
            "sources": [],
            "engine_used": "deterministic_template",
            "tool_calls": ["get_cluster_metrics", "get_resource_forecast", "retrieve_scheduling_policy"],
            "live_state": cluster,
        }

    policy_lines = [f"- **{c['source']}**: {c['content']}" for c in chunks]
    eval_sum = forecast_data.get("evaluation_summary") or {}
    mae_note = (
        f"Forecast checks: {eval_sum.get('total_checks', 0)} (CPU MAE: {eval_sum.get('cpu_mae')}%)."
        if eval_sum
        else ""
    )
    answer = (
        f"Measured cluster state (`{cluster.get('name', settings.cluster_name)}`): "
        f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
        f"{cluster.get('pods', 0)} pods. {mae_note}\n\n"
        + decision_block
        + ("\n".join(node_lines) + "\n\n" if node_lines else "")
        + "Grounded policy & decision citations:\n"
        + "\n".join(policy_lines)
    )
    return {
        "answer": answer,
        "sources": [{"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]} for c in chunks],
        "engine_used": "deterministic_template",
        "tool_calls": ["get_cluster_metrics", "get_resource_forecast", "retrieve_scheduling_policy"],
        "live_state": cluster,
    }


async def answer_question(question: str, decision_id: str | None = None, backend: str | None = None) -> dict[str, Any]:
    """Answer via Google ADK (Gemini) when enabled, else RAG/Ollama, else deterministic template."""
    if backend in (None, "auto", "gemini") and os.environ.get("GEMINI_API_KEY"):
        prompt = question if not decision_id else f"Decision ID context: {decision_id}\n\nQuestion: {question}"
        adk_answer = await asyncio.wait_for(_run_adk_async(prompt), timeout=45.0)
        if adk_answer:
            metrics = get_cluster_metrics()
            policy_res = retrieve_scheduling_policy(question)
            chunks = policy_res.get("chunks") or []
            return {
                "answer": adk_answer,
                "sources": [{"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]} for c in chunks],
                "engine_used": f"adk:{settings.gemini_model}",
                "tool_calls": [t.__name__ for t in ALLOWED_TOOLS],
                "live_state": metrics.get("cluster", {}),
            }

    if backend in (None, "auto", "ollama"):
        ok_r, _, rag_body = request_json(
            "POST",
            settings.rag_url.rstrip("/") + "/answer",
            json_body={"question": question, "backend": "ollama"},
            timeout=30.0,
            retries=0,
        )
        if ok_r and isinstance(rag_body, dict) and str(rag_body.get("engine_used", "")).startswith("ollama"):
            return {
                **rag_body,
                "tool_calls": ["retrieve_scheduling_policy", "get_cluster_metrics"],
            }

    return deterministic_fallback_explain(question, decision_id=decision_id)
