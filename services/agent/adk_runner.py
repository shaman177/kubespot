"""Google ADK Agent wrapper with bounded 4-tool execution and deterministic fallback."""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any, cast

from kubespot_common.config import settings
from kubespot_common.http import request_json
from services.agent.tools import (
    ALLOWED_TOOLS,
    get_cluster_metrics,
    get_resource_forecast,
    retrieve_scheduling_policy,
)
from services.rag.engine import (
    is_decision_question,
    match_decisions_for_question,
    summarize_decision_record,
)

DEFAULT_ADK_TIMEOUT_SECONDS = 10.0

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
        tools=cast(list[Any], ALLOWED_TOOLS),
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
                    str(p.text) for p in event.content.parts if getattr(p, "text", None)
                ).strip()
        return final_text or None
    except Exception:  # noqa: BLE001
        return None


def deterministic_fallback_explain(
    question: str,
    decision_id: str | None = None,
) -> dict[str, Any]:
    """Deterministic explanation when Gemini/Ollama are unavailable or timed out."""
    metrics = get_cluster_metrics()
    forecast_data = get_resource_forecast()
    policy_res = retrieve_scheduling_policy(question)
    chunks = list(policy_res.get("chunks") or [])
    cluster = metrics.get("cluster") or {}
    nodes = metrics.get("nodes") or []

    matched_decisions: list[dict[str, Any]] = []
    if decision_id:
        ok_d, _, d_body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + f"/api/v1/decisions/{decision_id}",
            timeout=2.5,
            retries=0,
        )
        if ok_d and isinstance(d_body, dict) and d_body.get("decision_id"):
            matched_decisions = [d_body]
    if not matched_decisions:
        ok_dl, _, dl_body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + "/api/v1/decisions?limit=25",
            timeout=2.5,
            retries=0,
        )
        all_decs = list(dl_body.get("decisions") or []) if ok_dl and isinstance(dl_body, dict) else []
        matched_decisions = match_decisions_for_question(question, all_decs)
        dec_intent = is_decision_question(question, all_decs)
    else:
        dec_intent = True

    if matched_decisions and not chunks:
        chunks = list((policy_res.get("all_candidates") or [])[:2])

    decision_block = ""
    if matched_decisions:
        decision_block = "\n".join(f"- {summarize_decision_record(d)}" for d in matched_decisions) + "\n\n"

    node_lines = []
    for n in nodes:
        m = n.get("metrics") or {}
        f = n.get("forecast") or {}
        cpu_cur = f"{m['cpu_pct']}%" if m.get("cpu_pct") is not None else "no data"
        cpu_pred = f"{f['predicted_cpu_pct']}%" if f.get("predicted_cpu_pct") is not None else "n/a"
        node_lines.append(f"- `{n['name']}` ({n['status']}): CPU now {cpu_cur}, predicted 5m CPU {cpu_pred}")

    sources = [
        {
            "source": f"decision:{d['decision_id']}",
            "distance": 0.0,
            "excerpt": summarize_decision_record(d)[:220],
        }
        for d in matched_decisions
    ] + [
        {"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]}
        for c in chunks
    ]

    if not chunks and not matched_decisions:
        if dec_intent:
            answer = (
                f"Cluster `{cluster.get('name', settings.cluster_name)}`: "
                f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
                f"{cluster.get('pods', 0)} pods.\n\n"
                "No matching scheduling decision recorded yet."
            )
            return {
                "answer": answer,
                "sources": [],
                "engine_used": "deterministic_template",
                "tool_calls": ["get_cluster_metrics", "get_resource_forecast", "retrieve_scheduling_policy"],
                "live_state": cluster,
            }
        return {
            "answer": (
                f"Cluster `{cluster.get('name', settings.cluster_name)}`: "
                f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
                f"{cluster.get('pods', 0)} pods.\n\n"
                "No matching policy or scheduling record found for that question."
            ),
            "sources": [],
            "engine_used": "guardrail",
            "tool_calls": ["get_cluster_metrics", "retrieve_scheduling_policy"],
            "live_state": cluster,
        }

    eval_sum = forecast_data.get("evaluation_summary") or {}
    mae_note = (
        f"Forecast checks: {eval_sum.get('total_checks', 0)} (CPU MAE: {eval_sum.get('cpu_mae')}%)."
        if eval_sum
        else ""
    )
    policy_lines = [f"- **{c['source']}**: {c['content']}" for c in chunks]
    sections = [
        f"Measured cluster state (`{cluster.get('name', settings.cluster_name)}`): "
        f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
        f"{cluster.get('pods', 0)} pods. {mae_note}".strip()
    ]
    if decision_block:
        sections.append("Decision records:\n" + decision_block.strip())
    if node_lines:
        sections.append("Nodes:\n" + "\n".join(node_lines))
    if policy_lines:
        sections.append("Grounded policy citations:\n" + "\n".join(policy_lines))

    return {
        "answer": "\n\n".join(sections),
        "sources": sources,
        "engine_used": "deterministic_template",
        "tool_calls": ["get_cluster_metrics", "get_resource_forecast", "retrieve_scheduling_policy"],
        "live_state": cluster,
    }


async def _run_adk_once_isolated(prompt: str, timeout_seconds: float) -> str | None:
    """Run ADK in a worker thread so sync tool HTTP calls never deadlock the API event loop."""

    def _thread_main() -> str | None:
        async def _bounded() -> str | None:
            return await asyncio.wait_for(_run_adk_async(prompt), timeout=timeout_seconds)

        return asyncio.run(_bounded())

    try:
        return await asyncio.wait_for(asyncio.to_thread(_thread_main), timeout=timeout_seconds + 2.0)
    except Exception:  # noqa: BLE001
        return None


async def _run_adk_with_retry(
    prompt: str,
    *,
    timeout_seconds: float = DEFAULT_ADK_TIMEOUT_SECONDS,
    max_attempts: int = 2,
) -> str | None:
    for attempt in range(max_attempts):
        ans = await _run_adk_once_isolated(prompt, timeout_seconds)
        if ans:
            return ans
        if attempt + 1 < max_attempts:
            continue
    return None


def _lookup_matched_decisions(question: str, decision_id: str | None) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    if decision_id:
        ok_d, _, d_body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + f"/api/v1/decisions/{decision_id}",
            timeout=2.5,
            retries=0,
        )
        if ok_d and isinstance(d_body, dict) and d_body.get("decision_id"):
            matched = [d_body]
    if not matched:
        ok_dl, _, dl_body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + "/api/v1/decisions?limit=25",
            timeout=2.5,
            retries=0,
        )
        all_decs = list(dl_body.get("decisions") or []) if ok_dl and isinstance(dl_body, dict) else []
        matched = match_decisions_for_question(question, all_decs)
    return matched


