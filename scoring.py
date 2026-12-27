"""Single source of truth for KubeSopt's model features and node scoring.

``train-model.py``, ``ml_service.py`` and ``scheduler.py`` all import from this
module so the feature order and the suitability formula cannot silently drift.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

FEATURES: tuple[str, ...] = (
    "cpu_now",
    "cpu_1m_ago",
    "cpu_5m_avg",
    "cpu_slope",
    "ram_avail_mb",
    "pod_count",
)

# Kept for callers that prefer a list (for example pandas column selection).
FEATURE_NAMES = list(FEATURES)

# |slope| below this value is treated as "no meaningful difference" when
# breaking ties between candidate nodes.
SCORE_EPSILON = 0.05


def cpu_slope(cpu_now: float, cpu_1m_ago: float) -> float:
    """Rate of change used as an engineered feature."""
    return float(cpu_now) - float(cpu_1m_ago)


def build_features(
    *,
    cpu_now: float,
    cpu_1m_ago: float,
    cpu_5m_avg: float,
    ram_avail_mb: float,
    pod_count: int,
) -> list[float]:
    """Return the model input row in the exact order the model was trained on."""
    return [
        float(cpu_now),
        float(cpu_1m_ago),
        float(cpu_5m_avg),
        cpu_slope(cpu_now, cpu_1m_ago),
        float(ram_avail_mb),
        float(pod_count),
    ]


def clamp_cpu(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def suitability_score(
    predicted_cpu_5m: float, ram_avail_mb: float, pod_count: int
) -> float:
    """Higher is better.

    ``(100 - predicted CPU) + free RAM bonus - pod-density penalty``
    is the formula documented in the README and the RAG knowledge base.
    """
    return (
        (100.0 - clamp_cpu(predicted_cpu_5m))
        + (float(ram_avail_mb) / 120.0)
        - (float(pod_count) * 0.5)
    )


def heuristic_score(cpu_now: float, ram_avail_mb: float, pod_count: int) -> float:
    """Offline fallback used when the ML service is unavailable.

    It deliberately reuses ``suitability_score`` with the current CPU as the
    prediction, so fallback and ML scoring have identical semantics.
    """
    return suitability_score(cpu_now, ram_avail_mb, pod_count)


def scores_are_tied(a: float, b: float, epsilon: float = SCORE_EPSILON) -> bool:
    return abs(float(a) - float(b)) <= epsilon


def best_by_score(
    candidates: Sequence[dict], score_key: str = "suitability_score"
) -> dict | None:
    """Return the highest scoring candidate, breaking ties deterministically.

    Ties prefer the node with fewer pods, then the lexicographically smaller
    node name. The scheduler applies a richer tie-break (least recently chosen)
    on top of this helper.
    """
    if not candidates:
        return None
    ordered = sorted(
        candidates,
        key=lambda c: (
            -round(float(c[score_key]), 6),
            int(c.get("pod_count", 0)),
            str(c.get("node_name", "")),
        ),
    )
    return ordered[0]


def pod_priority_score(
    annotations: dict[str, str] | None,
    labels: dict[str, str] | None,
) -> float:
    """Normalize pod priority annotation/label (0..100), defaulting critical=100, batch=20."""
    meta = {**(labels or {}), **(annotations or {})}
    raw = str(meta.get("kubespot.io/priority") or "").strip()
    if raw:
        try:
            return clamp_cpu(float(raw))
        except ValueError:
            pass
    w_class = str(meta.get("kubespot.io/class") or "").strip().lower()
    return 100.0 if w_class == "critical" else 20.0


def pod_deadline_urgency(
    annotations: dict[str, str] | None,
    labels: dict[str, str] | None,
    now: datetime | None = None,
) -> float:
    """Map deadline proximity to 0..100 (tighter deadline -> higher urgency)."""
    meta = {**(labels or {}), **(annotations or {})}
    raw = str(meta.get("kubespot.io/deadline") or "").strip()
    if not raw:
        return 40.0
    now_dt = now or datetime.now(UTC)
    remaining_sec: float | None = None
    try:
        remaining_sec = float(raw)
    except ValueError:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            remaining_sec = (dt - now_dt).total_seconds()
        except ValueError:
            return 40.0
    if remaining_sec <= 0:
        return 100.0
    urgency = 100.0 - (remaining_sec / 3600.0) * 90.0
    return clamp_cpu(max(10.0, urgency))


def interruption_risk(
    annotations: dict[str, str] | None,
    labels: dict[str, str] | None,
    predicted_cpu_5m: float,
) -> float:
    """Estimate interruption cost (0..100); lower when checkpointable, 0 for critical."""
    meta = {**(labels or {}), **(annotations or {})}
    w_class = str(meta.get("kubespot.io/class") or "").strip().lower()
    if w_class == "critical":
        return 0.0
    checkpointable = str(meta.get("kubespot.io/checkpointable") or "").strip().lower() == "true"
    base = clamp_cpu(predicted_cpu_5m) * 0.5
    if checkpointable:
        base *= 0.4
    return round(base, 2)


def compute_weighted_score(
    *,
    annotations: dict[str, str] | None,
    labels: dict[str, str] | None,
    pod_count: int,
    spare_cpu_pct: float,
    spare_memory_mb: float,
    allocatable_memory_mb: float,
    predicted_cpu_5m: float,
    w_priority: float = 0.30,
    w_deadline: float = 0.20,
    w_fairness: float = 0.15,
    w_efficiency: float = 0.25,
    w_interruption: float = 0.10,
    now: datetime | None = None,
) -> dict[str, float]:
    """Compute weighted node score: w1*Priority + w2*Deadline + w3*NodeSpread + w4*Efficiency - w5*InterruptionCost.

    Note: Priority and Deadline are workload-level constants across candidate nodes for a single pod;
    they primarily govern pending queue ordering and reclamation victim protection, whereas NodeSpread
    (pod-count distribution, stored as ``fairness``), Efficiency (predicted CPU/memory headroom),
    and InterruptionCost differentiate candidate nodes.
    """
    prio = pod_priority_score(annotations, labels)
    deadline = pod_deadline_urgency(annotations, labels, now=now)
    fairness = max(0.0, 100.0 - float(pod_count) * 4.0)
    mem_spare_pct = (
        clamp_cpu((float(spare_memory_mb) / float(allocatable_memory_mb)) * 100.0)
        if allocatable_memory_mb > 0
        else 50.0
    )
    efficiency = 0.7 * clamp_cpu(spare_cpu_pct) + 0.3 * mem_spare_pct
    interruption = interruption_risk(annotations, labels, predicted_cpu_5m)
    total = (
        w_priority * prio
        + w_deadline * deadline
        + w_fairness * fairness
        + w_efficiency * efficiency
        - w_interruption * interruption
    )
    return {
        "priority": round(prio, 2),
        "deadline": round(deadline, 2),
        "fairness": round(fairness, 2),
        "efficiency": round(efficiency, 2),
        "interruption_cost": round(interruption, 2),
        "total": round(total, 2),
    }


def choose_best_node(
    candidates: Sequence[dict],
    last_selected: dict[str, float] | None = None,
    score_key: str = "suitability_score",
) -> tuple[dict | None, dict]:
    """Pick top candidate with deterministic tie-breaking: least-recently-selected -> fewest pods -> name."""
    if not candidates:
        return None, {"rule": "no_candidates", "tied_nodes": []}
    top_score = max(float(c[score_key]) for c in candidates)
    tied = [c for c in candidates if scores_are_tied(float(c[score_key]), top_score)]
    if len(tied) == 1:
        winner = tied[0]
        return winner, {"rule": "highest_score", "tied_nodes": [str(winner["node_name"])]}
    history = last_selected or {}
    ordered = sorted(
        tied,
        key=lambda c: (
            history.get(str(c["node_name"]), -1.0),
            int(c.get("pod_count", 0)),
            str(c.get("node_name", "")),
        ),
    )
    winner = ordered[0]
    return winner, {
        "rule": "least_recently_selected" if history else "fewest_pods",
        "tied_nodes": [str(c["node_name"]) for c in ordered],
    }
