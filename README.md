# KubeSpot

Predictive Kubernetes scheduling, safe workload reclamation, and explainable policy diagnostics on a 4-node Kind cluster.

KubeSpot forecasts node CPU and memory utilisation 5 minutes ahead using XGBoost alongside a damped moving-average baseline, places pods using a deterministic 5-term weighted score validated by a rule-based Safety Engine, safely reclaims interruptible batch workloads when critical workloads lack capacity, and explains every decision on a single-page operations console.

## Architecture

```mermaid
flowchart LR
    K8S[Kubernetes API & Kind<br/>1 control-plane + 3 workers] <--> CTRL[controller<br/>Python scheduler & reclaimer]
    PROM[Prometheus + node-exporter] --> MON[backend monitoring loop<br/>15s samples / 60s forecasts]
    MON --> ML[ml service :8000<br/>XGBoost CPU+Mem + baseline]
    MON --> PG[(PostgreSQL 16 + pgvector)]
    CTRL --> ML
    CTRL --> BE[backend FastAPI :8080<br/>API, Safety Engine, RAG/ADK, Demo, SSE]
    BE --> PG
    FE[frontend :5173<br/>Single-page React console] <--> BE
```

### Deployables
- `postgres` (`pgvector/pgvector:pg16`): single persistent store for metrics, forecasts, accuracy checks, decisions, actions, audit log, evaluation runs, and policy embeddings.
- `prometheus` + `node-exporter`: live node CPU and memory telemetry.
- `ml` (`services/ml/`): XGBoost + heuristic baseline 5-minute CPU and memory forecaster.
- `backend` (`backend/`): FastAPI REST/SSE API, 15s telemetry collector, 60s forecast & accuracy evaluation loop, deterministic `SafetyEngine`, `RagPolicyEngine` + bounded Google ADK agent (`gemini-2.5-flash` with deterministic template fallback), and 4-step `DemoRunner`.
- `controller` (`controller/`): in-cluster Kubernetes scheduler + reclamation controller (`SCHEDULER_LANGUAGE=python` using proven `placement.py`, `scoring.py`, `V1Binding`, and `policy/v1` Eviction API).
- `frontend` (`frontend/`): single-page engineering console (`http://localhost:5173`).

## Quick Start (3 Commands)

Prerequisites: Docker Desktop running, `kind`, `kubectl`, Python 3.12+, Node 20+.

```powershell
# 1. Verify tools, Docker daemon, and free ports
.\run.ps1 doctor

# 2. Build images, start the 4-node Kind cluster, roll out services, and open UI
.\run.ps1 up -Open

# 3. Run the 4-step scheduling & reclamation demo headlessly (or click Run demo in UI)
.\run.ps1 demo
```

On Linux/macOS, use `./run.sh doctor`, `./run.sh up`, and `./run.sh demo`.
Wait for 30+ live accuracy checks with `.\run.ps1 up -Warm`. Stop everything with `.\run.ps1 down`.

## 3-Minute Demo Script

1. Open `http://localhost:5173`: the top bar shows `Live`, cluster counts (`4/4 nodes`), and module health indicators. The **Cluster nodes** panel separates Kubernetes `CPU req / free` allocations from live Prometheus `CPU act / 5m` utilization and forecasts.
2. Select `CPU load` (`Low duty cycle`, `Medium duty cycle`, or `Idle (pause)`) and click **Run demo** (`Step 1/4`): sizes the 7 progressive workloads dynamically against actual worker free capacity, existing pods, and 10% safety reservations.
3. `Step 2/4`: places 3 batch workloads (`etl-nightly-batch` prio 10, `log-compactor-batch` prio 20, `ml-feature-backfill` prio 35) and 2 standard workloads (`report-renderer-std` prio 55, protected `cache-warmer-std` prio 65 with `interruptible=false`). Click any decision row to inspect candidates, `Spread`, Efficiency, and safety verdicts in the right-side drawer.
4. `Step 3/4`: critical production pods (`api-gateway-prod` prio 95, `payment-engine-critical` prio 100) cannot fit; the Reclamation timeline shows ranked victim selection, `SafetyEngine` approval, `policy/v1` Eviction API execution, verified capacity release (`>= 2` reclamations), and critical placement while `cache-warmer-std` remains untouched.
5. `Step 4/4` & **Scheduler operations terminal**: inspects remaining safety-approved headroom for cold restart of an interrupted batch pod (`restarted_no_checkpoint`, distinguishing restart from checkpointing), while the live SSE terminal logs `WATCH`, `FILTER`, `SCORE`, `FORECAST`, `SAFETY`, `BIND`, `RECLAIM`, `EVICT`, `VERIFY`, and `RESCHEDULE` events.
6. In **Policy Assistant**, ask `"Why was payment-engine-critical placed on its node?"` to inspect the answer, engine badge, live cluster counts, and cited decision/policy sources. Inspect **Predicted vs actual CPU (%)** (uncapped DB evaluation count, `Retrain real` chronological XGBoost retraining, adaptive `xgboost` vs `baseline` selection, and requested % line) and **Scheduler comparison**, then click **Reset** cleanly.

## Verification & Benchmarking

```powershell
# Ruff, Mypy (37 core files), Pytest + >=85% core coverage, Frontend lint/tsc/Vitest -> reports/test_report.md
.\run.ps1 test

# Live Kind E2E tests (pod bind/state/SSE, 7-workload Playwright demo+reclaim+terminal, no-LLM fallback)
.\run.ps1 e2e

# Repeated benchmark comparing default-scheduler vs KubeSpot (3 repeats each) -> reports/evaluation_report.md
.\venv\Scripts\python.exe eval/run_scenario.py --repeats 3
```

## Troubleshooting & Known Limits

- **Docker daemon stopped:** `.\run.ps1 doctor` detects if Docker is down; start Docker Desktop before `.\run.ps1 up`.
- **Eviction rate limit across back-to-back demos:** `safety/rules.yaml` limits evictions to `3` per `300s` rolling window. Each 7-workload demo uses `>= 2` evictions, so running another full demo immediately within 5 minutes triggers real `eviction_rate_limit_exceeded` protection until the window rolls over.
- **LLM unavailable / `GEMINI_API_KEY` absent:** scheduling and reclamation are 100% deterministic and never call an LLM; Policy Assistant gracefully falls back from Google ADK to Ollama or `deterministic_template` without returning HTTP 503.
- **No-data vs zero telemetry:** if Prometheus is unreachable, node metrics store `null` with `unavailable_reason` and the scheduler/ML layer falls back to Kubernetes allocatable/requested headroom.
- **Bootstrap vs real-data forecasting:** the XGBoost model initializes on synthetic bootstrap telemetry (`source: synthetic`) and supports live chronological 70/15/15 retraining on PostgreSQL telemetry (`POST /api/v1/ml/retrain` / **Retrain real**). Adaptive model selection evaluates comparable recent checks and selects `baseline` whenever `baseline` achieves lower MAE.
- **Controller language (`SCHEDULER_LANGUAGE=python`):** the synopsis references a Go scheduler; the demo path uses `controller/` in Python reusing the tested `placement.py` and `scoring.py` modules, while `scheduler-go/` remains in the repository marked **experimental** (the `go` toolchain is not required or installed in this environment).
