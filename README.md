# KubeSopt

ML-powered predictive Kubernetes scheduler with Prometheus telemetry and a RAG
observability assistant.

Instead of scoring nodes on *current* CPU, KubeSopt predicts CPU utilisation five
minutes ahead with XGBoost, then binds pending pods to the node with the best
predicted headroom. Every decision is recorded as structured JSON and indexed
into ChromaDB, so you can ask an LLM **why** a pod landed where it did.

## Architecture

```mermaid
flowchart LR
    A[Pending pod<br/>schedulerName: kubesopt-scheduler] --> B[scheduler.py]
    B --> C{placement.py<br/>readiness, taints,<br/>selector, affinity, capacity}
    C -->|rejected| L[(scheduling_logs.jsonl)]
    C -->|survivors| D[node_exporter :9100]
    D --> E[Prometheus :9090]
    E --> B
    B --> F[ml_service.py :8000<br/>XGBoost predict]
    F --> B
    B -->|V1Binding| G[Kubernetes API]
    B --> L
    L --> H[rag_engine.py<br/>ChromaDB + Gemini/Qwen]
    L --> S[cluster_sync.py<br/>log merge + live kubectl state]
    S --> H
    S --> I[dashboard.py<br/>Streamlit]
    H --> I
    L --> I
```

## Components

| File | Purpose |
|---|---|
| `scheduler.py` | Watches Pending pods, filters nodes, calls the ML service, binds pods, writes decisions. |
| `placement.py` | Pure Kubernetes placement rules: readiness, taints/tolerations, nodeSelector, required affinity, CPU/memory capacity. |
| `scoring.py` | Shared feature order, score formula, tie detection. Used by training, serving and scheduling. |
| `telemetry.py` | Reproducible synthetic dataset generator. |
| `train-model.py` | Trains the XGBoost regressor and writes `model_meta.json`. |
| `ml_service.py` | FastAPI inference service (`/health`, `/predict`). |
| `rag_engine.py` | Incremental ChromaDB index over docs + decisions; Gemini → Ollama → retrieval fallback; live `kubectl` snapshot injected into every prompt. |
| `cluster_sync.py` | Merges the scheduler pod's decision log into the local JSONL, reads live nodes/pods/events, probes service health. |
| `dashboard.py` | Streamlit Live Monitor (health, live cluster, decision feed), audit trail, candidate tables and RAG chat. |
| `accuracy_tracker.py` | Closed-loop validation: compares predicted CPU with the real value five minutes later. |
| `deploy/` | Namespace, RBAC, ML service, scheduler, and an optional Prometheus + node-exporter bundle. |
| `docs/knowledge/` | Markdown indexed by the RAG assistant. |

## Prerequisites

