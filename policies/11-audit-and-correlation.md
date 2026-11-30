---
slug: audit-and-correlation
title: Audit Logging and Correlation Tracing
category: observability
version: "1.0"
---
# Audit Logging and Correlation Tracing

Every scheduling, validation, reclamation, and assistant action is traceable end to end.

- Every decision generates a unique `decision_id` and `X-Correlation-ID` propagated across the Go Scheduler, ML Service, Safety Engine, Reclamation Controller, and Backend.
- PostgreSQL is the single system of record, written exclusively by the FastAPI Backend via token-authenticated `/internal/v1/*` endpoints.
- The `audit_log` table is append-only and exportable as CSV via `GET /api/v1/audit/export`.
