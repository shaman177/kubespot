---
slug: scoring-formula
title: Multi-Term Predictive Suitability Formula
category: scheduling
version: "1.0"
---
# Multi-Term Predictive Suitability Formula

Candidate worker nodes that pass placement filters are scored with:

`Score = w1 * Priority + w2 * Deadline + w3 * Fairness + w4 * Efficiency - w5 * InterruptionCost`

Default weights: `w1=0.30` (Priority), `w2=0.20` (Deadline), `w3=0.15` (Fairness), `w4=0.25` (Efficiency from 5-minute CPU & memory forecast spare capacity), `w5=0.10` (InterruptionCost).
All five score parts and the ML/fallback mode are stored in PostgreSQL (`decisions.candidates` JSONB) for full explainability.