- Python 3.12+
- Docker, `kind`, `kubectl` for the cluster demo
- Optional: [Ollama](https://ollama.com) with `qwen3:8b` for local answers
- Optional: `GEMINI_API_KEY` for cloud answers

## Quickstart

### 0. One command (recommended)

```powershell
.\run.ps1
```

or on Linux/macOS:

```bash
./run.ps1 # PowerShell Core: pwsh ./run.ps1
```

`run.ps1` brings the **whole project live** in one step:

1. Creates `venv` and installs requirements if missing, trains the model if missing.
2. Starts Docker Desktop if the daemon is down.
3. Creates/reuses the kind cluster and runs `setup.ps1` (build, load, deploy) when needed.
4. Starts the Prometheus (`:9090`) and ML service (`:8000`) port-forwards.
5. Starts the Node Lab service (`:8100`) and the Streamlit dashboard (`:8501`).
6. Waits for every health endpoint and prints a status table with all URLs.

Flags:

| Flag | Effect |
|---|---|
| `-Terminal` | Also open a window with the live monitoring terminal (`scripts/terminal.py`). |
| `-Open` | Open the dashboard in the browser when it is ready. |
| `-Setup` | Force a rebuild/redeploy of the cluster first. |
| `-Stop` | Stop everything the script started (logs stay in `.run/`). |

In VS Code: **Terminal → Run Build Task** (`Ctrl+Shift+B`) runs `run.ps1`;
the Tasks menu also has *start + monitoring terminal*, *stop everything*, and
*setup cluster*. Debug configs for the Node Lab, ML service, dashboard,
scheduler and terminal are under **Run and Debug**.

### 1. Install

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

On Linux/macOS use `source venv/bin/activate` and `cp .env.example .env`.

### 2. Train the model

```powershell
python train-model.py
```

This writes `cluster_telemetry.csv`, `kubesopt_model.joblib` and `model_meta.json`.
The shipped model is trained on synthetic data; retraining prints the real RMSE/R².

### 3. Start the cluster

```powershell
.\setup.ps1
```

or:

```bash
./setup.sh
```

The script creates or reuses a kind cluster named `kubesopt-cluster`, builds and loads the
images, applies the ML service and scheduler, and starts port-forwards for
Prometheus (`:9090`) and the ML service (`:8000`).

If a kube-prometheus-stack is already installed, `setup.ps1` finds its
`prometheus-kube-prometheus-prometheus` Service and points the scheduler at it
instead of deploying a second node-exporter that would collide on hostPort 9100.
Set `KUBESOPT_PROMETHEUS_URL` to override the choice explicitly.

Manual equivalent:

```bash
kind create cluster --name kubesopt-cluster --config kind-config.yaml
docker build -f Dockerfile.ml -t kubesopt-ml:dev .
docker build -f Dockerfile.scheduler -t kubesopt-scheduler:dev .
kind load docker-image kubesopt-ml:dev --name kubesopt-cluster
kind load docker-image kubesopt-scheduler:dev --name kubesopt-cluster
kubectl apply -f deploy/
kubectl -n kubesopt port-forward svc/prometheus 9090:9090
kubectl -n kubesopt port-forward svc/kubesopt-ml 8000:8000
```

### 4. Run the scheduler

**Option A — in-cluster (default from `setup.ps1`):** already running.

```bash
kubectl apply -f ml-deployment.yaml
kubectl get pods -o wide -w
```

Copy decisions out of the pod for the dashboard:

```powershell
.\scripts\fetch_logs.ps1
```

**Option B — locally (recommended for the dashboard):**

```bash
kubectl -n kubesopt scale deployment/kubesopt-scheduler --replicas=0
kubectl apply -f ml-deployment.yaml
python scheduler.py
```

This writes `scheduling_logs.jsonl` in the repository, which the dashboard reads
directly. Useful flags: `--dry-run`, `--once`, `--log-level DEBUG`.

### 5. Start the dashboard

```bash
streamlit run dashboard.py
```

### 6. Enable generated RAG answers

```bash
ollama pull qwen3:8b
ollama serve
```

or set `GEMINI_API_KEY` in `.env`. With neither, the assistant still works in
retrieval-only mode.

### 7. Validate predictions

Five or more minutes after a decision:

```bash
python accuracy_tracker.py
```

The script queries Prometheus at the decision timestamp plus the five-minute
forecast horizon, then appends predicted-vs-actual results to
`prediction_checks.jsonl`. The dashboard shows the mean absolute error.

## How a decision is made

1. `scheduler.py` watches Pending pods with `schedulerName: kubesopt-scheduler`.
2. `placement.py` rejects nodes that are unschedulable, not Ready, have
   untolerated `NoSchedule`/`NoExecute` taints, do not match `nodeSelector` or
   required node affinity, or lack CPU/memory capacity.
3. For every survivor, Prometheus is queried once per metric:
   CPU now, CPU one minute ago, 5-minute average, and available RAM.
4. The ML service predicts CPU five minutes ahead.
5. The suitability score is `(100 - predicted_cpu_5m) + (ram_avail_mb / 120) - (pod_count * 0.5)`.
6. Ties within 0.05 points prefer the least recently selected node, then fewer
   pods, then the lexicographically smaller name.
7. The pod is bound with a `V1Binding`. The pod is re-read first to avoid
   conflicts, and the full candidate breakdown is appended to
   `scheduling_logs.jsonl`.

If the ML service is unreachable, the same formula is used with the current CPU
as the prediction. If Prometheus is unreachable, documented defaults are used and
the decision log shows the values that were actually scored.

## Configuration

All settings are optional and read from the environment (`.env` is loaded
automatically):

| Variable | Default | Meaning |
|---|---|---|
| `KUBESOPT_PROMETHEUS_URL` | `http://localhost:9090/api/v1/query` | Prometheus query endpoint |
| `KUBESOPT_ML_SERVICE_URL` | `http://localhost:8000/predict` | ML inference endpoint |
| `KUBESOPT_NODE_EXPORTER_PORT` | `9100` | Port used to match Prometheus instances |
| `KUBESOPT_SCHEDULER_NAME` | `kubesopt-scheduler` | Opt-in `spec.schedulerName` |
| `KUBESOPT_LOG_FILE` | `scheduling_logs.jsonl` | Decision log path |
| `KUBESOPT_MODEL_PATH` | `kubesopt_model.joblib` | Model artifact |
| `KUBESOPT_MODEL_META_PATH` | `model_meta.json` | Model metadata |
| `KUBESOPT_CHROMA_DIR` | `chroma_db` | Vector store directory |
| `KUBESOPT_RAG_COLLECTION` | `kubesopt_knowledge` | Chroma collection |
| `KUBESOPT_RAG_MAX_DISTANCE` | `0.72` | Guardrail cosine threshold |
| `KUBESOPT_KNOWLEDGE_DIR` | `docs/knowledge` | Indexed markdown docs |
| `KUBESOPT_OLLAMA_URL` | `http://localhost:11434` | Ollama endpoint |
| `KUBESOPT_OLLAMA_MODEL` | `qwen3:8b` | Local model |
| `KUBESOPT_GEMINI_MODEL` | `gemini-2.5-flash` | Cloud model |
| `KUBESOPT_HTTP_TIMEOUT` | `10` | Timeout in seconds for Prometheus and ML requests |
| `KUBESOPT_DRY_RUN` | `false` | Score and log without binding |

Relative paths resolve against the repository root, so the project is portable.

## RAG assistant

The index combines the markdown files in `docs/knowledge/` with every scheduling
decision and rejection. Indexing is incremental: unchanged documents are not
re-embedded, and documents removed from disk are deleted from the collection.
Queries below the cosine-distance guardrail are rejected as out of scope.

```bash
python rag_engine.py --reindex
python rag_engine.py --ask "Why was the latest pod placed on worker-2?"
```

Answer order: Gemini (if `GEMINI_API_KEY` is set) → local Ollama → raw retrieved
chunks. The dashboard shows which engine answered and lets you inspect the
retrieved chunks.

## Tests and lint

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

The suite covers the score formula, feature contract, placement filters, tie
breaking, configuration, API validation, log summarization, incremental index
document building, and accuracy checks. It does not require a cluster, an API
key, or Ollama.

## Limitations

- The shipped model is trained on **synthetic** telemetry. Its R² (about 0.99)
  measures fit to the generator, not real-cluster forecasting accuracy. Use
  `accuracy_tracker.py` for real numbers.
- KubeSopt is a standalone scheduler process, not a kube-scheduler plugin.
- No preemption, gang scheduling, priority eviction, PVC binding, or topology
  spread.
- Prometheus must expose node metrics with an `instance` label matching
  `InternalIP:9100` (the provided manifests do this via the node service
  discovery role). If your setup differs, set `KUBESOPT_NODE_EXPORTER_PORT` or
  adapt `metric_for_node`.
- The in-cluster scheduler writes decisions to `/var/log/kubesopt` on the node
  (`hostPath`), so they survive pod restarts. `cluster_sync.sync_decisions()`
  merges them into the local file automatically whenever the dashboard loads or
  the RAG engine answers (`scripts/fetch_logs.ps1` still works for a manual
  copy). The directory is not replicated across nodes; run one scheduler
  replica.
- Prometheus and ML requests time out after `KUBESOPT_HTTP_TIMEOUT` seconds and
  fall back to heuristics rather than block scheduling indefinitely.

## Project structure

```
.
├── run.ps1                   # one command: start/stop the whole project
├── scheduler.py             # custom scheduler loop
├── cluster_sync.py          # sync: pod log <-> local, live kubectl, health
├── placement.py             # pure node filters
├── scoring.py               # shared features + score
├── simulation.py            # Node Lab capacity model (create nodes, allocate)
├── node_service.py          # Node Lab REST API + SSE/terminal endpoints
├── telemetry.py             # synthetic dataset
├── train-model.py           # training
├── ml_service.py            # FastAPI inference
├── rag_engine.py            # ChromaDB + LLM fallback
├── dashboard.py             # Streamlit UI (Live Monitor / Audit / Node Lab / RAG)
├── accuracy_tracker.py      # closed-loop validation
├── deploy/                  # Kubernetes manifests
├── docs/knowledge/          # RAG corpus
├── scripts/                 # terminal.py (live monitor), smoke test, log fetch
├── tests/                   # pytest suite
├── .vscode/                 # run tasks + debug configs
└── Dockerfile.{ml,scheduler,dashboard}
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| Pods stay Pending | Confirm the scheduler is running and the pod uses `schedulerName: kubesopt-scheduler`. |
| Scheduler logs 403 on binding | Apply `deploy/10-scheduler-rbac.yaml`. |
| Scores look like defaults (15% CPU) | Prometheus is not returning metrics; check the instance label and port-forward. |
| RAG says "Out of Scope" | The question is below the distance guardrail; inspect retrieved chunks or raise `KUBESOPT_RAG_MAX_DISTANCE`. |
| Chroma first query is slow | The default embedding model is downloaded on first use. |
| Ollama answers contain thinking text | The client strips `think` blocks and disables thinking for `qwen3`. |

## Security

`.env` is ignored by git and Docker. If a real `GEMINI_API_KEY` was ever
committed to history, rotate it. The key is never baked into images.
