---
slug: oomkilled-and-pending-diagnostics
title: Diagnostics for Pending, Rejected, and OOMKilled Pods
category: diagnostics
version: "1.0"
---
# Diagnostics for Pending, Rejected, and OOMKilled Pods

Common pod lifecycle failures in KubeSpot clusters:

- **Pending:** No worker node satisfies taints, `nodeSelector`, affinity, or resource capacity, or `spec.schedulerName` does not match `kubespot`. Inspect `filtered_out` in `GET /api/v1/decisions`.
- **Rejected:** The Safety Engine rejected the placement or reclamation (for example `reservation_breach` or `protected_namespace`). Inspect `safety_verdict` and `safety_reason`.
- **OOMKilled (exit 137):** Container exceeded `resources.limits.memory`. KubeSpot does not dynamically resize container limits; increase memory limits in the pod spec.
