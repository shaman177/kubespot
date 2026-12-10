# KubeSpot Repository Audit Report

> **Audit scope:** Read-only, evidence-based audit of `d:\kubesopt` at commit `e02ed82` (`2026-12-10`), prior to restructuring to a PostgreSQL single-store, Backend API, and single-page React console.
>
> **Important context discovered at audit time:** The repository currently contains **two overlapping generations of code** on `main`:
> 1. The original **KubeSopt** Python prototype (`scheduler.py`, `placement.py`, `scoring.py`, `ml_service.py`, `rag_engine.py`, `cluster_sync.py`, `dashboard.py`, `accuracy_tracker.py`, `node_service.py`, `simulation.py`, `deploy/`, `run.ps1`).
> 2. Partial **KubeSpot** restructure artifacts committed in M1–M6 (`shared/`, `backend/`, `services/`, `scheduler-go/`, `policies/`, `safety/`, `frontend/` 9-page React app, `docker-compose.yml`).

---

## A. Inventory

### A.1 Full File Tree (173 tracked/local source & data files; excludes `.git`, `venv`, `node_modules`, `__pycache__`, caches, `.run`, `chroma_db` blobs)

#### Root Python Prototype & Artifacts
| Path | Purpose | Size (lines / bytes) | Last Commit |
|---|---|---|---|
| `config.py` | Central `KUBESOPT_*` settings dataclass reading `.env` | 96 | 2026-11-25 |
| `placement.py` | Pure K8s node filters (Ready, unschedulable, taints, selector, affinity, capacity) | 203 | 2026-11-18 |
| `scoring.py` | Shared 6-feature builder, suitability score formula, tie detection | 80 | 2026-11-18 |
| `scheduler.py` | Python K8s watch loop, Prometheus queries, ML call, `V1Binding`, JSONL log | 341 | 2026-11-18 |
| `ml_service.py` | Prototype FastAPI inference service (`/health`, `/predict`) | 73 | 2026-11-18 |
| `telemetry.py` | Synthetic 6,000-row CPU dataset generator (`seed=42`) | 60 | 2026-11-18 |
| `train-model.py` | Trains XGBoost CPU model, writes `kubesopt_model.joblib` + `model_meta.json` | 56 | 2026-11-18 |
| `accuracy_tracker.py` | PromQL `@` closed-loop validator writing `prediction_checks.jsonl` | 174 | 2026-11-18 |
| `rag_engine.py` | Prototype ChromaDB + Gemini/Ollama/retrieval RAG CLI & library | 305 | 2026-11-25 |
| `cluster_sync.py` | Merges pod JSONL log via `kubectl exec`, live `kubectl` snapshot, health probe | 374 | 2026-11-25 |
| `dashboard.py` | Prototype 4-tab Streamlit UI (`:8501`) | 594 | 2026-11-25 |
| `simulation.py` | Node Lab capacity simulator reusing `placement.py` & `scoring.py` | 566 | 2026-11-25 |
| `node_service.py` | Node Lab FastAPI REST + SSE `/stream` + `/terminal` (`:8100`) | 205 | 2026-11-25 |
| `cluster_telemetry.csv` | Generated synthetic dataset (6,000 data rows + header) | 6,001 (684,971 B) | 2026-11-18 |
| `kubesopt_model.joblib` | Trained XGBoost CPU regressor binary | BINARY (398,039 B) | 2026-11-18 |
| `kubespot_mem_model.joblib` | Trained XGBoost memory regressor binary (from M2) | BINARY (212,241 B) | 2026-11-30 |
| `model_meta.json` | Model metadata (overwritten in M2 to `xgboost-v2` CPU+Memory stats) | 50 | 2026-11-30 |
| `scheduling_logs.jsonl` | Historical prototype scheduler JSONL log (8 entries from 2026-11-18) | 8 | 2026-11-25 |
| `prediction_checks.jsonl` | Closed-loop accuracy checks (2 entries from 2026-11-18) | 2 | untracked |
| `lab_state.json` | Node Lab persisted state (4 nodes, 1 workload, 21 events) | 342 | untracked |

