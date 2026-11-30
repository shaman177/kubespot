# KubeSpot Architecture & Engineering Decisions

This log records autonomous engineering choices made during the build from the KubeSopt prototype to the target KubeSpot architecture.

## D-001: Naming migration (`kubesopt` -> `kubespot`)
- **Context:** Existing prototype files use `kubesopt` (`schedulerName: kubesopt-scheduler`, `KUBESOPT_*` env vars, `kubesopt` namespace). The target specification defines `schedulerName: kubespot` and `kubespot.io/*` annotations/labels (`kubespot.io/class`, `kubespot.io/priority`, `kubespot.io/deadline`, `kubespot.io/interruptible`, `kubespot.io/checkpointable`).
- **Decision:** Standardize all new services, Go components, Kubernetes manifests, UI copy, and `.env.example` on `kubespot` and `KUBESPOT_*`. Maintain a config fallback for `KUBESOPT_*` where helpful during transition, and preserve `legacy/python-scheduler/` as reference until Go scheduler parity is verified.

## D-002: Go scheduler build & test strategy (`SCHEDULER_LANGUAGE=go`)
- **Context:** `SCHEDULER_LANGUAGE=go` is active, and `go` is not currently installed on the host PATH (while Docker Desktop 29.9.3 and kind v0.33.0 are available).
- **Decision:** Implement the Go scheduler and reclamation controller under `scheduler-go/` using `k8s.io/client-go` and multi-stage Docker builds (`golang:1.23-alpine` -> `gcr.io/distroless/static-debian12` or `alpine`), enabling reproducible builds and `go vet` / `go test` both locally (if Go is installed) and via Docker/CI.

## D-003: Kind cluster topology
- **Context:** Existing `kind-config.yaml` provisions 1 control-plane + 2 workers; target architecture requires 1 control-plane + 3 workers.
- **Decision:** Update `kind-config.yaml` to 1 control-plane + 3 worker nodes so placement, scoring spread, and reclamation scenarios operate across 3 worker nodes.

## D-004: Repository layout & incremental migration
- **Context:** Existing prototype keeps Python modules flat at repo root with 81 passing tests.
- **Decision:** Keep existing root modules working during M1-M2 while introducing structured directories:
  - `backend/` — FastAPI system of record (`:8080`), SQLAlchemy 2, Alembic, PostgreSQL + `pgvector`
  - `services/monitoring/` (`:8001`), `services/ml/` (`:8000`), `services/rag/` (`:8002`), `services/safety/` (`:8003`), `services/agent/` (`:8004`), `services/node_lab/` (`:8100`)
  - `scheduler-go/` — Go custom scheduler & reclamation controller
  - `legacy/python-scheduler/` — Reference archive of `scheduler.py`, `placement.py`, `scoring.py` after Go parity
  - `frontend/` — React + TypeScript + Vite + Tailwind + Recharts + TanStack Query (`:5173`)
  - `policies/`, `safety/`, `eval/`, `reports/`, `docs/`

## D-005: Single system of record (PostgreSQL via Backend)
- **Context:** Prototype writes decisions and accuracy checks to local JSONL files (`scheduling_logs.jsonl`, `prediction_checks.jsonl`) and pulls pod logs via `kubectl exec` (`cluster_sync.py`).
- **Decision:** PostgreSQL (`:5432`, `pgvector/pgvector:pg16`) is the sole persistent store, written exclusively by `backend` (`:8080`). Other services ingest data via token-authenticated `POST /internal/v1/*` endpoints. Once `backend` owns the data path, `cluster_sync.py` and duplicate JSONL log paths are retired.

## D-006: CPU + Memory forecasting and baseline comparison
- **Context:** Existing `ml_service.py` predicts only `predicted_cpu_5m` using XGBoost trained on 6,000 synthetic rows.
- **Decision:** Extend forecasting to both **CPU (%)** and **memory (%)** 5 minutes ahead (and compute spare capacity = allocatable - predicted demand). Implement both a deterministic baseline (damped moving average / persistence) and XGBoost, tracking MAE and RMSE on held-out validation splits and live `forecast_evaluations`. Clearly tag synthetic bootstrap records with `source=synthetic` and insufficient-history fallbacks with `model=fallback`.

## D-007: Cross-platform check command (`make check` + PowerShell)
- **Context:** `make` is not installed by default on Windows.
- **Decision:** Provide a `Makefile` with `check`, `test`, `lint`, `up`, `down` targets plus `scripts/check.ps1` and `scripts/check.sh` executing the exact same checks so CI and local Windows/Linux workflows stay identical.

## D-008: Deterministic Safety Engine and ADK Agent boundary
- **Context:** Target architecture requires the LLM/agent to never bypass validation and scheduling/reclamation to keep functioning with the LLM disabled.
- **Decision:** All proposals from the ADK agent, scheduler, and reclaimer go to `services/safety` (`:8003`, `POST /validate`) governed by versioned rules in `safety/rules.yaml`. The ADK agent (`:8004`) is strictly restricted to the 4 read/propose tools (`get_cluster_metrics`, `get_resource_forecast`, `retrieve_scheduling_policy`, `propose_scheduling_action`) and falls back to deterministic template explanations when Gemini and Ollama are unavailable.
