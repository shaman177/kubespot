---
slug: forecast-fallback-policy
title: ML Forecast Fallback and Insufficient History Policy
category: forecasting
version: "1.0"
---
# ML Forecast Fallback and Insufficient History Policy

Scheduling must never stall or silently fabricate predictions when telemetry or ML inference is degraded.

- If the ML Forecasting Service (`:8000`) times out or returns an error, the scheduler falls back immediately to current node CPU and memory utilization and records `scoring_mode: fallback`.
- If a node has fewer than `KUBESPOT_MIN_HISTORY_SAMPLES` (default `6`) samples, the ML service returns a damped moving-average baseline clearly labeled `model: fallback` and `source: fallback`.
- Missing Prometheus metrics are stored in PostgreSQL as `null` with an explicit `unavailable_reason`, never as `0`.