#### Root Config, Manifests, Scripts & Docs
| Path | Purpose | Size (lines) | Last Commit |
|---|---|---|---|
| `.env` | Local untracked env file holding `GEMINI_API_KEY` | 1 | untracked |
| `.env.example` | Environment template (`KUBESPOT_*` settings) | 66 | 2026-11-30 |
| `.gitignore` | Git ignore rules (`venv/`, `.env`, `chroma_db/`, `node_modules/`, etc.) | 21 | 2026-12-09 |
| `.dockerignore` | Docker build context exclusions | 9 | 2026-11-18 |
| `pyproject.toml` | Pytest & Ruff config (`line-length=100`, `target-version=py312`) | 13 | 2026-11-30 |
| `Makefile` | Targets `check`, `lint`, `test`, `up`, `down` | 12 | 2026-11-30 |
| `requirements.txt` | Full Python runtime dependencies | 22 | 2026-11-30 |
| `requirements-dev.txt` | `-r requirements.txt` + pytest, pytest-cov, ruff | 4 | 2026-11-18 |
| `requirements-test.txt` | CI test dependencies | 17 | 2026-11-30 |
| `docker-compose.yml` | Compose stack (Postgres pgvector, backend, 5 services, node-lab, frontend) | 178 | 2026-12-09 |
| `kind-config.yaml` | Kind cluster config (1 control-plane + **2** workers) | 6 | 2026-11-17 |
| `ml-deployment.yaml` | Demo deployment (`replicas: 3`, `schedulerName: kubesopt-scheduler`) | 22 | 2026-11-17 |
| `sample-workload.yaml` | Sample deployment (`replicas: 4`, default scheduler) | 26 | 2026-11-17 |
| `test-pod.yaml` | Single test pod (`schedulerName: kubesopt-scheduler`) | 13 | 2026-11-17 |
| `run.ps1` / `run.sh` | Prototype one-command start/stop scripts (launches Docker, Kind, Streamlit, Node Lab) | 205 / 164 | 2026-11-25 |
| `setup.ps1` / `setup.sh` | Builds prototype images, loads into Kind, applies `deploy/`, port-forwards | 65 / 53 | 2026-11-18 |
| `Dockerfile.ml`, `Dockerfile.scheduler`, `Dockerfile.dashboard` | Prototype Dockerfiles for root Python files | 8 / 6 / 8 | 2026-11-18 |
| `README.md` | Prototype KubeSopt documentation | 266 | 2026-11-25 |
| `.agent/skills/kubespot-ui/SKILL.md` | UI skill rules (note: workspace copy still has 220px sidebar layout vs new single-page spec) | 80 | 2026-11-30 |
| `.github/workflows/ci.yml` | GitHub Actions running `ruff check .` + `pytest` on Python 3.12 | 19 | 2026-11-18 |
| `.vscode/launch.json`, `.vscode/tasks.json` | VS Code debug & run tasks for prototype services | 53 / 78 | 2026-11-25 |
| `deploy/00-namespace.yaml`, `10-scheduler-rbac.yaml`, `20-ml-service.yaml`, `30-prometheus.yaml`, `40-scheduler.yaml` | K8s manifests for `kubesopt` namespace, RBAC, ML, Prometheus+node-exporter, Python scheduler | 4 / 36 / 49 / 169 / 46 | 2026-11-18 |
| `deploy/requirements-{dashboard,ml,scheduler}.txt` | Minimal per-container prototype requirements | 6 / 5 / 3 | 2026-11-18 |
| `docs/DEMO.md`, `DESIGN.md`, `RUNBOOK.md`, `KNOWLEDGE_TRANSFER.md` | Prototype docs & KT | 53 / 103 / 111 / 228 | 2026-11-25..30 |
| `docs/contracts.md`, `docs/decisions.md` | Service API contracts & M0 architectural decisions | 89 / 32 | 2026-11-30 |
| `docs/knowledge/{architecture,oomkilled-crashloop,pending-pods,scoring}.md` | 4 prototype RAG markdown docs | 15 / 14 / 17 / 21 | 2026-11-18 |
| `scripts/fetch_logs.ps1`, `smoke_test.py`, `terminal.py` | Log copy, Kind pod smoke test, Node Lab SSE CLI | 14 / 97 / 116 | 2026-11-18..25 |
| `scripts/check.ps1`, `check.sh`, `seed_data.py` | Cross-platform lint/test runner & backend demo seeder | 37 / 23 / 269 | 2026-11-30..12-09 |

#### M1–M6 Restructure Directories
| Directory / Key Files | Purpose | Total Lines | Last Commit |
|---|---|---|---|
| `shared/kubespot_common/` (`__init__.py`, `config.py`, `http.py`, `observability.py`) | Shared `KUBESPOT_*` config, HTTP retry client, JSON logs, `/healthz`/`/readyz`/`/metrics` | 406 | 2026-11-30 |
| `backend/` (`Dockerfile`, `requirements.txt`, `alembic.ini`, `alembic/*`, `app/db.py`, `models.py`, `schemas.py`, `sse.py`, `main.py`, `routers/internal.py`, `routers/public.py`) | FastAPI system-of-record (`:8080`), 12 SQLAlchemy/Alembic tables + `pgvector`, SSE broker | 2,000 | 2026-11-30 |
| `services/monitoring/` (`collector.py`, `main.py`, `Dockerfile`, `requirements.txt`) | K8s + Prometheus collector (`:8001`), preserves `null` metrics with reason | 362 | 2026-11-30 |
| `services/ml/` (`forecaster.py`, `main.py`, `Dockerfile`, `requirements.txt`) | CPU + Memory 5m forecaster (`:8000`), baseline vs XGBoost, accuracy loop | 535 | 2026-11-30 |
| `services/safety/` (`engine.py`, `main.py`, `Dockerfile`, `requirements.txt`) + `safety/rules.yaml` | Deterministic YAML-backed Safety Engine (`:8003`) | 302 | 2026-11-30 |
| `services/rag/` (`embeddings.py`, `vector_store.py`, `engine.py`, `main.py`, `Dockerfile`, `requirements.txt`) | Swappable `VectorStore` (`pgvector` / Chroma), 384-d hash embeddings (`:8002`) | 464 | 2026-11-30 |
| `services/agent/` (`tools.py`, `adk_runner.py`, `main.py`, `Dockerfile`, `requirements.txt`) | Google ADK Agent (`:8004`) bounded to 4 tools + deterministic fallback | 379 | 2026-11-30 |
| `policies/01-*.md` .. `16-*.md` | 16 Markdown policy documents with YAML front matter | 173 | 2026-11-30 |
| `scheduler-go/` (`go.mod`, `cmd/scheduler`, `cmd/reclaimer`, `internal/{config,clients,placement,scoring,scheduler,reclaimer}`, Dockerfiles) | Go custom scheduler (`kubespot`) & reclamation controller | 2,337 | 2026-11-30 |
| `legacy/python-scheduler/` | Copied reference archive of `placement.py`, `scoring.py`, `scheduler.py` | 628 | 2026-11-30 |
| `frontend/` (`package.json`, `vite.config.ts`, `src/styles/tokens.css`, `src/api/client.ts`, `src/components/*`, `src/pages/*` [9 pages], `Dockerfile`, `nginx.conf`) | React 18 + TS + Tailwind + Recharts + TanStack Query 9-page UI (`:5173`) | ~2,260 (excl. lockfile) | 2026-12-09 |
| `tests/` (17 Python test files) | 99 pytest tests across prototype + new services | 1,771 | 2026-11-18..30 |

### A.2 Languages, Frameworks, Dependencies & Version Audit

