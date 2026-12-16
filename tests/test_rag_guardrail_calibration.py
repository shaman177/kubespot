"""F7 tests: guardrail calibration (24 labelled questions), decision routing, ADK timeout+retry, and live Gemini smoke."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app as create_backend_app
from kubespot_common.config import settings
from services.agent import adk_runner
from services.rag.embeddings import embed_text
from services.rag.engine import RagPolicyEngine, parse_policy_file
from tests.test_rag_and_agent import _bridge_http

IN_SCOPE_QUESTIONS = [
    "What are the minimum CPU and memory reservations for batch workloads?",
    "How does KubeSpot scoring formula weight priority and efficiency?",
    "When does reclamation evict batch pods for critical workloads?",
    "What happens during forecast fallback when ML is unavailable?",
    "How are grace periods and PodDisruptionBudgets handled during eviction?",
    "What namespaces are protected from reclamation?",
    "How do priority classes separate critical and batch pods?",
    "How does safety validation gate every action?",
    "How does interruption cost prioritize checkpointable pods?",
    "How are deadlines protected before evicting a workload?",
    "How does fairness and quota prevent starvation?",
    "How do node taints and affinity affect placement?",
    "How does audit logging and correlation tracking work?",
    "What causes OOMKilled and Pending pod diagnostics?",
]

OUT_OF_SCOPE_QUESTIONS = [
    "What is the recipe for chocolate chip cookies?",
    "Who won the FIFA World Cup in 2022?",
    "How do I tune a six-string acoustic guitar?",
    "What is the capital city of France and its population?",
    "Recommend a sci-fi movie to watch tonight.",
    "How to bake sourdough bread at home?",
    "Explain photosynthesis in flowering plants.",
    "What are the symptoms of seasonal flu?",
    "Write a poem about autumn leaves falling.",
    "How do I change a flat tire on a bicycle?",
]


def test_rag_guardrail_calibration_precision_and_recall():
    chunks = [
        c
        for p in sorted(Path("policies").glob("*.md"))
        for c in parse_policy_file(p)["chunks"]
    ]
    assert len(chunks) >= 16

    def min_distance(q: str) -> float:
        qv = embed_text(q)
        return min(
            max(0.0, 1.0 - sum(a * b for a, b in zip(qv, c["embedding"], strict=True)))
            for c in chunks
        )

    th = settings.rag_max_distance
    tp = sum(min_distance(q) <= th for q in IN_SCOPE_QUESTIONS)
    fn = len(IN_SCOPE_QUESTIONS) - tp
    fp = sum(min_distance(q) <= th for q in OUT_OF_SCOPE_QUESTIONS)
    tn = len(OUT_OF_SCOPE_QUESTIONS) - fp

    precision = tp / max(1, tp + fp)
    recall = tp / len(IN_SCOPE_QUESTIONS)
    assert tp == len(IN_SCOPE_QUESTIONS) and fn == 0
    assert fp == 0 and tn == len(OUT_OF_SCOPE_QUESTIONS)
    assert precision == pytest.approx(1.0)
    assert recall == pytest.approx(1.0)


def test_decision_questions_bypass_vector_guardrail_with_citations(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f7_decision.db'}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    hdr = {"Authorization": f"Bearer {settings.internal_token}"}

    backend_client.post(
        "/internal/v1/nodes/sync",
        headers=hdr,
        json={
            "nodes": [
                {"name": "worker-1", "ready": True, "status": "Ready", "cpu_allocatable_cores": 8.0, "memory_allocatable_mb": 8192.0},
                {"name": "worker-2", "ready": True, "status": "Ready", "cpu_allocatable_cores": 8.0, "memory_allocatable_mb": 8192.0},
            ]
        },
    )
    backend_client.post(
        "/internal/v1/decisions",
        headers=hdr,
        json={
            "decision_id": "dec-crit-99",
            "correlation_id": "corr-crit-99",
            "created_at": datetime.now(UTC).isoformat(),
            "pod_namespace": "default",
            "pod_name": "crit-api",
            "status": "scheduled",
            "selected_node": "worker-2",
            "winning_score": 84.5,
            "scoring_mode": "ml",
            "tie_break_rule": "highest_score",
            "safety_verdict": "approved",
            "candidates": [
                {"node_name": "worker-2", "cpu_now": 18.0, "predicted_cpu_5m": 21.0, "predicted_memory_5m": 25.0, "suitability_score": 84.5}
            ],
        },
    )

    _bridge_http(monkeypatch, backend_client)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("services.rag.engine.ask_ollama", lambda _p: None)
    monkeypatch.setattr("services.rag.engine.ask_gemini", lambda _p: None)

    rag = RagPolicyEngine()
    rag.reindex()

    # Exact question that previously failed at distance 0.7825 > 0.72
    ans1 = rag.answer("Why was the latest pod placed on its selected node?")
    assert ans1["engine_used"] != "guardrail"
    assert "dec-crit-99" in ans1["answer"]
    assert "worker-2" in ans1["answer"]
    assert any(s["source"] == "decision:dec-crit-99" for s in ans1["sources"])

    # Pod-named question via Backend /api/v1/assistant/query (embedded path, never 503)
    resp = backend_client.post(
        "/api/v1/assistant/query",
        json={"question": "Why did pod crit-api land on worker-2?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine_used"] != "guardrail"
    assert "crit-api" in body["answer"]
    assert "worker-2" in body["answer"]
    assert body["live_state"]["nodes"] == 2

    # Out-of-scope question still blocked by guardrail with HTTP 200
    oos = backend_client.post(
        "/api/v1/assistant/query",
        json={"question": "How do I tune a six-string acoustic guitar?"},
    )
    assert oos.status_code == 200
    assert oos.json()["engine_used"] == "guardrail"


def test_adk_timeout_retries_once_and_falls_back_without_503(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f7_timeout.db'}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    _bridge_http(monkeypatch, backend_client)
    RagPolicyEngine().reindex()
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-for-timeout-test")

    attempts = {"count": 0}

    async def hanging_adk(_prompt: str):
        attempts["count"] += 1
        await asyncio.sleep(0.5)
        return "too late"

    monkeypatch.setattr(adk_runner, "_run_adk_async", hanging_adk)
    res = asyncio.run(
        adk_runner.answer_question(
            "What are the minimum CPU reservations?",
            adk_timeout_seconds=0.05,
        )
    )
    assert attempts["count"] == 2  # initial + 1 retry
    assert res["engine_used"] == "deterministic_template"
    assert "answer" in res


def test_assistant_mocked_llm_response(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f7_llm.db'}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    _bridge_http(monkeypatch, backend_client)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")

    async def fake_adk(_prompt: str):
        return "Mocked Gemini explanation citing policies/03-minimum-reservations.md."

    monkeypatch.setattr(adk_runner, "_run_adk_async", fake_adk)
    resp = backend_client.post(
        "/api/v1/assistant/query",
        json={"question": "What are the minimum CPU reservations?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["engine_used"].startswith("adk:")
    assert "Mocked Gemini explanation" in body["answer"]


@pytest.mark.skipif(not os.getenv("GEMINI_API_KEY"), reason="GEMINI_API_KEY not set")
def test_live_gemini_adk_smoke_when_key_present(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f7_live_gemini.db'}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    _bridge_http(monkeypatch, backend_client)
    RagPolicyEngine().reindex()
    resp = backend_client.post(
        "/api/v1/assistant/query",
        json={"question": "What are the minimum CPU reservations for batch pods?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"]
    # Either live ADK succeeds OR graceful fallback reports deterministic_template (never 503)
    assert body["engine_used"].startswith("adk:") or body["engine_used"] == "deterministic_template"


def test_rag_engine_llm_chains_and_empty_decision_routing(tmp_path, monkeypatch):
    from services.rag import engine as rag_mod

    backend_db.configure_database(f"sqlite:///{tmp_path / 'f11_rag.db'}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    _bridge_http(monkeypatch, backend_client)

    eng = RagPolicyEngine()
    eng.reindex()

    # Empty decision intent returns structured_decision prompt guidance cleanly
    res_empty_dec = eng.answer("Why did pod ghost-pod land on worker-9?")
    assert res_empty_dec["engine_used"] == "structured_decision"
    assert "No scheduling decisions" in res_empty_dec["answer"]

    # Backend unreachable branch of fetch_live_state()
    monkeypatch.setattr(rag_mod, "request_json", lambda *a, **kw: (False, 0, {}))
    live_down = rag_mod.fetch_live_state()
    assert live_down["available"] is False

    # Restoring bridged HTTP for answer() paths
    _bridge_http(monkeypatch, backend_client)

    # ask_gemini with mocked client vs missing key
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert rag_mod.ask_gemini("hi") is None

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(rag_mod, "ask_gemini", lambda p: "Gemini answer citing policy.")
    res_gem = eng.answer("What are the minimum CPU reservations?", backend="gemini")
    assert res_gem["engine_used"].startswith("gemini:")

    # ask_ollama mocked path (qwen3 strip <think>)
    class _FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    from types import SimpleNamespace

    monkeypatch.setattr(
        rag_mod,
        "settings",
        SimpleNamespace(**{**rag_mod.settings.__dict__, "ollama_model": "qwen3:8b"}),
    )
    monkeypatch.setattr(
        rag_mod.requests,
        "get",
        lambda *a, **kw: _FakeResp({"models": [{"name": "qwen3:8b"}]}),
    )
    monkeypatch.setattr(
        rag_mod.requests,
        "post",
        lambda *a, **kw: _FakeResp({"response": "<think>internal</think>Grounded Ollama answer."}),
    )
    assert rag_mod.ask_ollama("prompt") == "Grounded Ollama answer."

    res_ol = eng.answer("What are the minimum CPU reservations?", backend="ollama")
    assert res_ol["engine_used"] == "ollama:qwen3:8b"
    assert res_ol["answer"] == "Grounded Ollama answer."
