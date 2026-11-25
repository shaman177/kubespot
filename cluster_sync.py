"""Synchronize KubeSopt state between the cluster, local files and the UI.

Three sources of truth are bridged here:

* the scheduler pod's decision log (hostPath ``/var/log/kubesopt``) is merged
  into the local ``scheduling_logs.jsonl`` so the dashboard and the RAG index
  always see every decision;
* live cluster state (nodes, pods, events) is read with ``kubectl``;
* service health (Docker, scheduler, ML, Prometheus, Node Lab) is probed.

Every subprocess call is short-lived, shell-free and fails soft: when kubectl or
Docker is unavailable the callers receive ``available: False`` instead of an
exception, which keeps the dashboard usable offline.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from config import settings

REMOTE_LOG_PATH = "/var/log/kubesopt/scheduling_logs.jsonl"
SCHEDULER_NAMESPACE = "kubesopt"
SYSTEM_NAMESPACES = frozenset({"kube-system", "local-path-storage", "monitoring"})


# ------------------------------------------------------------------- subprocess
def _run(cmd: list[str], timeout: float = 10.0) -> tuple[bool, str]:
    """Run a command without a shell; return ``(ok, stdout_or_error)``."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "").strip()
    return True, proc.stdout or ""


def _kubectl_context() -> str | None:
    """Prefer any context with 'kubesopt' in the name, else the current one."""
    ok, out = _run(["kubectl", "config", "get-contexts", "-o", "name"], timeout=6)
    contexts = [line.strip() for line in out.splitlines() if line.strip()] if ok else []
    preferred = next((ctx for ctx in contexts if "kubesopt" in ctx), None)
    if preferred:
        return preferred
    ok, current = _run(["kubectl", "config", "current-context"], timeout=6)
    if ok and current.strip():
        return current.strip()
    return contexts[0] if contexts else None


def _kubectl(args: list[str], timeout: float = 10.0) -> tuple[bool, str]:
    context = _kubectl_context()
    if context is None:
        return False, "kubectl not found on PATH"
    cmd = ["kubectl", "--context", context, *args]
    return _run(cmd, timeout)


def _kubectl_json(args: list[str], timeout: float = 10.0) -> tuple[dict | None, str]:
    ok, out = _kubectl(args, timeout)
    if not ok:
        return None, out[:300]
    try:
        doc = json.loads(out)
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON from kubectl: {exc}"
    if not isinstance(doc, dict):
        return None, "unexpected kubectl payload"
    return doc, ""


# ------------------------------------------------------------- decision log sync
def _entry_key(entry: dict) -> tuple[str, str, str]:
    return (
        str(entry.get("timestamp", "")),
        str(entry.get("pod", "")),
        str(entry.get("status", "")),
    )


def parse_jsonl(text: str) -> list[dict]:
    entries: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def merge_entries(local: list[dict], remote: list[dict]) -> list[dict]:
    """Union both logs, de-duplicated by (timestamp, pod, status), time-sorted."""
    merged: dict[tuple[str, str, str], dict] = {}
    for entry in [*local, *remote]:
        if isinstance(entry, dict):
            merged[_entry_key(entry)] = entry
    return sorted(merged.values(), key=lambda e: str(e.get("timestamp", "")))


def fetch_remote_log() -> tuple[str | None, str]:
    """Read the scheduler pod's decision log; ``(None, error)`` when unreachable."""
    ok, out = _kubectl(
        [
            "-n",
            SCHEDULER_NAMESPACE,
            "exec",
            "deployment/kubesopt-scheduler",
            "--",
            "cat",
            REMOTE_LOG_PATH,
        ],
        timeout=8,
    )
    if not ok:
        return None, (out or "kubectl exec failed")[:300]
    return out, ""


def sync_decisions(path: Path | None = None) -> dict[str, Any]:
    """Merge the pod log into the local JSONL file. Never discards local rows."""
    target = path or settings.log_file
    local = _read_jsonl(target)
    synced_at = datetime.now(UTC).isoformat(timespec="seconds")

    remote_text, error = fetch_remote_log()
    if remote_text is None:
        return {
            "available": False,
            "error": error,
            "local": len(local),
            "merged": len(local),
            "added": 0,
            "synced_at": synced_at,
        }

    remote = parse_jsonl(remote_text)
    merged = merge_entries(local, remote)
    local_keys = {_entry_key(entry) for entry in local}
    added = sum(1 for entry in merged if _entry_key(entry) not in local_keys)
    if merged != local:
        _write_jsonl(target, merged)
    return {
        "available": True,
        "error": "",
        "local": len(local),
        "remote": len(remote),
        "merged": len(merged),
        "added": added,
        "synced_at": synced_at,
    }


