---
slug: safety-validation-gate
title: Deterministic Safety Validation Gate
category: safety
version: "1.0"
---
# Deterministic Safety Validation Gate

The LLM and Google ADK Agent never schedule pods or evict workloads directly.

- Every proposed placement (`schedule`), batch admission (`admit`), or eviction (`reclaim`) must pass `POST /validate` on the deterministic Safety Engine (`:8003`).
- Rules are defined in versioned YAML (`safety/rules.yaml`) and enforce protected nodes (`control-plane`), protected namespaces, minimum reservations, deadline buffers, interruption tolerance, actual current capacity, and maximum evictions per window (`3` evictions per `300` seconds).
- Scheduling and reclamation continue operating deterministically even when all LLMs and the ADK Agent are turned off.
