from scheduler import choose_best_node, is_kubesopt_pod, metric_for_node


def candidate(name, score, pods=1):
    return {"node_name": name, "suitability_score": score, "pod_count": pods}


def test_highest_score_wins():
    best, info = choose_best_node(
        [candidate("a", 100.0), candidate("b", 120.0), candidate("c", 90.0)]
    )
    assert best["node_name"] == "b"
    assert info["rule"] == "highest_score"


def test_tie_prefers_least_recently_selected():
    best, info = choose_best_node(
        [candidate("a", 100.0), candidate("b", 100.0)],
        last_selected={"a": 10.0, "b": 20.0},
    )
    assert best["node_name"] == "a"
    assert "least_recently" in info["rule"]


def test_never_selected_node_wins_tie():
    best, _ = choose_best_node(
        [candidate("a", 100.0), candidate("b", 100.0)],
        last_selected={"a": 10.0},
    )
    assert best["node_name"] == "b"


def test_no_candidates():
    best, info = choose_best_node([])
    assert best is None
    assert info["rule"] == "no_candidates"


def test_is_kubesopt_pod():
    pod = {
        "spec": {"scheduler_name": "kubesopt-scheduler", "node_name": None},
        "status": {"phase": "Pending"},
    }
    assert is_kubesopt_pod(pod)
    pod["spec"]["node_name"] = "worker-1"
    assert not is_kubesopt_pod(pod)


def test_metric_lookup_prefers_exact_instance():
    metrics = {"172.18.0.4:9100": 7.5, "172.18.0.4": 9.0, "worker": 11.0}
    assert metric_for_node(metrics, "172.18.0.4", "worker") == 7.5
    assert metric_for_node({}, "172.18.0.4", "worker") is None
