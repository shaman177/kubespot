"""Single source of truth for KubeSopt's model features and node scoring.

``train-model.py``, ``ml_service.py`` and ``scheduler.py`` all import from this
module so the feature order and the suitability formula cannot silently drift.
"""

from __future__ import annotations

from collections.abc import Sequence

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