- **Python** (`Python 3.14.4` installed locally; `pyproject.toml:8` targets `py312`; CI `.github/workflows/ci.yml:14` uses `3.12`):
  - Core pinned: `fastapi==0.163.1`, `xgboost==3.4.1`, `scikit-learn==1.9.1`, `pandas==3.1.1`, `kubernetes==37.0.2`, `chromadb==1.5.9`, `streamlit==1.67.0`.
  - **Unpinned ranges** in `requirements.txt`, `requirements-test.txt`, `backend/requirements.txt`, `services/*/requirements.txt`: `alembic>=1.13,<2`, `google-adk>=2.0,<3`, `google-genai>=2.0,<4`, `httpx>=0.28,<1`, `joblib>=1.4,<2`, `numpy>=1.26,<3`, `pgvector>=0.3,<1`, `prometheus-client>=0.20,<1`, `psycopg[binary]>=3.2,<4`, `python-dotenv>=1.0,<2`, `PyYAML>=6.0,<7`, `requests>=2.31,<3`, `sqlalchemy>=2.0,<3`, `uvicorn[standard]>=0.30,<1`.
  - **Version skew / unused deps:** `deploy/requirements-dashboard.txt:2` pins `google-genai==3.5.0`, whereas `requirements.txt:5` specifies `google-genai>=2.0,<4` (actually `google-genai-2.34.0` was installed by `google-adk-2.15.1` in `venv`). `streamlit==1.67.0` and `chromadb==1.5.9` are unused by the target `backend`/`services`/`frontend` architecture. `pytest-cov>=5,<7` in `requirements-dev.txt:3` is not installed in `venv`.
- **Go** (`scheduler-go/go.mod:3-9`): `go 1.23.0`, `github.com/google/uuid v1.6.0`, `k8s.io/api v0.31.2`, `k8s.io/apimachinery v0.31.2`, `k8s.io/client-go v0.31.2`. **Go is not installed on the host PATH** (`go : NOT FOUND`), and no `go.sum` exists yet (`scheduler-go/`).
- **TypeScript / React** (`frontend/package.json` + Node `v24.14.1` / npm `11.11.0`): `react ^18.3.1`, `react-router-dom ^6.28.0`, `@tanstack/react-query ^5.62.0`, `recharts ^2.15.0`, `lucide-react ^0.468.0`, `tailwindcss ^3.4.16`, `typescript ^5.7.2`, `vitest ^2.1.8`, `eslint ^9.16.0`. **Note:** `recharts@2.15.4` & `eslint@9.39.5` emit npm deprecation warnings; `@playwright/test` is not installed.

### A.3 Git Facts
- **Commit count:** `95` commits (`git rev-list --count HEAD`).
- **Branches:** `main` (`* main`, `remotes/origin/main`).
- **Date range:** `2026-11-17` (`8764d40 Initial commit`) through `2026-12-09` (`e02ed82`).
- **Large/binary tracked files (>100 KB):** `cluster_telemetry.csv` (684,971 B), `kubesopt_model.joblib` (398,039 B), `kubespot_mem_model.joblib` (212,241 B), `frontend/package-lock.json` (197,323 B).
- **Secrets in `.env` / history:** `.env` is untracked (`.gitignore:12`) and contains `GEMINI_API_KEY` at `.env:1` (`value_present=True`). `git log --all --stat -- .env` returned empty and `git log --all -G"AIza[0-9A-Za-z_-]{20,}" --oneline` returned empty (no API keys detected in git history).

---

## B. Test Reality

### B.1 Executed Test & Linter Runs

1. **Python tests (`venv\Scripts\python.exe -m pytest -v`):**
   - Result: `99 passed in 93.90s (0:01:33)` (0 failed, 0 skipped, 0 warnings printed).
2. **Python linter (`venv\Scripts\python.exe -m ruff check .`):**
   - Result: `All checks passed!` (exit code 0).
3. **Coverage (`venv\Scripts\python.exe -c "import importlib.util; print('pytest_cov:', importlib.util.find_spec('pytest_cov') is not None)"`):**
   - Result: `pytest_cov: False` — coverage tooling is not installed in `venv`, so per-module coverage percentages cannot be reported (**Unverified**).
4. **Frontend (`Set-Location frontend; npm run lint; npm run typecheck; npm test -- --run`):**
   - `eslint .`: exit code 0.
   - `tsc --noEmit`: exit code 0.
   - `vitest --run`: `Test Files  1 passed (1) | Tests  2 passed (2) | Duration  11.96s`.
5. **Go (`scheduler-go/`):**
   - `go` binary not found on host PATH -> `go test ./...` and `go vet ./...` were not executed (**Exists but untested**).

### B.2 Test File Matrix

