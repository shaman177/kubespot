"""Pure placement rules for the KubeSopt scheduler.

These helpers do not talk to the Kubernetes API, which keeps the filter logic
unit-testable without a live cluster. They mirror the subset of kube-scheduler
behavior KubeSopt needs: readiness, taints/tolerations, nodeSelector, required
node affinity, and CPU/memory capacity.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

BINARY_SUFFIXES = {
    "Ki": 2**10,
    "Mi": 2**20,
    "Gi": 2**30,
    "Ti": 2**40,
    "Pi": 2**50,
    "Ei": 2**60,
}
DECIMAL_SUFFIXES = {
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "": 1.0,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
    "P": 1e15,
    "E": 1e18,
}
RESOURCE_KEYS = ("cpu", "memory", "ephemeral-storage")


def get(obj: Any, name: str, default: Any = None) -> Any:
    """Read a field from either a kubernetes client object or a plain dict."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def parse_quantity(value: Any) -> float:
    """Parse a Kubernetes resource quantity into a float in base units.

    CPU "100m" -> 0.1 cores, memory "128Mi" -> 134217728.0 bytes.
    """
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip()
    for b_suffix, b_multiplier in BINARY_SUFFIXES.items():
        if text.endswith(b_suffix):
            return float(text[: -len(b_suffix)]) * b_multiplier
    for d_suffix, d_multiplier in DECIMAL_SUFFIXES.items():
        if d_suffix and text.endswith(d_suffix):
            return float(text[: -len(d_suffix)]) * d_multiplier

    # Scientific notation such as "1e3" or a plain number.
    return float(text)


def node_is_ready(node: Any) -> bool:
    for condition in get(get(node, "status"), "conditions", None) or []:
        if get(condition, "type") == "Ready":
            return get(condition, "status") == "True"
    return False


def node_is_unschedulable(node: Any) -> bool:
    return bool(get(get(node, "spec"), "unschedulable", False))


def tolerates_taint(toleration: Any, taint: Any) -> bool:
    t_key = get(taint, "key")
    t_value = get(taint, "value")
    t_effect = get(taint, "effect")

    tol_key = get(toleration, "key")
    tol_value = get(toleration, "value")
    tol_effect = get(toleration, "effect")
    operator = get(toleration, "operator", "Equal")

    if tol_effect and t_effect and tol_effect != t_effect:
        return False
    if operator == "Exists":
        return tol_key in (None, "") or tol_key == t_key
    return tol_key == t_key and (tol_value or "") == (t_value or "")


def untolerated_taints(node: Any, pod: Any) -> list[Any]:
    tolerations = get(get(pod, "spec"), "tolerations", None) or []
    blocking = []
    for taint in get(get(node, "spec"), "taints", None) or []:
        if get(taint, "effect") not in ("NoSchedule", "NoExecute"):
            continue
        if not any(tolerates_taint(t, taint) for t in tolerations):
            blocking.append(taint)
    return blocking


def _matches_node_selector(node: Any, pod: Any) -> bool:
    selector = get(get(pod, "spec"), "node_selector", None) or {}
    labels = get(get(node, "metadata"), "labels", None) or {}
    return all(labels.get(key) == value for key, value in selector.items())


def _match_expression(value: Any, expression: Any) -> bool:
    operator = get(expression, "operator")
    values = get(expression, "values", None) or []
    present = value is not None

    if operator == "In":
        return present and value in values
    if operator == "NotIn":
        return value not in values
    if operator == "Exists":
        return present
    if operator == "DoesNotExist":
        return not present
    if operator in ("Gt", "Lt"):
        try:
            left, right = int(value), int(values[0])
        except (TypeError, ValueError, IndexError):
            return False
        return left > right if operator == "Gt" else left < right
    return False


