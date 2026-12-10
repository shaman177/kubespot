# KubeSpot Audit — Handoff Summary

## What Works (Verified)
- **Python test suite & linter:** `99 passed in 93.90s` (`pytest -v`) and `ruff check .` passed with zero issues (`e02ed82`).
- **Frontend build checks:** `eslint .`, `tsc --noEmit`, and `vitest --run` (`2 tests`) all passed cleanly.
- **Placement & scoring core:** `placement.py` (9 tests) and `scoring.py` (5 tests) pass unit tests; `ml_service.py` (3 tests) serves `/predict` on synthetic CPU data.
- **Prototype RAG (`rag_engine.py`):** Verified live on 5 questions (`Gemini 2.5 Flash` answered 2 in-scope + 1 decision question with cited numbers; guardrail blocked 2 out-of-scope questions).
- **Node Lab (`simulation.py` + `node_service.py`):** 29 tests pass; creates simulated nodes, allocates replicas, and streams SSE events.
- **Restructure Backend & Safety (`backend/`, `services/safety/`):** SQLite-backed tests verify 12-table schema, bearer auth, null metrics with reason, CSV audit export, SSE broker, and all YAML safety rules (including rejecting AI proposals).
- **ML forecasting (`services/ml/`) & ADK tools (`services/agent/`):** Unit tests verify CPU+Memory XGBoost vs baseline, fallback on insufficient history, 16 policies, and deterministic template fallback when LLM is mocked off.

## What Is Tested vs Not Tested
- **Counts:** `99` Python tests across `17` files (`322` assertions), `2` Vitest tests, `9` Go test functions (not run). Coverage tooling (`pytest-cov`) is **not installed** in `venv` (coverage % unverified).
- **Not tested at all:** Live Kubernetes `V1Binding` / `EvictV1`, live Prometheus HTTP scraping, real PostgreSQL `pgvector` SQL queries, Go `go test`/`go vet` (`go` not installed locally), `dashboard.py`, React component/Playwright E2E tests, `run.ps1`/`setup.ps1`, and default-vs-KubeSpot evaluation runs.

## Real Numbers (Measured)
- **Prototype decisions logged:** `8` in `scheduling_logs.jsonl` (all from `2026-11-18`: 6 `scheduled`, 1 `bind_failed` 409, 1 `unschedulable`).
- **Accuracy checks & real MAE:** `2` rows in `prediction_checks.jsonl` (from `2026-11-18`, errors `3.45%` and `3.51%`, real **MAE `3.48%`**).
- **Model metrics & training data:** Trained on **synthetic** generator (`cluster_telemetry.csv`, `6,000` rows, `seed=42`). `model_meta.json` (`xgboost-v2`): CPU XGBoost held-out MAE `1.83%`, RMSE `2.3312%`, R² `0.990768` vs Baseline MAE `5.9163%`, RMSE `7.578%`; Memory XGBoost MAE `1.1299%`, RMSE `1.4453%`, R² `0.99109` vs Baseline MAE `1.6713%`, RMSE `2.0507%`.
- **RAG documents indexed:** Prototype `chroma_db` holds `12` items (`4` markdown docs + `8` decision summaries). New `policies/` holds `16` markdown policy files.

