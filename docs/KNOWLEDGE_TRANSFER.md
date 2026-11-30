# KubeSopt — Knowledge Transfer

> What this project is, what we have achieved, what is real vs simulated, and
> what the final project must become. Read this before touching the code.

---

## 1. The idea in one paragraph

KubeSopt is a **standalone, ML-powered Kubernetes scheduler + observability
stack** written in Python. Instead of scoring nodes on *current* CPU like
kube-scheduler, it predicts CPU utilisation **5 minutes ahead** with XGBoost,
then binds pending pods to the node with the best predicted headroom. Every
decision is logged as structured JSON, indexed into ChromaDB, and answerable by
a RAG assistant (Gemini in the cloud, Ollama Qwen offline). The whole thing is
driven by **one command** (`run.ps1`) and observed through a Streamlit
dashboard with a live monitoring window.

We deliberately did **not** rewrite this as a Go kube-scheduler plugin: a
standalone Python process keeps the project readable, demoable, and portable
across kind clusters.

## 2. Why (the problem)

- Default scheduling is reactive: it looks at CPU *now*, so a node that is idle
  but about to be slammed gets pods.
- When a pod lands somewhere "wrong", nobody can explain *why* — Kubernetes
  events expire, scheduler logs are opaque.
- Operators must juggle kubectl, Grafana, and log files to answer simple
  questions ("why did this pod go there?", "how many nodes do I have?").

KubeSopt answers all three: predict before placing, log every decision with
candidate metrics, and let an LLM explain it — with **live cluster state**
injected so answers are measured, not remembered.

## 3. What we have achieved (verified)

All items below were run and observed on this machine, not assumed.

### Phase 0–7: core scheduler (foundation)
- `placement.py` — pure filters: readiness, taints, nodeSelector, affinity,
  capacity. Unit-tested, no I/O.
- `scoring.py` — shared feature extraction + suitability score
  `(100 - predicted_cpu_5m) + ram_avail/120 + tie-break`, used by both the real
  scheduler and the Node Lab.
- `scheduler.py` — watches Pending pods with `schedulerName: kubesopt-scheduler`,
  scores candidates via Prometheus + ML service, binds via `pods/binding`,
  writes every decision (including rejections) to JSONL.
- `train-model.py` / `telemetry.py` — XGBoost trained on 6 000 synthetic rows
  (seed 42): **R² 0.9908, RMSE 2.33 %** (`model_meta.json`).
- `ml_service.py` — FastAPI `/predict` on `:8000`.
- `accuracy_tracker.py` — closed loop: compares CPU at decision time vs CPU
  300 s later using PromQL `@` modifier; current **MAE 3.48 %** (only 2 checks
  so far — see gaps).
- Deploy manifests (`deploy/`), Dockerfiles, `setup.ps1`/`setup.sh`, CI.

**Live cluster verification:** 3 demo pods bound with `mode=ml`; oversized pod
correctly rejected (`unschedulable`); RAG answered via Gemini; dashboard 200.

### RAG assistant (`rag_engine.py`)
- ChromaDB incremental index (content-hash sidecar `index_state.json`, only
  changed docs upserted, stale deleted).
- Corpus: `docs/knowledge/*.md` (4 files) + one prose summary per scheduling
  decision (8 now).
- Guardrail: cosine distance ≤ `KUBESOPT_RAG_MAX_DISTANCE` (0.72) or the
  question is refused as out of scope.
- Backend order: **Gemini 2.5 Flash → Ollama Qwen → retrieval-only**. Fully
  offline-capable; `.env` holds the key and is gitignored.

### Node Lab (capacity simulator)
- `simulation.py` + `node_service.py` (`:8100`): create nodes, submit
  workloads with replicas, cordon/delete, SSE stream, `/terminal`.
- It runs the **same** `placement.py` filters and `scoring.py` score as the
  real scheduler; uses the real ML service when reachable (`scoring_mode: "ml"`),
  else a damped-momentum proxy (`"simulated"`).
- Replica accounting verified: 6 replicas spread with decreasing scores
  194.9 → 150.04 as the target node filled up.
- kind cannot add nodes at runtime — this is a *capacity model*, labelled as
  such in the UI.

### One-command run
- `run.ps1` / `run.sh`: venv → model → Docker Desktop (auto-detects the
  non-standard install path) → kind cluster via `setup.ps1` → port-forwards
  (Prometheus `:9090`, ML `:8000`) → Node Lab `:8100` → dashboard `:8501` →
  health table with all URLs. `-Stop` kills by PID files in `.run/`.
- Verified full start → stop → start cycle; all 4 services UP.
- VS Code: `Ctrl+Shift+B` runs it; debug configs for every service.