def _node_affinity_matches(node: Any, pod: Any) -> bool:
    affinity = get(get(pod, "spec"), "affinity", None)
    node_affinity = get(affinity, "node_affinity", None)
    required = get(
        node_affinity, "required_during_scheduling_ignored_during_execution", None
    )
    terms = get(required, "node_selector_terms", None) or []
    if not terms:
        return True

    labels = get(get(node, "metadata"), "labels", None) or {}
    node_name = get(get(node, "metadata"), "name")
    node_fields = {"metadata.name": node_name}

    for term in terms:
        expressions = get(term, "match_expressions", None) or []
        fields = get(term, "match_fields", None) or []
        if all(
            _match_expression(labels.get(get(e, "key")), e) for e in expressions
        ) and all(
            _match_expression(node_fields.get(get(f, "key")), f) for f in fields
        ):
            return True
    return False


def requested_resources(pod: Any) -> dict[str, float]:
    """Effective pod requests: max(sum(containers), max(init)) + overhead."""
    total = {key: 0.0 for key in RESOURCE_KEYS}
    for container in get(get(pod, "spec"), "containers", None) or []:
        requests = get(get(container, "resources"), "requests", None) or {}
        for key in RESOURCE_KEYS:
            total[key] += parse_quantity(get(requests, key, 0))

    init_total = {key: 0.0 for key in RESOURCE_KEYS}
    for container in get(get(pod, "spec"), "init_containers", None) or []:
        requests = get(get(container, "resources"), "requests", None) or {}
        for key in RESOURCE_KEYS:
            init_total[key] = max(
                init_total[key], parse_quantity(get(requests, key, 0))
            )

    for key in RESOURCE_KEYS:
        total[key] = max(total[key], init_total[key])

    overhead = get(get(pod, "spec"), "overhead", None) or {}
    for key in RESOURCE_KEYS:
        total[key] += parse_quantity(get(overhead, key, 0))
    return total


def allocatable_resources(node: Any) -> dict[str, float]:
    allocatable = get(get(node, "status"), "allocatable", None) or {}
    return {key: parse_quantity(get(allocatable, key, 0)) for key in RESOURCE_KEYS}


def _is_active(pod: Any) -> bool:
    phase = get(get(pod, "status"), "phase")
    return phase not in ("Succeeded", "Failed")


def used_resources(pods: Iterable[Any]) -> dict[str, float]:
    used = {key: 0.0 for key in RESOURCE_KEYS}
    for pod in pods:
        if not _is_active(pod):
            continue
        requests = requested_resources(pod)
        for key in RESOURCE_KEYS:
            used[key] += requests[key]
    return used


def capacity_reason(node: Any, pod: Any, pods_on_node: Iterable[Any]) -> str | None:
    allocatable = allocatable_resources(node)
    used = used_resources(pods_on_node)
    requested = requested_resources(pod)

    for key, label in (("cpu", "CPU"), ("memory", "memory")):
        limit = allocatable.get(key, 0.0)
        if limit <= 0:
            continue
        if used[key] + requested[key] > limit + 1e-9:
            if key == "cpu":
                detail = (
                    f"{used[key] + requested[key]:.3f} > {limit:.3f} cores"
                )
            else:
                detail = (
                    f"{(used[key] + requested[key]) / 2**20:.0f}Mi "
                    f"> {limit / 2**20:.0f}Mi"
                )
            return f"insufficient {label} ({detail})"
    return None


def node_filter_reason(
    node: Any, pod: Any, pods_on_node: Iterable[Any] = ()
) -> str | None:
    """Return why a node cannot host the pod, or ``None`` when it can."""
    if node_is_unschedulable(node):
        return "node is marked unschedulable"
    if not node_is_ready(node):
        return "node is not Ready"

    taints = untolerated_taints(node, pod)
    if taints:
        rendered = ", ".join(
            f"{get(t, 'key')}={get(t, 'value', '')}:{get(t, 'effect')}" for t in taints
        )
        return f"untolerated taint ({rendered})"

    if not _matches_node_selector(node, pod):
        return "nodeSelector does not match"

    if not _node_affinity_matches(node, pod):
        return "required node affinity does not match"

    return capacity_reason(node, pod, pods_on_node)
