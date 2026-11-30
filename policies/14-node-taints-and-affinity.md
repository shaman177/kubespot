---
slug: node-taints-and-affinity
title: Node Taints, Selectors, and Affinity Filters
category: scheduling
version: "1.0"
---
# Node Taints, Selectors, and Affinity Filters

Before ML scoring runs, the Go Custom Scheduler applies deterministic Kubernetes placement filters:

1. Reject nodes marked `spec.unschedulable: true` (cordoned) or not `Ready=True`.
2. Reject nodes with untolerated `NoSchedule` or `NoExecute` taints (such as `control-plane`).
3. Enforce `spec.nodeSelector` exact key-value matches.
4. Enforce `requiredDuringSchedulingIgnoredDuringExecution` node affinity terms (`In`, `NotIn`, `Exists`, `DoesNotExist`, `Gt`, `Lt`, `metadata.name`).
5. Reject nodes lacking allocatable CPU or memory for the pod's effective requests (`max(sum(containers), max(initContainers)) + overhead`).