| Test File | Tests | Asserts (Meaningful / Trivial) | What It Covers | What It Does NOT Cover |
|---|---:|---:|---|---|
| `tests/test_accuracy.py` | 7 | 12 (12 / 0) | `build_checks`, 5m horizon filter, `@` query formatting, `summarize_checks` MAE | Live Prometheus HTTP, `append_checks` dedup/disk I/O, `main()` CLI |
| `tests/test_backend_api.py` | 5 | 39 (39 / 0) | `/healthz`, `/readyz`, `/metrics`, bearer auth, error envelope, null metrics, CRUD, CSV export, SSE `EventBroker` | Real PostgreSQL `pgvector` queries (uses SQLite), `/api/v1/assistant/query` proxy, `/api/v1/health` live probes |
| `tests/test_cluster_sync.py` | 11 | 28 (27 / 1) | `parse_jsonl`, `merge_entries`, `sync_decisions` mocked, node/pod/event parsing, `live_context` | Real `kubectl exec` / `kubectl get`, `service_health()` HTTP/Docker probes |
| `tests/test_config.py` | 4 | 8 (8 / 0) | `KUBESOPT_*` env overrides, path resolution, timeout defaults | `shared/kubespot_common/config.py` (`KUBESPOT_*`) |
| `tests/test_ml_forecasting.py` | 2 | 23 (22 / 1) | `services/ml` synthetic CPU+Mem train/predict, baseline vs XGBoost, insufficient history fallback, `evaluate_due` | Live `/train` from Backend samples, background `_evaluation_loop` |
| `tests/test_ml_service.py` | 3 | 8 (8 / 0) | Prototype `ml_service.py` `/health`, `/predict`, 422 validation | Unreachable/missing model 503 path |
| `tests/test_monitoring_service.py` | 2 | 15 (14 / 1) | `ClusterCollector` null metrics + reason, `kubespot.io/*` metadata, `/healthz` & `/metrics/*` | Real K8s API client, real Prometheus HTTP scrape, background `_poll_loop` |
| `tests/test_no_llm_scheduling_reclamation.py` | 1 | 9 (9 / 0) | `ml` + `safety` + `backend` pipeline with LLM/Agent env disabled | Real Go scheduler + Go reclaimer executing with LLM off against Kind |
| `tests/test_node_service.py` | 10 | 32 (31 / 1) | `node_service.py` endpoints (`/nodes`, `/workloads`, `/cordon`, `/reset`, `/rebalance`, `/terminal`) | SSE `/stream` endpoint, live `ml_predictor` HTTP call to `:8000` |
| `tests/test_placement.py` | 9 | 17 (17 / 0) | `parse_quantity`, taint toleration, readiness, unschedulable, selector, affinity, CPU/mem capacity, initContainers | `PreferNoSchedule`, `preferredDuringScheduling`, `PodAffinity`, PVCs, topology spread |
| `tests/test_rag.py` | 4 | 11 (11 / 0) | `rag_engine.py` log summarization, `0.72` threshold, `build_documents` | ChromaDB persistence/query, Gemini/Ollama API calls, `ask_kubesopt_rag` end-to-end |
| `tests/test_rag_and_agent.py` | 2 | 18 (17 / 1) | 16 policies, `PgVectorStore` via SQLite fallback, guardrail, ADK 4 tools, Safety rejection of AI proposal, fallback template | Real PostgreSQL `pgvector` `<=>` cosine SQL operator, live ADK Gemini tool-calling loop, `ChromaVectorStore` |
| `tests/test_safety_engine.py` | 6 | 23 (23 / 0) | All rules in `safety/rules.yaml` (control-plane, namespace, actual capacity, reserve, critical, interruptible, deadline, eviction window) | Backend audit failure handling, rule reload |
| `tests/test_scheduler.py` | 6 | 11 (11 / 0) | `choose_best_node` tie-break, `is_kubesopt_pod`, `metric_for_node` | `scheduler.py` `pick_and_bind`, `bind_pod`, watch loop, ML/Prometheus failure fallbacks |
| `tests/test_scoring.py` | 5 | 8 (8 / 0) | `FEATURES` order, `suitability_score`, `heuristic_score`, `clamp_cpu`, `scores_are_tied` | `best_by_score` tie ordering |
| `tests/test_simulation.py` | 19 | 58 (57 / 1) | `Simulator` node/workload lifecycle, spreading, cordoning, persistence, momentum proxy | Concurrency races across HTTP workers |
| `tests/test_telemetry.py` | 3 | 5 (5 / 0) | Synthetic generator shape, determinism, target bounds | None significant |
| `frontend/src/lib/format.test.ts` | 2 | 11 (11 / 0) | `formatPct`, `formatMb`, `formatCores`, `formatScore`, `statusTone` | All React components, hooks, API client, Playwright E2E |
| `scheduler-go/**/*_test.go` (4 files) | 9 funcs | ~25 | Filters, weighted score, tie-break, 3-pod parity, ML fallback, victim ranking, mock reclaim | **Not run locally** (`go` missing) |

### B.3 Completely Untested Behaviours & External Test Dependencies
- **Zero automated tests exist for:**
  1. Real Kubernetes `V1Binding` / `EvictV1` API calls against a live API server (`scheduler.py` & `scheduler-go`).
  2. `scheduler.py` `pick_and_bind()`, `collect_telemetry()`, `call_ml_service()` fallback, and `run()` watch loop.
  3. Live PostgreSQL `pgvector` SQL queries & Alembic migration against PostgreSQL (`0001_initial_schema.py` was only tested on SQLite in M1).
  4. `dashboard.py` (Streamlit UI) — 0 tests.
  5. `frontend/` React components & Playwright per-page E2E tests — 0 component/E2E tests.
  6. `run.ps1`, `run.sh`, `setup.ps1`, `setup.sh`, `scripts/smoke_test.py`, `scripts/terminal.py` — 0 automated tests.
  7. Evaluation harness (`eval/run_scenario.*`) — does not exist.
- **Test dependencies:** All 99 Python tests and 2 Vitest tests pass offline without Docker, Kind, `GEMINI_API_KEY`, or Ollama (`test_rag_and_agent.py` explicitly monkeypatches `ask_ollama`/`ask_gemini` to `None` because a local Ollama daemon was found running during M5).

---

## C. Component-by-Component Status

### 1. Scheduler Loop
- **Prototype `scheduler.py`:** **Partially working** (verified in Nov 18 cluster logs, but `pick_and_bind`/`bind_pod`/`run` have zero unit tests and use `schedulerName: kubesopt-scheduler`, not `kubespot`).
  - **Evidence:** `scheduler.py:324-330` (`is_kubesopt_pod` filters `scheduler_name == settings.scheduler_name`, `not node_name`, `phase == "Pending"`); `scheduler.py:308-321` (`bind_pod` re-reads pod before `create_namespaced_binding`); `scheduler.py:186-217` (tie-break within `SCORE_EPSILON=0.05`: least-recently-selected -> fewest pods -> name); `scheduler.py:128-144` (hard-coded defaults `15.0` CPU, `2048.0` MB RAM when Prometheus misses); `scheduler.py:156-160` (`heuristic_score` fallback); `scheduler.py:348-349` (`RETRY_AFTER_SECONDS=30.0`). Single-replica only (`README.md:293`, writes to `scheduling_logs.jsonl` / `hostPath /var/log/kubesopt`).
- **Go Scheduler `scheduler-go/`:** **Exists but untested** (`go` missing on host).
  - **Evidence:** `scheduler-go/internal/scheduler/runner.go:88-93` (`schedulerName == kubespot`), `101-120` (`defaultBind` re-read + `Bind`), `262-322` (Safety `/validate` gate), `379-448` (`ML.Predict` with fallback to current CPU/mem).

### 2. Placement Filters
- **Prototype `placement.py`:** **Verified working** (9 unit tests passing).
  - **Evidence:** `placement.py:231-253` checks `node_is_unschedulable`, `node_is_ready`, `untolerated_taints` (`NoSchedule`/`NoExecute`), `_matches_node_selector`, `_node_affinity_matches` (`requiredDuringSchedulingIgnoredDuringExecution`), and `capacity_reason` (CPU & memory using `max(sum(containers), max(init_containers)) + overhead`). **Not handled:** `PreferNoSchedule`, `preferredDuringScheduling`, `podAffinity`/`podAntiAffinity`, `topologySpreadConstraints`, PVC/volume binding, `hostPort` conflicts, ephemeral-storage capacity enforcement (`capacity_reason` only loops over `("cpu", "memory")` at `placement.py:213`).