### Sync layer + monitoring window (the interconnection — latest work)
- **`cluster_sync.py`** is now the single bridge between cluster, files, and UI:
  - `sync_decisions()` — unions the scheduler **pod's** log
    (`/var/log/kubesopt/scheduling_logs.jsonl` via `kubectl exec`) with the
    local file, de-duplicated by `(timestamp, pod, status)`. Never discards
    local rows; fails soft with `available: False` offline.
  - `cluster_snapshot()` — live nodes/pods/events via short-lived, shell-free
    `kubectl`, auto-selecting a `kubesopt` context (the current context can
    silently flip to `docker-desktop` — this guards it).
  - `service_health()` — probes Docker, scheduler deployment, ML, Prometheus,
    Node Lab (still used by `run.ps1` and the CLI).
  - `live_context()` — compact text block of measured state.
- **RAG**: every query syncs the log first (fresh decisions get indexed
  immediately), then injects `live_context()` into the prompt. Verified:
  *"The cluster currently has 3 nodes and 28 pods."* — was *"2 nodes"* before
  (corpus only ever mentioned worker/worker2).
- **Dashboard** — 4 tabs, all fed by the same sync:
  1. **Live Monitor** (monitoring window): live nodes table, user pods,
     recent events, the exact live state injected into RAG, latest synced
     decision feed.
  2. **Scheduling Audit**: counts, R², MAE, filterable decision table,
     candidate comparison *table* (winner marked ✓), rejection reasons.
  3. **Node Lab**: create nodes/submit workloads, live allocations, embedded
     monitoring terminal (3 s refresh).
  4. **RAG Assistant**: backend picker, sample queries, retrieved-chunk
     inspector.
- Removed the two redundant graphs ("Winning score over time" line chart,
  candidate bar chart) and fixed all mojibake (`â€"` → `—`, `RÂ²` → `R²`).
- Auto-sync on dashboard load pulled the missing 8th decision
  (`kubesopt-test-pod`) into the local log — now committed.

### Quality gates
- **81 tests** across 11 test files — `venv\Scripts\python.exe -m pytest -q`.
- `ruff check .` clean (E, F, I, B, UP; line-length 100).
- Docs: README, DESIGN, RUNBOOK, DEMO, this file.
- **86 commits**, one file at a time, working tree clean.

## 4. How the pieces fit (data flow)

```
Pending pod ──► scheduler.py ──► placement.py (filters) ──► scoring.py (features)
                   │  ▲                                        │
                   │  └── Prometheus :9090 ◄── node_exporter    │
                   ▼                                            ▼
             ml_service.py :8000 (XGBoost predict) ◄── train-model.py
                   │
                   ▼
        V1Binding + scheduling_logs.jsonl (local & /var/log/kubesopt in pod)
                   │
        ┌──────────┴──────────────┐
        ▼                         ▼
 cluster_sync.py              rag_engine.py
 (merge log, live             (index docs+decisions,
  kubectl snapshot,            inject live_context,
  health)                      Gemini→Ollama)
        │                         │
        └──────────┬──────────────┘
                   ▼
        dashboard.py (Live Monitor / Audit / Node Lab / RAG)
                   ▲
        node_service.py :8100 (Node Lab, same filters+score)
```

**Rule of thumb:** if a number appears on screen, it must come from
`scheduling_logs.jsonl`, `cluster_sync`, the Node Lab state, or model metadata
— never hardcoded.

## 5. Real vs simulated (honesty table — keep this updated)

| Piece | Status | Evidence / note |
|---|---|---|
| kind cluster, 3 nodes, scheduler + ML pods | **Real** | `kubectl get nodes/pods` |
| Scheduling decisions (8, incl. 1 unschedulable, 1 bind_failed) | **Real** | pod log, `mode=ml` |
| XGBoost model, `/predict` | **Real** (synthetic training data) | R² 0.9908, disclosed in UI caption |
| Prometheus metrics → prediction inputs | **Real** | port-forwarded `:9090` |
| RAG retrieval + Gemini answers | **Real** | live query returns measured 3 nodes / 28 pods |
| Live cluster snapshot in dashboard/RAG | **Real** | `cluster_sync.cluster_snapshot()` |
| Decision-log sync | **Real** | 7 → 8 entries merged this session |
| Node Lab nodes & CPU/MEM bars | **Simulated by design** | capacity model: CPU% = used_requests/capacity from fixed `idle_cpu`; kind can't add nodes |
| Lab scoring fallback | **Simulated only when ML down** | damped-momentum proxy, `scoring_mode` shown in UI |
| Model R² / RMSE | Fit to synthetic simulator, not cluster | disclosed in caption |
| Accuracy MAE 3.48 % | **Thin** — only 2 checks (Nov 18) | needs live traffic to become meaningful |
| Cluster events table | Real but often empty | k8s events expire after ~1 h |

## 6. What we are trying to do — the final project

**Vision:** a single-pane, fully interconnected demo where *every window tells
the same, live truth*: schedule a pod → see it land in the audit trail → see
the live cluster reflect it → ask RAG why → get an answer grounded in the
measured state — all from one command.

### Definition of done (final state)

