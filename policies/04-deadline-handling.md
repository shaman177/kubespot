---
slug: deadline-handling
title: Deadline Handling and Urgency Scoring
category: scheduling
version: "1.0"
---
# Deadline Handling and Urgency Scoring

Workloads can declare an execution deadline via `kubespot.io/deadline` (RFC3339 timestamp or remaining seconds).

- **Scheduling urgency:** Pods with closer deadlines receive a higher `Deadline` term (`w2 * Deadline`) in the scheduler scoring formula so time-sensitive jobs are prioritized.
- **Reclamation protection:** Any batch workload whose deadline is within **120 seconds** (`min_deadline_buffer_seconds`) is protected from eviction by the Safety Engine (`reason_code: deadline_at_risk`), avoiding missed SLAs when alternative victims exist.
