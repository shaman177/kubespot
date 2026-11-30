---
slug: protected-namespaces
title: Protected Namespaces
category: safety
version: "1.0"
---
# Protected Namespaces

Certain Kubernetes namespaces run cluster control-plane, telemetry, and KubeSpot scheduling infrastructure and must never be disrupted by reclamation or filled with opportunistic batch jobs.

- Protected namespaces: `kube-system`, `kubespot`, `monitoring`, `local-path-storage`.
- The Safety Engine (`POST /validate`) unconditionally rejects any `reclaim` action targeting pods in a protected namespace (`reason_code: protected_namespace`).
- Batch placement (`kubespot.io/class: batch`) is disallowed in `kube-system` and `monitoring` (`reason_code: namespace_disallowed`).
