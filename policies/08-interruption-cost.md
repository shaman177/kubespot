---
slug: interruption-cost
title: Interruption Cost Modeling
category: scheduling
version: "1.0"
---
# Interruption Cost Modeling

To minimize wasted compute when placing interruptible batch workloads, the scheduler penalizes nodes expected to become congested (`- w5 * InterruptionCost`).

- Non-checkpointable batch pods placed on nodes with high predicted 5-minute CPU incur a higher interruption cost penalty.
- Checkpointable batch pods (`kubespot.io/checkpointable: true`) incur a 60% lower interruption cost because their progress can be saved before eviction.
- Critical workloads carry zero interruption cost penalty because they are protected from reclamation.
