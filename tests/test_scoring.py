from scoring import (
    FEATURES,
    build_features,
    clamp_cpu,
    heuristic_score,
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