def _read_jsonl(path: Path) -> list[dict]:
    try:
        return parse_jsonl(path.read_text(encoding="utf-8"))
    except OSError:
        return []


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f"{path.name}.tmp"
    tmp.write_text(
        "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries),
        encoding="utf-8",
        newline="\n",
    )
    tmp.replace(path)


# ------------------------------------------------------------ live cluster state
def age(iso: str) -> str:
    try:
        stamp = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return "-"
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    seconds = max(0.0, (datetime.now(UTC) - stamp).total_seconds())
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"


def parse_nodes(items: list[dict]) -> list[dict]:
    rows = []
    for item in items:
        meta = item.get("metadata", {}) or {}
        status = item.get("status", {}) or {}
        conditions = {
            cond.get("type"): cond.get("status")
            for cond in status.get("conditions", []) or []
        }
        labels = meta.get("labels", {}) or {}
        roles = [
            key.split("/", 1)[1]
            for key in labels
            if key.startswith("node-role.kubernetes.io/")
        ]
        rows.append(
            {
                "name": meta.get("name", ""),
                "status": "Ready" if conditions.get("Ready") == "True" else "NotReady",
                "roles": ", ".join(roles) or "-",
                "version": (status.get("nodeInfo") or {}).get("kubeletVersion", ""),
                "unschedulable": bool((item.get("spec") or {}).get("unschedulable")),
                "age": age(meta.get("creationTimestamp", "")),
            }
        )
    return sorted(rows, key=lambda row: row["name"])


def parse_pods(items: list[dict]) -> list[dict]:
    rows = []
    for item in items:
        meta = item.get("metadata", {}) or {}
        status = item.get("status", {}) or {}
        containers = status.get("containerStatuses") or []
        rows.append(
            {
                "namespace": meta.get("namespace", ""),
                "name": meta.get("name", ""),
                "node": (item.get("spec") or {}).get("nodeName", ""),
                "phase": status.get("phase", "Unknown"),
                "ready": (
                    f"{sum(1 for c in containers if c.get('ready'))}/{len(containers)}"
                    if containers
                    else "-"
                ),
                "restarts": sum(
                    int(c.get("restartCount", 0) or 0) for c in containers
                ),
                "age": age(meta.get("creationTimestamp", "")),
            }
        )
    return sorted(rows, key=lambda row: (row["namespace"], row["name"]))


def _event_time(item: dict) -> str:
    raw = (
        item.get("lastTimestamp")
        or item.get("firstTimestamp")
        or (item.get("metadata") or {}).get("creationTimestamp")
        or ""
    )
    if isinstance(raw, (int, float)) and raw:
        seconds = raw / 1000 if raw > 1e12 else raw
        try:
            return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds")
        except (OSError, OverflowError, ValueError):
            return ""
    return str(raw)


def parse_events(items: list[dict], limit: int = 20) -> list[dict]:
    rows = []
    for item in items:
        involved = item.get("involvedObject") or {}
        rows.append(
            {
                "time": _event_time(item),
                "namespace": involved.get("namespace", "")
                or (item.get("metadata") or {}).get("namespace", ""),
                "type": item.get("type", ""),
                "object": (
                    f"{involved.get('kind', '')}/{involved.get('name', '')}"
                ).strip("/"),
                "reason": item.get("reason", ""),
                "message": str(item.get("message", "") or "")[:160],
            }
        )
    rows.sort(key=lambda row: row["time"], reverse=True)
    return rows[:limit]


