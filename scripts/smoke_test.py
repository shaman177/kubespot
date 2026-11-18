"""End-to-end smoke test: ML health, scheduling, and decision logging."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import requests

LOG_PATH = "/var/log/kubesopt/scheduling_logs.jsonl"
NAMESPACE = "kubesopt"


def kubectl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", *args], capture_output=True, text=True, check=False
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


def decision_log() -> list[dict]:
    """Prefer the in-cluster log, fall back to a local copy."""
    result = kubectl(
        "-n", NAMESPACE, "exec", "deployment/kubesopt-scheduler",
        "--", "tail", "-n", "50", LOG_PATH,
    )
    if result.returncode == 0 and result.stdout.strip():
        return parse_jsonl(result.stdout)
    local = Path("scheduling_logs.jsonl")
    if local.exists():
        return parse_jsonl(local.read_text(encoding="utf-8"))
    return []


def pod_decision(name: str) -> dict | None:
    for entry in reversed(decision_log()):
        if str(entry.get("pod", "")).split("/")[-1] == name:
            return entry
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ml-url", default="http://localhost:8000/health")
    parser.add_argument("--pod", default="kubesopt-test-pod")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    try:
        health = requests.get(args.ml_url, timeout=5).json()
        print(f"ML service: {health.get('status')} (model {health.get('model')})")
    except Exception as exc:  # noqa: BLE001
        print(f"ML service is not reachable at {args.ml_url}: {exc}")

    kubectl("delete", "pod", args.pod, "--ignore-not-found")
    applied = kubectl("apply", "-f", "test-pod.yaml")
    if applied.returncode != 0:
        print(applied.stderr)
        return 1

    deadline = time.time() + args.timeout
    node = ""
    while time.time() < deadline:
        result = kubectl(
            "get", "pod", args.pod, "-o", "jsonpath={.spec.nodeName}"
        )
        node = result.stdout.strip()
        if node:
            break
        time.sleep(2)

    if not node:
        print(f"Pod {args.pod} was not scheduled within {args.timeout}s.")
        print(kubectl("describe", "pod", args.pod).stdout)
        return 1

    print(f"Pod {args.pod} was scheduled on {node}.")

    decision = None
    for _ in range(15):
        decision = pod_decision(args.pod)
        if decision:
            break
        time.sleep(1)

    if decision is None:
        print("No matching decision found in the scheduler log yet.")
    else:
        print(
            f"Decision: {decision.get('pod')} -> {decision.get('selected_node')} "
            f"(score {decision.get('winning_score')}, "
            f"{len(decision.get('candidates', []))} candidates, "
            f"{len(decision.get('filtered_out', []))} rejected)"
        )

    if not args.keep:
        kubectl("delete", "pod", args.pod, "--ignore-not-found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
