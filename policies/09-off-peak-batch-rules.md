---
slug: off-peak-batch-rules
title: Off-Peak Spare Capacity Utilization
category: scheduling
version: "1.0"
---
# Off-Peak Spare Capacity Utilization

KubeSpot enables safe bin-packing of batch workloads during off-peak periods using 5-minute CPU and memory forecasts.

- Spare capacity is computed as `allocatable - predicted_demand` over the 300-second horizon.
- Batch jobs are steered toward nodes with high predicted spare CPU and spare memory (`Efficiency` term) while still obeying actual current capacity and 10% safety reservations.
- If production demand spikes later, the Reclamation Controller reclaims batch capacity safely for critical pods.
