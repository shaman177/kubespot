# KubeSpot Service & API Contracts

All services communicate over JSON/HTTP using explicit schemas, short timeouts with retries, structured JSON logging, and `X-Correlation-ID` propagation.

## 1. Cross-Cutting Standards

### Correlation & Tracing
- Header: `X-Correlation-ID` (generated as UUIDv4 if absent; echoed on every response).
- Scheduling decisions carry a `decision_id` (UUID/prefixed string) that travels across Scheduler -> ML -> Safety -> Backend -> Audit Log -> Agent/RAG.

### Uniform Error Envelope
Every non-2xx error response from Python and Go services uses:
```json
{
  "error": {
    "code": "validation_error",
    "message": "Human-readable description",
    "details": {}
  }
}
```

### Standard Operational Endpoints
Every service exposes:
- `GET /healthz` -> `200 OK` `{ "status": "ok", "service": "<name>", "version": "1.0.0" }`
- `GET /readyz` -> `200 OK` (or `503` if required dependency is unavailable)
- `GET /metrics` -> Prometheus exposition format (`text/plain; version=0.0.4`)

### Authentication
- Public dashboard endpoints (`/api/v1/*`) are unauthenticated locally.
- Backend write ingestion (`/internal/v1/*`) requires `Authorization: Bearer <KUBESPOT_INTERNAL_TOKEN>`. Only the Backend (`:8080`) writes to PostgreSQL (`:5432`).

### Workload Labels & Annotations
KubeSpot workloads use:
- `kubespot.io/class`: `critical` | `batch`
- `kubespot.io/priority`: integer (higher = more critical, e.g. `100` critical, `10` batch)
- `kubespot.io/deadline`: RFC3339 timestamp or relative seconds (optional)
- `kubespot.io/interruptible`: `"true"` | `"false"`
- `kubespot.io/checkpointable`: `"true"` | `"false"`

---

## 2. Backend Public API (`/api/v1` on `:8080`)

OpenAPI docs are served at `GET /docs`.

- `GET /api/v1/nodes` -> `{ "nodes": [...] }` (latest node status + latest metric sample + latest forecast)
- `GET /api/v1/pods` -> `{ "pods": [...] }` (live workloads with `kubespot.io/*` metadata)
- `GET /api/v1/events` -> `{ "events": [...] }`
- `GET /api/v1/forecasts` -> `{ "forecasts": [...], "nodes": [...] }` (current vs 5m predicted CPU & memory, spare capacity, `model_name`, `source`)
- `GET /api/v1/evaluation` -> `{ "summary": {...}, "models": {...}, "checks": [...] }` (`forecast_evaluations` MAE/RMSE for baseline vs XGBoost, count)
- `GET /api/v1/decisions` -> `{ "decisions": [...] }`
- `GET /api/v1/decisions/{decision_id}` -> full decision record including `candidates`, `filtered_out`, `score_parts`, `safety_verdict`, and explanation
- `GET /api/v1/actions` -> `{ "actions": [...] }` (filterable by `action_type`, `status`)
- `GET /api/v1/audit` -> `{ "items": [...], "total": N }` (supports `q`, `severity`, `actor`, `event_type`, `limit`, `offset`)
- `GET /api/v1/audit/export` -> CSV download (`text/csv`)
- `GET /api/v1/policies` -> `{ "policies": [...] }`
- `POST /api/v1/assistant/query` -> `{ "question": "...", "decision_id": "..." }` -> `{ "answer", "sources", "engine_used", "live_state", "proposed_action" }`
- `GET /api/v1/evaluation-runs` -> `{ "runs": [...] }` (default vs KubeSpot benchmark runs)
- `GET /api/v1/health` -> `{ "services": {...}, "cluster": {...} }`
- `GET /api/v1/stream` -> `text/event-stream` emitting `metric`, `decision`, `action`, `event`, `forecast` frames.

---

## 3. Backend Internal Ingestion API (`/internal/v1` on `:8080`)

Requires `Authorization: Bearer <KUBESPOT_INTERNAL_TOKEN>`.

- `POST /internal/v1/nodes/sync` — bulk upsert `nodes`
- `POST /internal/v1/workloads/sync` — bulk upsert `workloads` (pods)
- `POST /internal/v1/metrics` — insert `metric_samples` (`null` allowed with `unavailable_reason`)
- `POST /internal/v1/events` — insert `cluster_events`
- `POST /internal/v1/forecasts` — insert `forecasts`
- `POST /internal/v1/forecast-evaluations` — insert `forecast_evaluations`
- `POST /internal/v1/decisions` — insert `decisions` + emit SSE + append `audit_log`
- `POST /internal/v1/actions` — insert `actions` + emit SSE + append `audit_log`
- `PATCH /internal/v1/actions/{action_id}` — update status/timeline + emit SSE + append `audit_log`
- `POST /internal/v1/audit` — append-only `audit_log` entry
- `POST /internal/v1/policies/sync` — upsert `policies` and `policy_chunks` embeddings
- `POST /internal/v1/evaluation-runs` — store evaluation benchmark run

---

## 4. Microservice Contracts

### Monitoring Service (`:8001`)
- `GET /metrics/nodes` -> latest per-node CPU/memory/pod counts (`null` + `unavailable_reason` when missing)
- `GET /metrics/pods` -> tracked pods and resource requests
- `GET /events` -> recent Kubernetes events

### ML Forecasting Service (`:8000`)
- `POST /predict`
  - Request: `{ "node_name", "cpu_now", "cpu_1m_ago", "cpu_5m_avg", "ram_avail_mb", "memory_now_pct", "memory_5m_avg_pct", "pod_count", "allocatable_cpu_cores", "allocatable_memory_mb", "history_count", "correlation_id" }`
  - Response: `{ "node_name", "predicted_cpu_5m", "predicted_memory_5m", "spare_cpu_pct", "spare_memory_mb", "suitability_score", "model", "model_version", "source", "baseline": {...} }`
- `GET /models` -> active models, features, held-out MAE/RMSE, `source`
- `POST /train` -> trigger retrain on real DB samples (or explicit synthetic bootstrap)
- `GET /evaluation` -> baseline vs XGBoost MAE/RMSE over held-out and live checks

### RAG Policy Engine (`:8002`)
- `POST /retrieve` -> `{ "query", "top_k" }` -> `{ "chunks": [{ "doc_id", "source", "title", "content", "distance" }], "relevant": bool }`
- `POST /answer` -> `{ "question", "top_k", "backend" }` -> `{ "answer", "sources", "engine_used", "live_state" }`
- `POST /reindex` -> sync `policies/` + recent decisions into `pgvector`

### Policy & Safety Engine (`:8003`)
- `POST /validate`
  - Request: `{ "action_id", "correlation_id", "action_type": "schedule"|"reclaim"|"admit", "source", "workload": {...}, "target_node": "...", "victims": [...], "context": {...} }`
  - Response: `{ "verdict": "approved"|"rejected", "reason_code", "message", "checks": [{ "rule", "passed", "detail" }], "rules_version" }`

### Google ADK Agent (`:8004`)
- `POST /ask` -> `{ "question", "decision_id", "correlation_id" }` -> `{ "answer", "sources", "engine_used", "tool_calls": [...], "live_state", "proposed_action" }`
- Allowed tools only: `get_cluster_metrics`, `get_resource_forecast`, `retrieve_scheduling_policy`, `propose_scheduling_action`.
