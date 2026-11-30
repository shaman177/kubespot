---
slug: reclamation-order
title: Reclamation Victim Ranking Order
category: reclamation
version: "1.0"
---
# Reclamation Victim Ranking Order

When a critical pod is `Pending` due to insufficient node capacity, the Go Reclamation Controller ranks eligible batch pods on candidate worker nodes deterministically:

1. **Eligibility filter:** Exclude pods in protected namespaces, `kubespot.io/class: critical`, `kubespot.io/interruptible: false`, DaemonSet/static pods, and already terminating pods.
2. **Checkpointable first:** Workloads with `kubespot.io/checkpointable: true` are selected ahead of non-checkpointable jobs.
3. **Lowest priority next:** Lower `kubespot.io/priority` values are evicted before higher-priority batch jobs.
4. **Minimal victim set:** Evict only the smallest prefix of ranked victims needed to satisfy the critical pod's CPU and memory requests.
