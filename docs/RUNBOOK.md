# KubeSopt runbook

## Local mode (recommended for demos)

Terminal 1 — ML service:

```bash
uvicorn ml_service:app --host 0.0.0.0 --port 8000
```

Terminal 2 — scheduler:

```bash
python scheduler.py
```

Terminal 3 — dashboard:

```bash
streamlit run dashboard.py
```

The scheduler reads `KUBESOPT_PROMETHEUS_URL` (default `localhost:9090`) and
`KUBESOPT_ML_SERVICE_URL` (default `localhost:8000/predict`) and writes
`scheduling_logs.jsonl` locally.

## In-cluster mode

```bash
kubectl apply -f deploy/
kubectl -n kubesopt get pods
kubectl -n kubesopt logs deployment/kubesopt-scheduler -f
```

Scale the scheduler down before running a local instance, otherwise both compete
for the same pods:

```bash
kubectl -n kubesopt scale deployment/kubesopt-scheduler --replicas=0
```

Decisions are appended to `/var/log/kubesopt/scheduling_logs.jsonl` on the node
that runs the scheduler, so they survive pod restarts. The dashboard and the RAG
engine call `cluster_sync.sync_decisions()` automatically, which merges the pod
log into the local file (union, never discards local rows). To copy manually:

```powershell
.\scripts\fetch_logs.ps1
```

If a kube-prometheus-stack is already installed, skip `deploy/30-prometheus.yaml`
and point the scheduler at the existing service:

```bash
kubectl -n kubesopt set env deployment/kubesopt-scheduler \
  KUBESOPT_PROMETHEUS_URL=http://prometheus-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090/api/v1/query
```

`setup.ps1` / `setup.sh` perform this detection automatically.

## Health checks

```bash
curl http://localhost:8000/health
curl -s http://localhost:9090/-/ready
kubectl -n kubesopt get nodes
kubectl get pods -o wide
```

One-shot view of every service the dashboard monitors (Docker, scheduler, ML,
Prometheus, Node Lab):

```bash
python -c "import json, cluster_sync; print(json.dumps(cluster_sync.service_health(), indent=2))"
```

Predict manually:

```bash
curl -X POST http://localhost:8000/predict \
  -H "Content-Type: application/json" \
  -d '{"node_name":"worker","cpu_now":30,"cpu_1m_ago":25,"cpu_5m_avg":28,"ram_avail_mb":2400,"pod_count":4}'
```

## Prometheus checks

Confirm node metrics exist and use `InternalIP:9100` as the instance label:

```promql
node_memory_MemAvailable_bytes
100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)
```

If the instance is a pod IP or a DNS name, the scheduler cannot match it to a
node. The provided `deploy/30-prometheus.yaml` rewrites the address using the
node's InternalIP and uses host networking for node-exporter.

## RBAC

The scheduler needs:

- `nodes`: get, list, watch
- `pods`: get, list, watch
- `pods/binding`: create
- `events`: create, patch (optional)

Apply `deploy/10-scheduler-rbac.yaml` if bindings return 403.

## RAG operations

```bash
python rag_engine.py --reindex
python rag_engine.py --ask "Which nodes were rejected for the latest pod?"
```

- The Chroma store lives in `chroma_db/` (ignored by git).
- `chroma_db/index_state.json` tracks content hashes.
- Delete `chroma_db/` to rebuild from scratch.
- Ollama: `ollama serve`, `ollama pull qwen3:8b`.
- Gemini: set `GEMINI_API_KEY` in `.env`.
- If every query is rejected, inspect the dashboard's retrieved chunks or raise
  `KUBESOPT_RAG_MAX_DISTANCE`.

## Accuracy loop

```bash
python accuracy_tracker.py --min-age 300
```

It evaluates each decision at `decision timestamp + 5 minutes` using the `@`
modifier on the PromQL range selector, so historical decisions inside the
Prometheus retention window can be checked immediately. Results go to
`prediction_checks.jsonl`; the dashboard shows the MAE.

## Common failures

| Symptom | Likely cause | Action |
|---|---|---|
| Pod remains Pending | scheduler not running or wrong `schedulerName` | `kubectl logs deployment/kubesopt-scheduler` |
| `403` on binding | missing RBAC | apply the ClusterRole/Binding |
| Scores all equal | identical kind worker metrics | tie-break is working as designed; check Prometheus labels |
| ML score shows `heuristic` | ML service unreachable | `curl localhost:8000/health` |
| Metric values look defaulted | Prometheus lookup miss | check `instance` label and port |
| RAG too slow on first query | embedding model download | allow the first download |
| Dashboard shows zero decisions | decisions still live on the scheduler node | run `scripts/fetch_logs.ps1` or use local mode |

## Cleanup

```bash
kubectl delete -f deploy/
kind delete cluster --name kubesopt-cluster
```
