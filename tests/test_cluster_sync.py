"""Tests for cluster_sync: log merging, parsing and fail-soft live state."""

from __future__ import annotations

import json

import cluster_sync


def test_parse_jsonl_skips_blanks_and_bad_lines():
    text = '{"a": 1}\n\nnot-json\n{"b": 2}\n'
    assert cluster_sync.parse_jsonl(text) == [{"a": 1}, {"b": 2}]


def test_merge_entries_unions_and_sorts():
    local = [{"timestamp": "2026-01-02T00:00:00", "pod": "b", "status": "scheduled"}]
    remote = [
        {"timestamp": "2026-01-01T00:00:00", "pod": "a", "status": "scheduled"},
        local[0],
    ]
    merged = cluster_sync.merge_entries(local, remote)
    assert len(merged) == 2
    assert merged[0]["pod"] == "a"


def test_merge_entries_deduplicates_by_key():
    entry = {"timestamp": "t1", "pod": "p", "status": "scheduled", "score": 1}
    duplicate = dict(entry, score=999)
    merged = cluster_sync.merge_entries([entry], [duplicate])
    assert len(merged) == 1


def test_sync_decisions_adds_remote_rows(tmp_path, monkeypatch):
    target = tmp_path / "scheduling_logs.jsonl"
    target.write_text(
        json.dumps({"timestamp": "2026-01-01T00:00:00", "pod": "a", "status": "scheduled"})
        + "\n",
        encoding="utf-8",
    )
    remote = "\n".join(
        json.dumps(entry)
        for entry in [
            {"timestamp": "2026-01-01T00:00:00", "pod": "a", "status": "scheduled"},
            {"timestamp": "2026-01-01T00:00:01", "pod": "b", "status": "scheduled"},
        ]
    )
    monkeypatch.setattr(cluster_sync, "fetch_remote_log", lambda: (remote, ""))
    result = cluster_sync.sync_decisions(target)
    assert result["available"] is True
    assert result["added"] == 1
    assert result["merged"] == 2
    rows = cluster_sync.parse_jsonl(target.read_text(encoding="utf-8"))
    assert len(rows) == 2


def test_sync_decisions_fails_soft_when_pod_unreachable(tmp_path, monkeypatch):
    target = tmp_path / "scheduling_logs.jsonl"
    target.write_text('{"timestamp": "t", "pod": "a", "status": "scheduled"}\n', "utf-8")
    monkeypatch.setattr(cluster_sync, "fetch_remote_log", lambda: (None, "no kubectl"))
    result = cluster_sync.sync_decisions(target)
    assert result["available"] is False
    assert result["error"] == "no kubectl"
    assert result["local"] == 1
    # local rows are never discarded
    assert len(cluster_sync.parse_jsonl(target.read_text(encoding="utf-8"))) == 1


def test_parse_nodes_reports_ready_and_roles():
    items = [
        {
            "metadata": {
                "name": "worker-1",
                "labels": {"node-role.kubernetes.io/worker": ""},
                "creationTimestamp": "2026-01-01T00:00:00Z",
            },
            "spec": {},
            "status": {
                "conditions": [{"type": "Ready", "status": "True"}],
                "nodeInfo": {"kubeletVersion": "v1.37.0"},
            },
        }
    ]
    rows = cluster_sync.parse_nodes(items)
    assert rows[0]["status"] == "Ready"
    assert rows[0]["roles"] == "worker"
    assert rows[0]["version"] == "v1.37.0"


def test_parse_pods_uses_nodename_and_counts_restarts():
    items = [
        {
            "metadata": {"name": "p", "namespace": "default"},
            "spec": {"nodeName": "worker-2"},
            "status": {
                "phase": "Running",
                "containerStatuses": [
                    {"ready": True, "restartCount": 2},
                    {"ready": False, "restartCount": 1},
                ],
            },
        }
    ]
    rows = cluster_sync.parse_pods(items)
    assert rows[0]["node"] == "worker-2"
    assert rows[0]["ready"] == "1/2"
    assert rows[0]["restarts"] == 3


def test_parse_events_limits_and_sorts():
    items = [
        {
            "involvedObject": {"namespace": "default", "kind": "Pod", "name": "old"},
            "lastTimestamp": "2026-01-01T00:00:00Z",
            "type": "Normal",
            "reason": "Scheduled",
            "message": "hello",
        },
        {
            "involvedObject": {"namespace": "default", "kind": "Pod", "name": "new"},
            "lastTimestamp": "2026-01-02T00:00:00Z",
            "type": "Warning",
            "reason": "BackOff",
            "message": "x" * 300,
        },
    ]
    rows = cluster_sync.parse_events(items, limit=1)
    assert len(rows) == 1
    assert rows[0]["object"] == "Pod/new"
    assert len(rows[0]["message"]) == 160


def test_live_context_is_empty_when_unavailable():
    assert cluster_sync.live_context({"available": False}) == ""


def test_live_context_lists_nodes_and_pods():
    snapshot = {
        "available": True,
        "context": "kind-kubesopt-cluster",
        "nodes": [
            {"name": "worker", "status": "Ready"},
            {"name": "worker2", "status": "Ready"},
        ],
        "pods": [
            {
                "namespace": "default",
                "name": "demo",
                "node": "worker",
                "phase": "Running",
                "ready": "1/1",
                "restarts": 0,
            }
        ],
    }
    text = cluster_sync.live_context(snapshot)
    assert "2/2 nodes Ready" in text
    assert "worker2" in text
    assert "default/demo on worker: Running" in text


def test_cluster_snapshot_fails_soft_without_kubectl(monkeypatch):
    monkeypatch.setattr(cluster_sync, "_kubectl_context", lambda: None)
    snap = cluster_sync.cluster_snapshot()
    assert snap["available"] is False
    assert snap["nodes"] == []
    assert "kubectl" in snap["error"]
