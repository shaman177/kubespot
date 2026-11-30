---
slug: minimum-reservations
title: Minimum Node Resource Reservations
category: safety
version: "1.0"
---
# Minimum Node Resource Reservations

To prevent kubelet starvation, node instability, and noisy-neighbor throttling, KubeSpot reserves headroom on every worker node.

- Minimum CPU reservation: **10%** of node allocatable CPU cores must remain free after batch placement.
- Minimum memory reservation: **10%** of node allocatable memory (MiB) must remain free after batch placement.
- Current utilization safety ceiling: batch placement or admission is rejected if current node CPU or memory utilization exceeds **92%**, regardless of optimistic ML forecasts (`reason_code: insufficient_current_capacity` or `reservation_breach`).