## Top 10 Problems (Ranked)
1. **Cluster cannot start right now:** Docker Desktop daemon is down (`//./pipe/dockerDesktopLinuxEngine` missing) and `kubectl` refuses connection; live Kind verification is blocked.
2. **Two competing codebases in one repo:** Prototype root Python files (`scheduler.py`, `dashboard.py`, `run.ps1`) coexist alongside partial M1–M6 restructure (`backend/`, `services/`, `scheduler-go/`, `frontend/`).
3. **Go toolchain & `make` missing on host:** `scheduler-go/` (`2,337` lines) has never been compiled or tested locally (`go : NOT FOUND`).
4. **Frontend violates updated single-page `kubespot-ui` skill:** `frontend/` implements a 9-route sidebar app instead of the required single-page, no-router, no-sidebar layout with demo strip and right-side drawer.
5. **No default-scheduler comparison harness:** `eval/run_scenario.*` and `reports/evaluation_report.md` are completely missing.
6. **New `services/rag` guardrail blocks valid decision queries & ADK agent times out:** Observed cosine distance `0.7825 > 0.72` on decision question and `TimeoutError -> HTTP 503` in `adk_runner.py`.
7. **Stale cluster data & manual accuracy loop:** All real cluster logs and accuracy checks are from `2026-11-18`; `accuracy_tracker.py` only runs manually.
8. **PostgreSQL & `pgvector` untested live:** All Backend/RAG DB tests ran against SQLite fallback, never live `pgvector/pgvector:pg16`.
9. **Deploy manifests & RBAC incomplete for target:** `kind-config.yaml` has 2 workers (needs 3), `deploy/` deploys Python `scheduler.py` (`hostPath` single-replica), and RBAC lacks `pods/eviction`.
10. **In-memory safety rate limit & UI polish gaps:** `SafetyEngine._eviction_times` resets on restart; `1280px` React tables wrap (`5406 Mi`, `5 h ago`) and clip (`Correlation`, `Mem req`).

## Synopsis Gap Table
1. Monitoring + Postgres history (`null` != 0): **Partially working**
2. CPU+Memory forecasting + baseline/XGBoost MAE/RMSE: **Partially working**
3. Deterministic Go scheduler + 5-term weighted score: **Exists but untested**
4. RAG policy retrieval with sources (`pgvector`): **Partially working**
5. Google ADK agent with 4 bounded tools: **Partially working**
6. Policy & Safety Engine validating every action: **Verified working** (unit/API)
7. Reclamation controller (rank, validate, Eviction API, verify): **Exists but untested**
8. Searchable audit trail of actions: **Partially working**
9. Real-time dashboard: **Partially working** (conflicts with single-page spec)
10. Comparison with default K8s scheduling: **Missing**
11. Setup/demo scripts, E2E tests, real evaluation report: **Broken**
12. Scheduling continues with LLM unavailable: **Verified working** (unit)

## Keep / Rewrite / Retire (Compressed)
- **Keep as is:** `placement.py`, `shared/kubespot_common/*`
- **Keep & refactor:** `backend/*`, `services/{monitoring,ml,safety,rag,agent}/*`, `safety/rules.yaml`, `policies/*`, `scheduler-go/*`, `scoring.py`, `simulation.py`, `node_service.py`
- **Rewrite:** `frontend/*` (to single-page console per updated `kubespot-ui`), `run.ps1`/`run.sh`, `setup.ps1`/`setup.sh`, `deploy/*.yaml`, `kind-config.yaml`, `README.md`
- **Retire:** `scheduler.py`, `ml_service.py`, `rag_engine.py`, `dashboard.py`, `cluster_sync.py`, `accuracy_tracker.py`, `telemetry.py`, `train-model.py`, `scheduling_logs.jsonl`, `prediction_checks.jsonl`, `chroma_db/`, `scripts/fetch_logs.ps1`

## Manual Steps from `git clone` to Demo (Current Prototype)
1. Copy `.env.example` to `.env` (optional `GEMINI_API_KEY`).
2. Start Docker Desktop manually if daemon is down / blocked.
3. Run `.\run.ps1` (creates `venv`, trains model, creates Kind cluster, builds/loads images, starts port-forwards, Node Lab, Streamlit).
4. Run `kubectl apply -f ml-deployment.yaml` to trigger decisions.
5. Wait ≥ 5 minutes and run `python accuracy_tracker.py` for MAE checks.
6. Optionally run `ollama serve` + `ollama pull qwen3:8b` for local RAG.
*(Target `docker-compose.yml` + Go scheduler stack currently has no single startup script.)*
