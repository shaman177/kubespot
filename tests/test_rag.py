import dataclasses
import json

import rag_engine
from config import settings


def test_summarize_scheduled_entry():
    entry = {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "pod": "default/demo",
        "status": "scheduled",
        "selected_node": "worker-1",
        "winning_score": 130.5,
        "tie_break": {"rule": "highest_score"},
        "candidates": [
            {
                "node_name": "worker-1",
                "cpu_now": 10.0,
                "cpu_slope": 1.0,
                "predicted_cpu_5m": 12.0,
                "ram_avail_mb": 4000,
                "pod_count": 3,
                "suitability_score": 130.5,
            }
        ],
    }
    text = rag_engine.summarize_log(entry)
    assert "worker-1" in text
    assert "130.5" in text
    assert "12.0" in text


def test_summarize_unschedulable_entry():
    entry = {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "pod": "default/demo",
        "status": "unschedulable",
        "filtered_out": [{"node_name": "worker-2", "reason": "insufficient CPU"}],
    }
    text = rag_engine.summarize_log(entry)
    assert "could not be placed" in text
    assert "insufficient CPU" in text


def test_guardrail_threshold():
    assert rag_engine.is_relevant(0.1)
    assert not rag_engine.is_relevant(0.99)
    assert not rag_engine.is_relevant(None)


def test_build_documents_includes_logs_and_knowledge(tmp_path, monkeypatch):
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    (knowledge / "note.md").write_text("# Note\nKubeSopt explains scheduling.", encoding="utf-8")
    log_file = tmp_path / "logs.jsonl"
    log_file.write_text(
        json.dumps(
            {
                "timestamp": "2026-01-01T00:00:00+00:00",
                "pod": "default/demo",
                "status": "scheduled",
                "selected_node": "worker-1",
                "winning_score": 101.0,
                "candidates": [],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    patched = dataclasses.replace(
        settings, knowledge_dir=knowledge, log_file=log_file
    )
    monkeypatch.setattr(rag_engine, "settings", patched)

    docs = rag_engine.build_documents()
    ids = [doc_id for doc_id, _, _ in docs]
    assert len(ids) == len(set(ids))
    assert any(doc_id.startswith("doc_") for doc_id in ids)
    assert any(doc_id.startswith("log_") for doc_id in ids)
