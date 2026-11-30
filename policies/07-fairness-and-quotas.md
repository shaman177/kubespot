---
slug: fairness-and-quotas
title: Fairness and Pod Density Balancing
category: scheduling
version: "1.0"
---
# Fairness and Pod Density Balancing

KubeSpot prevents workload concentration and starvation across worker nodes using the `Fairness` term (`w3 * Fairness`) and deterministic tie-breaking.

- Nodes hosting fewer active pods score higher on fairness (`max(0, 100 - pod_count * 4)`).
- When candidate nodes have suitability scores within `0.05` (`ScoreEpsilon`), the scheduler prefers the least recently selected node, then fewest active pods, then the lexicographically smaller node name.