1. **Live end-to-end loop, not snapshots.** Deploy `ml-deployment.yaml` while
   the dashboard is open and watch: decision appears in Live Monitor feed →
   pod shows in live pods table → RAG can explain it. No manual
   `fetch_logs.ps1`, no stale tab.
2. **Accuracy loop closes with real data.** `prediction_checks.jsonl` grows
   from real decisions (needs pods scheduled *now*, not Nov 18), MAE reported
   over a meaningful sample (target: ≥ 30 checks), dashboard chart/table of
   predicted vs actual.
3. **Monitoring window is the operator's home.** Live Monitor shows what's
   going on at a glance: nodes, pods, events, recent decisions, and — pending —
   useful Prometheus signals (per-node CPU now vs predicted) so "what will
   happen in 5 min" is visible, while *removing* charts that don't earn their
   space (already removed two).
4. **Every source stays in sync automatically.** Pod log ⇄ local JSONL ⇄
   Chroma index ⇄ dashboard ⇄ RAG — one sync path (`cluster_sync`), triggered
   on dashboard load and before every RAG query. Docker/kind brought up by
   `run.ps1` so "is it up?" has one answer.
5. **Settings stay single-sourced.** Everything configurable lives in
   `config.py` / `.env` (`KUBESOPT_*`); scripts, services and UI read the same
   values. No drift between run.ps1, node_service, dashboard.
6. **Honest lab.** Node Lab keeps simulating capacity (labelled), but shares
   filters/score/ML with the real scheduler — a decision made in the lab and
   in the cluster must be explainable with the same code path.
7. **Ship-shape:** 81+ tests green, ruff clean, docs (README/DESIGN/RUNBOOK/
   DEMO/KT) match reality, one-command run works from a cold machine.

### Known gaps (the actual remaining work)

| Gap | Why it matters | Direction |
|---|---|---|
| `prediction_checks.jsonl` has 2 rows | MAE is not trustworthy | run fresh demo traffic; `accuracy_tracker` already has the PromQL `@` logic |
| No fresh scheduling decisions since Nov 18 | audit/feed look stale | redeploy demo pods via `run.ps1` + `kubectl apply` |
| Live Monitor lacks *predicted* metrics | the whole point of the project is 5-min prediction | surface ML `/predict` vs current Prometheus CPU per node |
| RAG corpus is 4 static docs | depth of answers | generate runbooks from real incidents; keep decision summaries flowing |
| Node Lab CPU bars are request-math | reads "flat/fake" | optional: feed real Prometheus metrics into lab nodes when available |
| Accuracy chart not yet in UI | closed loop is invisible | small table in Audit tab (predicted vs actual vs error) |
| `events` often empty | monitoring window looks sparse | fall back to scheduler decision feed (already shown) — acceptable |

## 7. How to run & verify (cheat sheet)

```powershell
.\run.ps1              # everything live (Docker, cluster, forwards, lab, dashboard)
.\run.ps1 -Terminal    # + monitoring terminal
.\run.ps1 -Stop        # stop all (logs in .run/)
```
```bash
venv\Scripts\python.exe -m pytest -q        # 81 tests
venv\Scripts\python.exe -m ruff check .     # lint
venv\Scripts\python.exe rag_engine.py --ask "How many nodes are in the cluster right now?"
```
- Dashboard `http://localhost:8501` · Node Lab `http://localhost:8100/state`
- ML `:8000` · Prometheus `:9090`

## 8. Environment gotchas (learned the hard way)

- **Docker Desktop** is installed at `%LOCALAPPDATA%\Programs\DockerDesktop`
  (non-standard) — `run.ps1` probes three known paths.
- **kubectl context flips** to `docker-desktop`; `cluster_sync` prefers any
  context containing `kubesopt`.
- **Docker data disk** relocated to `D:\docker-data\wsl\disk` with a junction at
  `%LOCALAPPDATA%\Docker\wsl\disk`.
- **Git Bash `kill` cannot signal native Windows PIDs** — `run.sh --stop`
  delegates to `run.ps1 -Stop` on Windows.
- **kind cluster** = `kubesopt-cluster` (control-plane + worker + worker2);
  control-plane is tainted → never appears in decision logs (this is why RAG
  used to say "2 nodes").
- **Scheduler decisions** persist via `hostPath: /var/log/kubesopt` (single
  replica only — directory is not replicated).
- **Never bake `.env` into images**; it holds the real `GEMINI_API_KEY`.
- PowerShell 5.1 + `$ErrorActionPreference = "Stop"` throws on native stderr —
  `run.ps1` downgrades it around probes (`Invoke-Native`).

## 9. Conventions

- **Commit each file separately** (user preference): `git add <file>; git
  commit -m "..." -- <file>`.
- Fail soft in integration code: return `available: False`, never crash the
  dashboard or scheduler.
- Offline-first: Gemini is opt-in; everything works with Ollama or retrieval
  only.
- Tests next to the feature (`tests/test_<module>.py`); ruff before commit.
