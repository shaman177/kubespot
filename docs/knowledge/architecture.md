# KubeSopt architecture

KubeSopt is a custom Kubernetes scheduler written in Python. It watches for pods
in `Pending` state whose `spec.schedulerName` is `kubesopt-scheduler`, filters
nodes with standard Kubernetes placement rules, scrapes live CPU and RAM metrics
from Prometheus, asks an XGBoost service for the predicted CPU load five minutes
ahead, and binds the pod to the highest-scoring node.

Pipeline:

1. `scheduler.py` watches Pending pods and reads node_exporter metrics from Prometheus.
2. `placement.py` rejects unschedulable, unready, tainted, mismatched or full nodes.
3. `ml_service.py` predicts `predicted_cpu_5m` and computes the suitability score.
4. `scheduler.py` binds the pod and appends a decision record to `scheduling_logs.jsonl`.
5. `rag_engine.py` indexes those decisions plus the docs in this folder into ChromaDB.
6. `dashboard.py` shows the audit trail and answers questions with Gemini or local Qwen.

KubeSopt is a standalone scheduler process, not a kube-scheduler plugin. It does
not implement preemption, gang scheduling, or priority-based eviction.