- **Go Port `scheduler-go/internal/placement/filter.go`:** **Exists but untested** locally (`go` missing).

### 3. Scoring
- **Prototype `scoring.py`:** **Verified working** (5 unit tests passing).
  - **Evidence:** `scoring.py:56-68` formula is `(100.0 - clamp_cpu(predicted_cpu_5m)) + (ram_avail_mb / 120.0) - (pod_count * 0.5)`. Priority, deadline, fairness, and interruption cost **do not exist** anywhere in `scoring.py`.
- **Go Port `scheduler-go/internal/scoring/score.go`:** **Exists but untested** locally.
  - **Evidence:** `scheduler-go/internal/scoring/score.go:118-145` implements `w1*Priority + w2*Deadline + w3*Fairness + w4*Efficiency - w5*InterruptionCost`.

### 4. ML Service and Model
- **Prototype `ml_service.py` / `telemetry.py` / `train-model.py`:** **Verified working** (3 + 3 tests passing; trained on synthetic data).
  - **Evidence:** `telemetry.py:14-65` generates 6,000 synthetic rows (`seed=42`, `future_cpu_5m` derived from a formula + Gaussian noise). `scoring.py:11-18` defines 6 features (`cpu_now`, `cpu_1m_ago`, `cpu_5m_avg`, `cpu_slope`, `ram_avail_mb`, `pod_count`), CPU target only, no baseline model in `train-model.py`. `ml_service.py:41-47` validates CPU `0..100`, `ram_avail_mb >= 0`, `pod_count >= 0` (returns HTTP 422 on bad input).
- **New `services/ml/`:** **Partially working** (2 unit tests pass; `model_meta.json` overwritten on `2026-11-30` with `xgboost-v2` CPU+Memory + baseline held-out metrics: CPU XGBoost MAE `1.83%`, RMSE `2.3312%`, R² `0.990768` vs Baseline MAE `5.9163%`, RMSE `7.578%`; Memory XGBoost MAE `1.1299%`, RMSE `1.4453%`, R² `0.99109` vs Baseline MAE `1.6713%`, RMSE `2.0507%`). Not yet exercised against live cluster Prometheus traffic.

### 5. Telemetry and Prometheus
- **Prototype (`scheduler.py` + `deploy/30-prometheus.yaml`):** **Partially working** (Prometheus manifest & queries verified on Nov 18; currently cluster is down; `scheduler.py` hard-codes defaults `15.0`/`2048.0` instead of `null` when Prometheus misses).
  - **Evidence:** `scheduler.py:29-38` queries `node_cpu_seconds_total{mode="idle"}` (`1m`, `1m offset 1m`, `5m`) and `node_memory_MemAvailable_bytes`; `scheduler.py:84-92` assumes `instance == "<InternalIP>:9100"`; `deploy/30-prometheus.yaml:15-17` rewrites `__address__` to `${1}:9100`.
- **New `services/monitoring/`:** **Partially working** (`collector.py:157-237` stores unavailable metrics as `None` + `unavailable_reason`; unit-tested with mocked K8s/Prom; untested against live cluster).

### 6. Accuracy Tracker
- **Status:** **Partially working** (logic unit-tested in `test_accuracy.py`, 7 tests passing, but data is stale and manual-only).
  - **Evidence:** `prediction_checks.jsonl:1-2` contains **2 checks**, both dated `2026-11-18T09:17:36+00:00` (decisions at `09:02:18` and `09:02:20` on `kubesopt-cluster-worker2`), with `abs_error` `3.45` and `3.51` -> **real MAE = `3.48%`**. Does **not** run automatically (CLI `python accuracy_tracker.py` only). `services/ml/forecaster.py:287-340` adds an automated `evaluate_due` loop, untested live.

### 7. Decision Log
- **Status:** **Partially working** (real Nov 18 records exist in JSONL, but stale and split across pod/local files).
  - **Evidence:** `scheduling_logs.jsonl:1-8` has **8 records**, all from `2026-11-18T09:02:16Z` to `09:20:44Z`: 6 `scheduled`, 1 `bind_failed` (`409 Conflict`), 1 `unschedulable` (`kubesopt-oversized`). Each record (~1.1–1.5 KB) stores `timestamp`, `pod`, `status`, `selected_node`, `winning_score`, `tie_break`, `candidates`, `filtered_out`, `dry_run`. In-cluster scheduler writes to `/var/log/kubesopt/scheduling_logs.jsonl` (`deploy/40-scheduler.yaml:31,40-46`); `cluster_sync.py:139-170` merges via `kubectl exec cat` deduplicating by `(timestamp, pod, status)`.

### 8. RAG Engine
- **Prototype `rag_engine.py`:** **Verified working** (live CLI verified on 5 sample questions, 4 unit tests passing).
  - **Evidence:** Indexes 4 docs in `docs/knowledge/*.md` + 8 summaries from `scheduling_logs.jsonl` = **12 documents** (`chroma_db/index_state.json:2-13`), whole-doc chunks, ChromaDB `DefaultEmbeddingFunction` + `hnsw:space: cosine`, guardrail `KUBESOPT_RAG_MAX_DISTANCE=0.72` (`config.py:76`), fallback `Gemini 2.5 Flash -> Ollama qwen3:8b -> Vector Retrieval Only` (`rag_engine.py:280-338`), injects `cluster_sync.live_context()` (when `kubectl` is reachable; empty when cluster is down).
  - **Real output from 5 sample CLI runs (`python rag_engine.py --ask ...` on `2026-12-10`):**
    1. `"How does KubeSopt calculate node suitability scores?"` -> Engine: `Gemini 2.5 Flash (Cloud)`; cited formula `(100 - predicted_cpu_5m) + (ram_avail_mb / 120) - (pod_count * 0.5)`; sources: `scoring.md`, `kubesopt-test-pod`, `dqrwt`.
    2. `"Why would a Kubernetes pod get stuck in Pending or OOMKilled?"` -> Engine: `Gemini 2.5 Flash (Cloud)`; cited `pending-pods.md`, `oomkilled-crashloop.md`, `kubesopt-test-pod`.
    3. `"Who won the 2026 FIFA World Cup?"` -> Engine: `Guardrail Blocked`; `"Out of Scope ... does not match any cluster metrics or Kubernetes documentation"`; Sources: empty.
    4. `"What is the best recipe for chocolate cake?"` -> Engine: `Guardrail Blocked`; Sources: empty.
    5. `"Why was kubesopt-test-pod placed on its selected node?"` -> Engine: `Gemini 2.5 Flash (Cloud)`; cited `kubesopt-cluster-worker` (`105.05`, CPU now `26.46%`, pred 5m `31.29%`) vs `worker2` (`84.29`); sources: `lnkzt`, `kubesopt-test-pod`, `kubesopt-oversized`.
