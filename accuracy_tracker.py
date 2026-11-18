"""Closed-loop validation: compare predicted CPU with the real value later.

Run this a few minutes after KubeSopt schedules a pod. It rewrites nothing in
the decision log; it appends one record per check to ``prediction_checks.jsonl``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime

import requests

from config import settings

# The ML service predicts CPU five minutes after the decision.
PREDICTION_HORIZON_SECONDS = 300

# The @ modifier must sit on a vector selector, so it goes on the range selector
# itself rather than at the end of the whole expression.
CPU_AT_TIME_QUERY = (
    '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m] @ {ts})) * 100)'
)


def parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def load_decisions(path=None) -> list[dict]:
    file = path or settings.log_file
    if not file.exists():
        return []
    entries = []
    with file.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


def query_cpu_at(instance: str, timestamp: float) -> float | None:
    query = CPU_AT_TIME_QUERY.replace("{ts}", str(int(timestamp)))
    try:
        response = requests.get(
            settings.prometheus_url, params={"query": query}, timeout=5
        )
        response.raise_for_status()
        results = response.json().get("data", {}).get("result", [])
    except Exception:  # noqa: BLE001 - a missing sample is not fatal
        return None

    wanted = instance.split(":")[0]
    for item in results:
        metric_instance = str(item.get("metric", {}).get("instance", ""))
        if metric_instance == instance or metric_instance.split(":")[0] == wanted:
            try:
                return float(item["value"][1])
            except (KeyError, IndexError, TypeError, ValueError):
                return None
    return None


def build_checks(
    decisions: list[dict],
    query: Callable[[str, float], float | None],
    now: datetime | None = None,
    min_age_seconds: int = 300,
    limit: int = 10,
    horizon_seconds: int = PREDICTION_HORIZON_SECONDS,
) -> list[dict]:
    now = now or datetime.now(UTC)
    checks: list[dict] = []

    for entry in reversed(decisions):
        if entry.get("status", "scheduled") not in ("scheduled", "dry_run"):
            continue
        decided_at = parse_timestamp(entry.get("timestamp", ""))
        if decided_at is None:
            continue
        if (now - decided_at).total_seconds() < max(min_age_seconds, horizon_seconds):
            continue

        chosen = entry.get("selected_node")
        candidate = next(
            (
                c
                for c in entry.get("candidates", [])
                if c.get("node_name") == chosen
            ),
            None,
        )
        if not candidate or candidate.get("predicted_cpu_5m") is None:
            continue
        instance = f"{candidate.get('ip')}:{settings.node_exporter_port}"
        # The model predicts five minutes ahead, so compare against CPU measured
        # one horizon after the decision, not at the decision itself.
        target = decided_at.timestamp() + horizon_seconds
        actual = query(instance, target)
        if actual is None:
            continue

        predicted = float(candidate["predicted_cpu_5m"])
        checks.append(
            {
                "checked_at": now.isoformat(),
                "decision_timestamp": entry.get("timestamp"),
                "target_timestamp": datetime.fromtimestamp(target, UTC).isoformat(),
                "pod": entry.get("pod"),
                "node": chosen,
                "predicted_cpu_5m": round(predicted, 2),
                "actual_cpu": round(actual, 2),
                "abs_error": round(abs(actual - predicted), 2),
            }
        )
        if len(checks) >= limit:
            break
    return checks


def append_checks(checks: list[dict]) -> None:
    if not checks:
        return
    existing = {
        (check.get("decision_timestamp"), check.get("node"))
        for check in load_checks()
    }
    fresh = [
        check
        for check in checks
        if (check.get("decision_timestamp"), check.get("node")) not in existing
    ]
    if not fresh:
        return
    settings.prediction_checks_path.parent.mkdir(parents=True, exist_ok=True)
    with settings.prediction_checks_path.open("a", encoding="utf-8") as handle:
        for check in fresh:
            handle.write(json.dumps(check, ensure_ascii=False) + "\n")


def load_checks() -> list[dict]:
    path = settings.prediction_checks_path
    if not path.exists():
        return []
    checks = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                checks.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return checks


def summarize_checks(checks: list[dict]) -> dict:
    if not checks:
        return {"count": 0, "mae": None}
    errors = [float(check["abs_error"]) for check in checks if "abs_error" in check]
    return {
        "count": len(errors),
        "mae": round(sum(errors) / len(errors), 2) if errors else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate KubeSopt CPU predictions")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument(
        "--min-age",
        type=int,
        default=PREDICTION_HORIZON_SECONDS,
        help="Seconds a decision must age before it can be checked (clamped to the 5m horizon)",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    checks = build_checks(
        load_decisions(), query_cpu_at, min_age_seconds=args.min_age, limit=args.limit
    )
    if not checks:
        print(
            "No checks produced. Decisions must be older than the five-minute "
            "forecast horizon and Prometheus must retain a sample for "
            "decision time + 5 minutes."
        )
        return
    print(json.dumps(checks, indent=2))
    if not args.dry_run:
        append_checks(checks)
        print(summarize_checks(load_checks()))


if __name__ == "__main__":
    main()
