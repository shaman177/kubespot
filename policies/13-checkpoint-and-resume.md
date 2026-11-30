---
slug: checkpoint-and-resume
title: Checkpoint and Resume Semantics
category: reclamation
version: "1.0"
---
# Checkpoint and Resume Semantics

KubeSpot is strictly honest about container checkpointing.

- Only workloads explicitly annotated or labeled `kubespot.io/checkpointable: true` are treated as checkpoint-capable.
- Non-checkpointable batch workloads are terminated cleanly via the Kubernetes Eviction API (`terminationGracePeriodSeconds`) and rescheduled when spare capacity returns. KubeSpot never claims arbitrary containers can be live-paused.
