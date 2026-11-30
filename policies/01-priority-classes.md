---
slug: priority-classes
title: Workload Priority Classes
category: scheduling
version: "1.0"
---
# Workload Priority Classes

KubeSpot classifies every workload using `kubespot.io/class` (`critical` or `batch`) and `kubespot.io/priority` (0 to 100).

- **Critical workloads** (`kubespot.io/class: critical`, default priority `100`) represent production APIs, stateful databases, and latency-sensitive services. Critical workloads are non-interruptible (`kubespot.io/interruptible: false`) and may trigger capacity reclamation when pending.
- **Batch workloads** (`kubespot.io/class: batch`, default priority `10`–`40`) represent offline jobs, ML training, ETL pipelines, and backfill tasks. Batch workloads opportunistically fill predicted spare capacity and are eligible for reclamation when critical workloads arrive.
