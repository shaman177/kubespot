---
slug: grace-periods-and-pdbs
title: Grace Periods and PodDisruptionBudgets
category: reclamation
version: "1.0"
---
# Grace Periods and PodDisruptionBudgets

Reclamation must never forcefully delete pods (`kubectl delete --force`) or bypass Kubernetes availability guarantees.

- The Reclamation Controller evicts victims exclusively via the Kubernetes **Eviction API** (`policy/v1` `EvictV1`), which honors `PodDisruptionBudget` (PDB) constraints and the pod's `terminationGracePeriodSeconds`.
- After issuing an eviction, the controller polls the node until the reclaimed CPU and memory are verified free (`capacity_released`) before marking the reclamation action `executed`.
