from placement import (
    node_filter_reason,
    parse_quantity,
    requested_resources,
    tolerates_taint,
)


def make_node(**overrides):
    node = {
        "metadata": {"name": "worker-1", "labels": {"zone": "a"}},
        "spec": {"taints": [], "unschedulable": False},
        "status": {
            "conditions": [{"type": "Ready", "status": "True"}],
            "allocatable": {"cpu": "4", "memory": "8Gi"},
        },
    }
    node.update(overrides)
    return node


def make_pod(
    cpu="100m",
    memory="128Mi",
    tolerations=None,
    node_selector=None,
    affinity=None,
    name="demo",
):
    pod = {
        "metadata": {"name": name, "namespace": "default"},
        "spec": {
            "node_selector": node_selector or {},
            "tolerations": tolerations or [],
            "containers": [
                {
                    "name": "app",
                    "resources": {
                        "requests": {"cpu": cpu, "memory": memory},
                        "limits": {"cpu": cpu, "memory": memory},
                    },
                }
            ],
        },
    }
    if affinity:
        pod["spec"]["affinity"] = affinity
    return pod


def test_parse_quantity():
    assert parse_quantity("100m") == 0.1
    assert parse_quantity("2") == 2.0
    assert parse_quantity("128Mi") == 128 * 2**20
    assert parse_quantity("1Gi") == 2**30
    assert parse_quantity(None) == 0.0


def test_taint_toleration():
    taint = {"key": "dedicated", "value": "gpu", "effect": "NoSchedule"}
    assert tolerates_taint(
        {"key": "dedicated", "operator": "Equal", "value": "gpu", "effect": "NoSchedule"},
        taint,
    )
    assert tolerates_taint({"key": "dedicated", "operator": "Exists"}, taint)
    assert not tolerates_taint({"key": "other", "operator": "Exists"}, taint)


def test_ready_node_accepts_small_pod():
    assert node_filter_reason(make_node(), make_pod()) is None


def test_unschedulable_and_unready_nodes_are_rejected():
    assert "unschedulable" in node_filter_reason(
        make_node(spec={"taints": [], "unschedulable": True}), make_pod()
    )
    not_ready = make_node(
        status={
            "conditions": [{"type": "Ready", "status": "False"}],
            "allocatable": {"cpu": "4", "memory": "8Gi"},
        }
    )
    assert "not Ready" in node_filter_reason(not_ready, make_pod())


def test_untolerated_taint_is_rejected():
    node = make_node(
        spec={
            "taints": [{"key": "dedicated", "value": "gpu", "effect": "NoSchedule"}],
            "unschedulable": False,
        }
    )
    assert "untolerated taint" in node_filter_reason(node, make_pod())


def test_node_selector_mismatch():
    pod = make_pod(node_selector={"zone": "b"})
    assert "nodeSelector" in node_filter_reason(make_node(), pod)


def test_required_affinity():
    affinity = {
        "node_affinity": {
            "required_during_scheduling_ignored_during_execution": {
                "node_selector_terms": [
                    {"match_expressions": [{"key": "zone", "operator": "In", "values": ["a"]}]}
                ]
            }
        }
    }
    assert node_filter_reason(make_node(), make_pod(affinity=affinity)) is None
    affinity["node_affinity"][
        "required_during_scheduling_ignored_during_execution"
    ]["node_selector_terms"][0]["match_expressions"][0]["values"] = ["b"]
    assert "affinity" in node_filter_reason(make_node(), make_pod(affinity=affinity))


def test_capacity_filter():
    existing = make_pod(cpu="3800m", memory="6Gi", name="existing")
    assert "insufficient CPU" in node_filter_reason(
        make_node(), make_pod(cpu="500m"), [existing]
    )


def test_requested_resources_uses_largest_init_container():
    pod = make_pod()
    pod["spec"]["init_containers"] = [
        {"resources": {"requests": {"cpu": "500m", "memory": "64Mi"}}}
    ]
    requests = requested_resources(pod)
    assert requests["cpu"] == 0.5
