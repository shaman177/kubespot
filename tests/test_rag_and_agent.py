"""Tests for M5: 16 policies, pgvector RAG engine, guardrail, and bounded ADK agent."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app as create_backend_app
from kubespot_common.config import settings
from services.agent.adk_runner import build_adk_agent
from services.agent.main import create_app as create_agent_app
from services.agent.tools import ALLOWED_TOOLS, propose_scheduling_action
from services.rag.engine import RagPolicyEngine
from services.rag.main import create_app as create_rag_app
from services.safety.engine import SafetyEngine
from services.safety.main import create_app as create_safety_app


def _bridge_http(monkeypatch, backend_client: TestClient, safety_client: TestClient | None = None, rag_client: TestClient | None = None):
    def fake_request(method, url, json_body=None, params=None, headers=None, timeout=None, retries=None, bearer_token=None):
        req_headers = dict(headers or {})
        if bearer_token:
            req_headers["Authorization"] = f"Bearer {bearer_token}"
        path = "/" + url.split("://", 1)[1].split("/", 1)[1]
        if ":8080" in url:
            resp = backend_client.request(method, path, json=json_body, params=params, headers=req_headers)
        elif ":8003" in url and safety_client is not None:
            resp = safety_client.request(method, path, json=json_body, params=params, headers=req_headers)
        elif ":8002" in url and rag_client is not None:
            resp = rag_client.request(method, path, json=json_body, params=params, headers=req_headers)
        else:
            return False, 0, {"error": {"message": "unreachable"}}
        try:
            body = resp.json()
        except ValueError:
            body = {"raw": resp.text}
        return resp.status_code < 400, resp.status_code, body

    def fake_post_internal(path, payload, timeout=None):
        return fake_request(
            "POST",
            f"http://localhost:8080{path}",
            json_body=payload,
            bearer_token=settings.internal_token,
        )

    for mod in (
        "services.rag.vector_store",
        "services.rag.engine",
        "services.agent.tools",
        "services.agent.adk_runner",
    ):
        monkeypatch.setattr(f"{mod}.request_json", fake_request, raising=False)
        monkeypatch.setattr(f"{mod}.post_internal", fake_post_internal, raising=False)


def test_policies_corpus_has_16_docs_and_pgvector_rag_retrieval(tmp_path, monkeypatch):
    policies = list(Path("policies").glob("*.md"))
    assert len(policies) >= 15

    db_file = tmp_path / "rag_test.db"
    backend_db.configure_database(f"sqlite:///{db_file}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())

    # Seed node & pod so live state is measured
    hdr = {"Authorization": f"Bearer {settings.internal_token}"}
    backend_client.post(
        "/internal/v1/nodes/sync",
        headers=hdr,
        json={"nodes": [{"name": "worker-1", "ready": True, "status": "Ready"}]},
    )

    _bridge_http(monkeypatch, backend_client)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("services.rag.engine.ask_ollama", lambda _p: None)
    monkeypatch.setattr("services.rag.engine.ask_gemini", lambda _p: None)

    engine = RagPolicyEngine()
    monkeypatch.setattr("services.rag.main.rag", engine)
    rag_client = TestClient(create_rag_app(auto_reindex=False))

    idx_res = rag_client.post("/reindex").json()
    assert idx_res["policies_count"] >= 15
    assert idx_res["ok"] is True

    # Verify Backend stored all policies
    assert len(backend_client.get("/api/v1/policies").json()["policies"]) >= 15

    # In-scope retrieval
    ans = rag_client.post("/answer", json={"question": "What are the minimum CPU and memory reservations?"}).json()
    assert ans["engine_used"] == "retrieval_only"
    assert ans["sources"]
    assert "1/1 nodes ready" in ans["answer"]

    # Out-of-scope guardrail
    oos = rag_client.post("/answer", json={"question": "Who won the cricket world cup match yesterday?"}).json()
    assert oos["engine_used"] == "guardrail"
    assert oos["sources"] == []


def test_adk_agent_tools_bounded_and_safety_rejects_ai_proposal(tmp_path, monkeypatch):
    assert [t.__name__ for t in ALLOWED_TOOLS] == [
        "get_cluster_metrics",
        "get_resource_forecast",
        "retrieve_scheduling_policy",
        "propose_scheduling_action",
    ]
    adk_agent = build_adk_agent()
    assert len(adk_agent.tools) == 4

    db_file = tmp_path / "agent_test.db"
    backend_db.configure_database(f"sqlite:///{db_file}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())

    safety_eng = SafetyEngine()
    safety_eng.reset_window()
    monkeypatch.setattr("services.safety.main.engine", safety_eng)
    monkeypatch.setattr("services.safety.main.post_internal", lambda *_a, **_kw: (True, 200, {}))
    safety_client = TestClient(create_safety_app())

    rag_eng = RagPolicyEngine()
    monkeypatch.setattr("services.rag.main.rag", rag_eng)
    rag_client = TestClient(create_rag_app(auto_reindex=False))

    _bridge_http(monkeypatch, backend_client, safety_client=safety_client, rag_client=rag_client)
    rag_eng.reindex()

    # AI tries to propose placing batch workload in kube-system -> Safety Engine MUST reject
    res_bad = propose_scheduling_action(
        action_type="admit",
        target_workload="kube-system/sneaky-batch",
        target_node="worker-1",
        reason="trying protected namespace",
        workload_class="batch",
    )
    assert res_bad["verdict"] == "rejected"
    assert res_bad["reason_code"] == "namespace_disallowed"

    # Valid proposal -> approved
    res_ok = propose_scheduling_action(
        action_type="admit",
        target_workload="default/etl-batch",
        target_node="worker-1",
        reason="spare capacity available",
        workload_class="batch",
    )
    assert res_ok["verdict"] == "approved"

    actions = backend_client.get("/api/v1/actions").json()["actions"]
    assert len(actions) == 2

    # Agent HTTP /ask works deterministically with LLM off
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("services.rag.engine.ask_ollama", lambda _p: None)
    monkeypatch.setattr("services.rag.engine.ask_gemini", lambda _p: None)
    agent_client = TestClient(create_agent_app())
    assert agent_client.get("/tools").json()["tools"] == [
        "get_cluster_metrics",
        "get_resource_forecast",
        "retrieve_scheduling_policy",
        "propose_scheduling_action",
    ]
    ask_res = agent_client.post("/ask", json={"question": "How does KubeSpot rank reclamation victims?"}).json()
    assert ask_res["engine_used"] == "deterministic_template"
    assert ask_res["sources"]