- **New `services/rag/` (`:8002`):** **Partially working** (16 policy docs indexed via SQLite/pgvector adapter, **but** live probe on `2026-11-30` showed `"Why was the latest pod placed on its selected node?"` scored cosine distance `0.7825 > 0.72` and was falsely blocked by the un-recalibrated guardrail).

### 9. Cluster Sync (`cluster_sync.py`)
- **Status:** **Partially working** (11 unit tests passing with mocks; live `kubectl exec` fails when cluster is stopped).
  - **Evidence:** Reads scheduler pod `/var/log/kubesopt/scheduling_logs.jsonl` (`cluster_sync.py:120-136`), writes merged `scheduling_logs.jsonl` (`139-170`), reads live nodes/pods/events via `kubectl` (`300-329`), probes Docker/scheduler/ML/Prom/Lab (`344-388`). State is duplicated across pod `hostPath`, local `scheduling_logs.jsonl`, `chroma_db/`, and now Backend SQLite/Postgres tables.

### 10. Dashboard
- **Prototype `dashboard.py` (Streamlit `:8501`):** **Exists but untested** automatically (0 tests). Has 4 tabs:
  - *Live Monitor* (`dashboard.py:129-194`): calls `sync_log()`, `load_snapshot()` (`kubectl`), `load_logs()`. Fails soft with warning when cluster is stopped; decision feed shows stale Nov 18 entries.
  - *Scheduling Audit* (`197-315`): shows counts, R², MAE (stale Nov 18 `3.48%` from `prediction_checks.jsonl`), filterable table, candidate breakdown, JSONL download.
  - *Node Lab* (`319-610`): polls `node_service.py` (`:8100`) every 3s (`@st.fragment`), creates/cordons/deletes nodes, submits/deletes workloads, shows HTML terminal.
  - *RAG Assistant* (`614-658`): calls `rag_engine.ask_kubesopt_rag()` directly in-process.
- **New `frontend/` (9-page React + Vite `:5173`):** **Partially working** (`tsc`/`eslint`/`vitest` pass, live browser check across 9 routes passed with layout wrapping issues on `1280px`/`1440px`, `/assistant` failed with guardrail + 503 TimeoutError from ADK agent, and **conflicts with the updated single-page `kubespot-ui` skill**).

### 11. Node Lab (`simulation.py`, `node_service.py`)
- **Status:** **Verified working** (29 unit/API tests passing across `test_simulation.py` and `test_node_service.py`).
  - **Evidence:** Simulated capacity model (`lab_state.json`) using request-math CPU% (`simulation.py:150-156`) + momentum fallback (`35-44`), while reusing `placement.node_filter_reason` (`177`) and `scoring.suitability_score` (`214`), optionally calling real ML `:8000` (`node_service.py:35-68`).

### 12. Deploy and Run Scripts
- **Status:** **Partially working** (`run.ps1`, `setup.ps1`, `deploy/` target the prototype Python scheduler and Streamlit UI, **not** `docker-compose.yml` or Go scheduler/reclaimer).
  - **Evidence:** `run.ps1:192-215` starts only `node_service`, `dashboard.py`, and port-forwards for `prometheus` and `kubesopt-ml`. `setup.ps1:27-33` builds `Dockerfile.{ml,scheduler,dashboard}` (`Dockerfile.scheduler` packages Python `scheduler.py`). `deploy/10-scheduler-rbac.yaml:11-23` grants `ClusterRole` `nodes`/`pods` (`get,list,watch`), `pods/binding,bindings` (`create`), `events` (`create,patch`) — lacks `pods/eviction` (`create`) needed for Reclamation and lacks `deployments`/`replicasets` (`get,list`) or PDB awareness. `deploy/40-scheduler.yaml:43-46` uses `hostPath /var/log/kubesopt` (breaks if multi-replica or rescheduled to another node). `kind-config.yaml:4-6` creates 2 workers instead of 3. On a clean machine without Docker running, `run.ps1` skips cluster services; without `go`/`make`, Go binaries and `Makefile` fail.

### 13. Configuration
- **Status:** **Partially working** (dual overlapping config systems exist: `config.py` `KUBESOPT_*` vs `shared/kubespot_common/config.py` `KUBESPOT_*`).
  - **Evidence:** Hard-coded values found in code:
    - `scheduler.py:134,143` (`15.0` CPU, `2048.0` MB RAM defaults), `scheduler.py:41` (`RETRY_AFTER_SECONDS = 30.0`), `scheduler.py:369` (`timeout_seconds=120`), `scoring.py:25` (`SCORE_EPSILON = 0.05`, `120.0` RAM divisor, `0.5` pod penalty).
    - `cluster_sync.py:28-30` (`REMOTE_LOG_PATH`, `SCHEDULER_NAMESPACE = "kubesopt"`).
    - `run.ps1:35-37` (`kubesopt-cluster`, ports `9090, 8000, 8100, 8501`, `prometheus-kube-prometheus-prometheus`).
    - `shared/kubespot_common/config.py:61` (`KUBESPOT_INTERNAL_TOKEN` default `"kubespot-internal-dev-token"`), `frontend/vite.config.ts:8-15` (proxy targets `localhost:8080`, `localhost:8100`).

---

## D. Live Run