async def answer_question(
    question: str,
    decision_id: str | None = None,
    backend: str | None = None,
    *,
    adk_timeout_seconds: float = DEFAULT_ADK_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Answer via Google ADK (bounded + 1 retry), else RAG/Ollama, else deterministic template. Never 503."""
    if backend in (None, "auto", "gemini") and os.environ.get("GEMINI_API_KEY"):
        matched_decisions = await asyncio.to_thread(_lookup_matched_decisions, question, decision_id)
        decision_ctx = "\n".join(summarize_decision_record(d) for d in matched_decisions)
        prompt = question
        if decision_ctx:
            prompt = f"Structured decision records:\n{decision_ctx}\n\nQuestion: {question}"
        elif decision_id:
            prompt = f"Decision ID context: {decision_id}\n\nQuestion: {question}"

        adk_answer = await _run_adk_with_retry(prompt, timeout_seconds=adk_timeout_seconds, max_attempts=2)
        if adk_answer:
            metrics = await asyncio.to_thread(get_cluster_metrics)
            policy_res = await asyncio.to_thread(retrieve_scheduling_policy, question)
            chunks = policy_res.get("chunks") or []
            if matched_decisions and not chunks:
                chunks = list((policy_res.get("all_candidates") or [])[:2])
            sources = [
                {
                    "source": f"decision:{d['decision_id']}",
                    "distance": 0.0,
                    "excerpt": summarize_decision_record(d)[:220],
                }
                for d in matched_decisions
            ] + [
                {"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]}
                for c in chunks
            ]
            return {
                "answer": adk_answer,
                "sources": sources,
                "engine_used": f"adk:{settings.gemini_model}",
                "tool_calls": [t.__name__ for t in ALLOWED_TOOLS],
                "live_state": metrics.get("cluster", {}),
            }

    if backend in (None, "auto", "ollama") and os.getenv("KUBESPOT_RAG_URL"):
        ok_r, _, rag_body = await asyncio.to_thread(
            request_json,
            "POST",
            settings.rag_url.rstrip("/") + "/answer",
            json_body={"question": question, "backend": "ollama"},
            timeout=5.0,
            retries=0,
        )
        if ok_r and isinstance(rag_body, dict) and str(rag_body.get("engine_used", "")).startswith("ollama"):
            return {
                **rag_body,
                "tool_calls": ["retrieve_scheduling_policy", "get_cluster_metrics"],
            }

    return await asyncio.to_thread(deterministic_fallback_explain, question, decision_id=decision_id)
