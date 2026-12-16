from datetime import UTC, datetime, timedelta

from scoring import (
    FEATURES,
    best_by_score,
    build_features,
    choose_best_node,
    clamp_cpu,
    compute_weighted_score,
    heuristic_score,
    interruption_risk,
    pod_deadline_urgency,
    pod_priority_score,
    scores_are_tied,
    suitability_score,
)


def test_feature_order_is_stable():
    row = build_features(
        cpu_now=20,
        cpu_1m_ago=10,
        cpu_5m_avg=15,
        ram_avail_mb=4096,
        pod_count=3,
    )
    assert FEATURES == (
        "cpu_now",
        "cpu_1m_ago",
        "cpu_5m_avg",
        "cpu_slope",
        "ram_avail_mb",
        "pod_count",
    )
    assert row == [20.0, 10.0, 15.0, 10.0, 4096.0, 3.0]


def test_suitability_formula():
    assert suitability_score(20, 2400, 4) == 100 - 20 + 20 - 2


def test_heuristic_matches_service_formula():
    assert heuristic_score(35, 1200, 2) == suitability_score(35, 1200, 2)


def test_cpu_is_clamped():
    assert clamp_cpu(-5) == 0.0
    assert clamp_cpu(140) == 100.0


def test_tie_detection():
    assert scores_are_tied(100.0, 100.04)
    assert not scores_are_tied(100.0, 100.5)


def test_weighted_score_priority_deadline_interruption_and_tiebreak():
    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    soon = (now + timedelta(minutes=10)).isoformat()
    assert pod_priority_score({"kubespot.io/priority": "bad"}, {}) == 20.0
    assert pod_priority_score({}, {"kubespot.io/class": "critical"}) == 100.0
    assert pod_deadline_urgency({"kubespot.io/deadline": "300"}, {}, now=now) > 85.0
    assert pod_deadline_urgency({"kubespot.io/deadline": soon}, {}, now=now) > 70.0
    assert pod_deadline_urgency({"kubespot.io/deadline": "0"}, {}, now=now) == 100.0
    assert pod_deadline_urgency({"kubespot.io/deadline": "invalid"}, {}, now=now) == 40.0
    assert interruption_risk({"kubespot.io/class": "critical"}, {}, 50.0) == 0.0
    assert interruption_risk({"kubespot.io/checkpointable": "true"}, {}, 50.0) == 10.0

    parts = compute_weighted_score(
        annotations={"kubespot.io/class": "batch", "kubespot.io/checkpointable": "true"},
        labels={},
        pod_count=3,
        spare_cpu_pct=70.0,
        spare_memory_mb=4000.0,
        allocatable_memory_mb=8000.0,
        predicted_cpu_5m=30.0,
        now=now,
    )
    assert parts["total"] > 0

    assert best_by_score([]) is None
    picked = best_by_score(
        [
            {"node_name": "worker-2", "pod_count": 5, "suitability_score": 80.0},
            {"node_name": "worker-1", "pod_count": 3, "suitability_score": 80.0},
        ]
    )
    assert picked is not None and picked["node_name"] == "worker-1"

    empty_choice, empty_meta = choose_best_node([])
    assert empty_choice is None and empty_meta["rule"] == "no_candidates"