- **Attempted probes (`2026-12-10`):**
  - `docker info --format '{{.ServerVersion}}'` -> **Failed**: `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; check if the path is correct and if the daemon is running: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
  - `kind get clusters` -> **Failed**: `ERROR: failed to list clusters: command "docker ps -a ..." failed with error: exit status 1`.
  - `kubectl get nodes` -> **Failed**: `Unable to connect to the server: dial tcp 127.0.0.1:60847: connectex: No connection could be made because the target machine actively refused it.`
- **Outcome:** Cluster could not be started because Docker Desktop daemon is not running (and sandbox blocks `C:\Users\shama\.docker\config.json` / `.kube\kuberc`). Therefore live Kind pod submission, binding, and eviction could not be executed in this audit (**Unverified** live; prior browser run on `2026-11-30` against local SQLite-backed `:8080` + `:5173` showed `/`..`/lab` rendering, zero React console errors, but `/assistant` failed with `guardrail` + `HTTP 503` TimeoutError).

---

## E. UX and Experience Problems (First-Time User, `git clone` -> Demo)

1. **[High] Two conflicting systems in one repo (`KubeSopt` vs `KubeSpot`):** `README.md`, `run.ps1`, `deploy/`, `scheduler.py`, `dashboard.py` run the old prototype (`kubesopt-scheduler`, `:8501`), while `docker-compose.yml`, `backend/`, `services/`, `scheduler-go/`, `frontend/` (`:5173`) implement a different partial architecture (`kubespot`).
2. **[High] Stale data everywhere out of the box:** `scheduling_logs.jsonl` (8 rows) and `prediction_checks.jsonl` (2 rows) are all from `2026-11-18`; a new user sees old data until manually creating cluster traffic and running `accuracy_tracker.py`.
3. **[High] Cluster requires manual Docker Desktop startup & external tools:** Without Docker Desktop running, `kind`/`kubectl` fail immediately; `go` and `make` are not installed on the host, breaking `Makefile` and local `go test`.
4. **[High] New `services/rag` guardrail blocks valid decision queries & ADK agent times out:** Observed `0.7825 > 0.72` on `"Why was the latest pod placed on its selected node?"` and `TimeoutError` -> `HTTP 503` in `adk_runner.py` (`45s` ADK wait exceeding Backend `30s` HTTP timeout).
5. **[Medium] Frontend architecture mismatch with updated `kubespot-ui` skill:** `frontend/` currently uses a 9-route sidebar layout, whereas the updated `kubespot-ui` skill mandates a **single-page, no-router, no-sidebar** console with a 4-step demo strip and right-side drawer.
6. **[Medium] Manual accuracy loop & manual log fetch in prototype:** `accuracy_tracker.py` must be run manually 5 minutes after scheduling; in-cluster logs require `cluster_sync` or `fetch_logs.ps1`.
7. **[Medium] `1280px` / `1440px` table wrapping & clipping in React prototype:** Observed `5406 Mi`, `5 h ago`, and `Correlation` / `Mem req` columns wrapping or overflowing horizontally in browser screenshots.
8. **[Low] Inconsistent naming (`KubeSopt` vs `KubeSpot`):** Repo folder (`d:\kubesopt`), filenames (`kubesopt_model.joblib`), env prefixes (`KUBESOPT_*` vs `KUBESPOT_*`), and namespaces mix spellings.

---

## F. Synopsis Gap Table

| # | Synopsis Promise | Status | Evidence |
|---|---|---|---|
| 1 | Monitoring of nodes, pods, scheduling events with history in PostgreSQL (`null` distinct from 0) | **Partially working** | `backend/app/models.py` + `services/monitoring/collector.py:209-227` store `None` + `unavailable_reason`; tested on SQLite only, not run live against Postgres/Kind. |
| 2 | CPU & memory forecasting with baseline + advanced model, MAE & RMSE reported | **Partially working** | `services/ml/forecaster.py` trains CPU+Mem XGBoost vs damped baseline & updates `model_meta.json`, but only 2 real checks exist (`prediction_checks.jsonl`) and live loop hasn't run on cluster. |
| 3 | Deterministic Go scheduler with filtering and 5-term weighted scoring | **Exists but untested** | Implemented in `scheduler-go/internal/{placement,scoring,scheduler}`; `go` not installed locally so Go tests & binary unverified; `deploy/40-scheduler.yaml` still deploys Python `scheduler.py`. |
| 4 | RAG policy retrieval with source references (FAISS or pgvector) | **Partially working** | Prototype `rag_engine.py` (Chroma, 4 docs) is **Verified working**; new `services/rag` (16 policies, `pgvector` SQLite fallback) has uncalibrated `0.72` threshold and untested real PG `pgvector` SQL. |
| 5 | Google ADK agent with 4 bounded tools | **Partially working** | `services/agent/tools.py` & `adk_runner.py` define `Agent` with 4 tools; unit test passes mocked, but live UI run hit `TimeoutError` -> `HTTP 503`. |
| 6 | Policy & Safety Engine validating every proposed action | **Verified working** (unit/API) | `safety/rules.yaml` + `services/safety/engine.py` pass 6 unit tests + AI rejection test; not yet wired into live Kind deployment. |
| 7 | Reclamation controller (ranking, validation, Eviction API with grace/PDBs, capacity verification) | **Exists but untested** | `scheduler-go/internal/reclaimer/controller.go` implements full flow, but `go test` has not run locally and no Kind manifest deploys it. |
| 8 | Searchable audit trail of proposed, validated, approved, rejected, executed actions | **Partially working** | `backend/app/routers/public.py` `/api/v1/audit` & `/audit/export` + `AuditPage.tsx` work on SQLite; untested on PostgreSQL. |
| 9 | Real-time dashboard | **Partially working** | `frontend/` (9 pages + SSE) renders and passes `tsc`/`eslint`/`vitest`, but `/assistant` failed live and layout violates updated single-page `kubespot-ui` skill. |
| 10 | Comparison with default K8s scheduling (util, idle used, deadline miss, latency, reclaim, MAE/RMSE) | **Missing** | `evaluation_runs` DB table & `EvaluationPage.tsx` exist, but `eval/run_scenario.*` harness and `reports/evaluation_report.md` do not exist. |
| 11 | Setup/demo scripts, unit/integration/E2E tests, evaluation report from real results | **Broken** (for target) | `run.ps1`/`setup.ps1`/`smoke_test.py` target old Python prototype; no Playwright E2E; no `eval` report. |
| 12 | Scheduling continues if LLM is unavailable | **Verified working** (unit) | `scheduler.py` + `scheduler-go/internal/scheduler/runner.go` + `test_no_llm_scheduling_reclamation.py` verify LLM-free scheduling; untested live in Kind. |

---

## G. Risks and Quality

- **Security:**
  - `shared/kubespot_common/config.py:61` & `.env.example:15` ship default `KUBESPOT_INTERNAL_TOKEN=kubespot-internal-dev-token`.
  - `backend/app/main.py:34-40` sets `allow_origins=["*"]` with `allow_credentials=True`; `/api/v1/*` and `/lab-api/*` have no auth.
  - `.env:1` holds a real `GEMINI_API_KEY` (untracked; verify `.dockerignore` and image build contexts never include it).
  - `deploy/10-scheduler-rbac.yaml` lacks `pods/eviction` (`create`) for reclamation and grants cluster-wide `pods`/`nodes` read.
- **Data-loss & SPOF risks:**
  - `deploy/40-scheduler.yaml:43-46` stores logs in `hostPath /var/log/kubesopt` (lost if pod moves nodes).
  - `lab_state.json` and SQLite dev files are local-disk only.
  - Only `backend` writes to PostgreSQL, which is good, but `backend` is a single point of failure with no retry queue in services (`post_internal` drops failed telemetry after 3 fast retries).
- **Race conditions:**
  - `scheduler.py` + in-cluster `kubesopt-scheduler` can race on the same Pending pods if both run (`README.md:166` requires manually scaling deployment to 0).
  - `services/safety/engine.py:42-48` tracks eviction rate limits in-memory (`_eviction_times`), so restarting `safety-engine` resets the rate limit window.
- **Code duplication & dead/unreferenced files:**
  - Two full copies of scheduler (`scheduler.py` vs `legacy/python-scheduler/scheduler.py` vs `scheduler-go/`), ML (`ml_service.py` vs `services/ml/`), RAG (`rag_engine.py` vs `services/rag/`), dashboards (`dashboard.py` vs `frontend/`), and configs (`config.py` vs `shared/kubespot_common/config.py`).
  - `scripts/fetch_logs.ps1` and `cluster_sync.py` become dead code under PostgreSQL single-store.
- **Portability risks:**
  - Windows-only `run.ps1` / `scripts/check.ps1` features vs missing `go` and `make` on host; `frontend` Vite proxy hard-codes `localhost:8080` and `localhost:8100`.

---

## H. Keep, Rewrite or Retire (Recommendation for Target Restructure)

Target structure: **PostgreSQL single data store + Backend API + single-page React frontend** (`kubespot-ui` skill).

| File / Module | Decision | One-line Reason | Protecting Tests |
|---|---|---|---|
| `backend/app/*`, `backend/alembic/*` | **Keep and refactor** | Solid 12-table Postgres/pgvector schema, SSE broker, internal auth, and CSV export; add `/api/v1/demo/*` endpoints if demo strip drives workloads. | `test_backend_api.py` (5) |
| `shared/kubespot_common/*` | **Keep as is** | Clean single-source `KUBESPOT_*` config, JSON logs, `/healthz`/`/readyz`/`/metrics`, HTTP retries. | `test_backend_api.py` |
| `placement.py` | **Keep as is** (for Node Lab) | Pure, well-tested K8s placement filters reused by `simulation.py` and `services/monitoring`. | `test_placement.py` (9) |
| `scoring.py` | **Keep and refactor** | Keep feature order contract (`FEATURES`); align formula or retire prototype `suitability_score` once Go scheduler owns scoring. | `test_scoring.py` (5) |
| `services/monitoring/*` | **Keep and refactor** | Good `null`-metric + reason collector; test against live Kind + Prometheus. | `test_monitoring_service.py` (2) |
| `services/ml/*` | **Keep and refactor** | CPU+Memory + baseline vs XGBoost + `evaluate_due` loop; verify real-sample `/train` and live checks. | `test_ml_forecasting.py` (2) |
| `services/safety/*`, `safety/rules.yaml` | **Keep and refactor** | Clean deterministic rules; persist eviction window state in Backend/Postgres instead of RAM. | `test_safety_engine.py` (6) |
| `services/rag/*`, `policies/*` | **Keep and refactor** | Recalibrate `rag_max_distance` (`~0.85`), auto-refresh decision chunks, test real `pgvector` SQL. | `test_rag_and_agent.py` (2) |
| `services/agent/*` | **Keep and refactor** | Fix `TimeoutError` handling so ADK falls back gracefully instead of HTTP 500/503; keep 4 bounded tools. | `test_rag_and_agent.py` (2) |
| `scheduler-go/*` | **Keep and refactor** | Complete Go scheduler + reclaimer; verify `go test`/`go vet` in Docker/host and add `deploy/` manifests. | `scheduler-go/**/*_test.go` (unrun) |
| `simulation.py`, `node_service.py` | **Keep and refactor** | Keep honest simulated Node Lab; proxy or surface only if retained in single-page UI / backend. | `test_simulation.py` (19), `test_node_service.py` (10) |
| `frontend/*` | **Rewrite** | Current 9-route sidebar app violates the updated single-page, no-router, no-sidebar `kubespot-ui` skill (keep `tokens.css`, `api/client.ts`, `ui.tsx` primitives). | `format.test.ts` (2) |
| `scheduler.py`, `ml_service.py`, `rag_engine.py`, `dashboard.py`, `cluster_sync.py`, `accuracy_tracker.py`, `telemetry.py`, `train-model.py` | **Retire** | Prototype root files superseded by `scheduler-go/` and `services/*` + `backend/`; move/keep only `legacy/` if needed for reference. | `test_{scheduler,ml_service,rag,cluster_sync,accuracy,telemetry}.py` |
| `scheduling_logs.jsonl`, `prediction_checks.jsonl`, `chroma_db/`, `scripts/fetch_logs.ps1` | **Retire** | Duplicate file-based state replaced by PostgreSQL single system of record. | None |
| `run.ps1`, `run.sh`, `setup.ps1`, `setup.sh`, `deploy/*.yaml`, `kind-config.yaml`, `README.md` | **Rewrite** | Update to 3-worker Kind, Go scheduler + reclaimer RBAC/manifests, Compose stack, and single-command cold start. | None |