def cluster_snapshot() -> dict[str, Any]:
    """Live nodes/pods/events; ``available: False`` when kubectl cannot answer."""
    context = _kubectl_context()
    empty: dict[str, Any] = {
        "available": False,
        "error": "",
        "context": context or "",
        "nodes": [],
        "pods": [],
        "events": [],
    }
    if context is None:
        empty["error"] = "kubectl not found on PATH"
        return empty

    nodes_doc, error = _kubectl_json(["get", "nodes", "-o", "json"])
    if nodes_doc is None:
        empty["error"] = error or "cluster unreachable"
        return empty

    pods_doc, _ = _kubectl_json(["get", "pods", "-A", "-o", "json"])
    events_doc, _ = _kubectl_json(["get", "events", "-A", "-o", "json"])
    return {
        "available": True,
        "error": "",
        "context": context,
        "nodes": parse_nodes(nodes_doc.get("items", []) or []),
        "pods": parse_pods((pods_doc or {}).get("items", []) or []),
        "events": parse_events((events_doc or {}).get("items", []) or []),
    }


# ------------------------------------------------------------------ service health
def _http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        return requests.get(url, timeout=timeout).status_code < 400
    except requests.RequestException:
        return False


def _check(name: str, ok: bool, value: str, detail: str) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "value": value, "detail": detail}


def service_health() -> dict[str, Any]:
    """Probe Docker, the scheduler deployment and every HTTP service."""
    checks: dict[str, dict[str, Any]] = {}

    ok, version = _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=6)
    checks["docker"] = _check(
        "Docker", ok, (version.strip() if ok else "DOWN"), "docker daemon"
    )

    deploy, error = _kubectl_json(
        [
            "-n",
            SCHEDULER_NAMESPACE,
            "get",
            "deployment/kubesopt-scheduler",
            "-o",
            "json",
        ],
        timeout=8,
    )
    if deploy:
        ready = (deploy.get("status") or {}).get("readyReplicas") or 0
        wanted = (deploy.get("spec") or {}).get("replicas") or 0
        checks["scheduler"] = _check(
            "Scheduler", ready == wanted and wanted > 0, f"{ready}/{wanted}",
            "kubesopt-scheduler deployment",
        )
    else:
        checks["scheduler"] = _check(
            "Scheduler", False, "DOWN", (error or "deployment not found")[:200]
        )

    ml_url = settings.ml_service_url.replace("/predict", "/health")
    checks["ml"] = _check("ML service", _http_ok(ml_url), "", ml_url)

    prom_base = settings.prometheus_url.split("/api/")[0].rstrip("/")
    prom_url = f"{prom_base}/-/healthy"
    checks["prometheus"] = _check(
        "Prometheus", _http_ok(prom_url), "", prom_url
    )

    lab_url = settings.lab_url.rstrip("/") + "/health"
    checks["node_lab"] = _check("Node Lab", _http_ok(lab_url), "", lab_url)

    return {"context": _kubectl_context() or "", "checks": checks}


# ------------------------------------------------------------------- RAG context
def live_context(snapshot: dict[str, Any]) -> str:
    """Compact live-state block injected into RAG prompts."""
    if not snapshot.get("available"):
        return ""
    nodes = snapshot.get("nodes", [])
    pods = snapshot.get("pods", [])
    ready = sum(1 for node in nodes if node["status"] == "Ready")
    lines = [
        f"Live cluster '{snapshot.get('context', '')}': {ready}/{len(nodes)} nodes "
        "Ready - "
        + ", ".join(f"{n['name']} ({n['status']})" for n in nodes)
        + "."
    ]
    phases: dict[str, int] = {}
    for pod in pods:
        phases[pod["phase"]] = phases.get(pod["phase"], 0) + 1
    lines.append(
        f"Live pods ({len(pods)}): "
        + (", ".join(f"{count} {phase}" for phase, count in sorted(phases.items())) or "none")
        + "."
    )
    for pod in pods:
        if pod["namespace"] in ("default", SCHEDULER_NAMESPACE):
            lines.append(
                f"  - {pod['namespace']}/{pod['name']} on "
                f"{pod['node'] or 'unscheduled'}: {pod['phase']} "
                f"(ready {pod['ready']}, restarts {pod['restarts']})"
            )
    return "\n".join(lines)


__all__ = [
    "SYSTEM_NAMESPACES",
    "age",
    "cluster_snapshot",
    "fetch_remote_log",
    "live_context",
    "merge_entries",
    "parse_events",
    "parse_jsonl",
    "parse_nodes",
    "parse_pods",
    "service_health",
    "sync_decisions",
]
