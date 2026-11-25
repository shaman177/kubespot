# Three-minute demo script

## Before the demo

```bash
python train-model.py
uvicorn ml_service:app --port 8000
python scheduler.py
streamlit run dashboard.py
```

Have the dashboard open on the **Live Monitor** tab first (health grid, live
nodes/pods), then the audit trail and the RAG panel.

## 1. Show the problem (20s)

Open `ml-deployment.yaml` and point out:

- `schedulerName: kubesopt-scheduler` — the pod opts in.
- Resource requests are present, so KubeSopt filters on capacity.
- The default scheduler is not involved.

## 2. Deploy the workload (30s)

```bash
kubectl apply -f ml-deployment.yaml
kubectl get pods -o wide -w
```

Narrate the scheduler console: candidate nodes, CPU now and predicted CPU in five
minutes, free RAM, pod count, and the final score.

## 3. Show the audit trail (40s)

In the dashboard:

- Decision count and observed nodes.
- Last decisions table with predicted CPU and score.
- Candidate comparison table for the selected decision (winner marked ✓).
- Expand "Why were other nodes rejected?" and read a rejection reason.
- Mention tie-breaking when both kind workers report identical metrics.

## 4. Ask the assistant (40s)

Ask: "Why was the last pod placed on its selected node?"

Show the engine label and the cited numbers. Then ask an out-of-scope question
(for example "Who won the cricket match?") and show the guardrail refusal.

## 5. Prove it is not just current CPU (30s)

Explain the formula:

```
(100 - predicted_cpu_5m) + ram_avail_mb / 120 - pod_count * 0.5
```

Point out that a node with low current CPU but a rising slope can lose to a node
with higher current CPU and a falling slope.

## 6. Close the loop (20s)

Run:

```bash
python accuracy_tracker.py --min-age 300
```

Show predicted vs actual and the dashboard MAE. State clearly that the shipped
model is trained on synthetic data; this loop measures real accuracy.

## Likely questions

- **Is this a kube-scheduler plugin?** No, it is a standalone scheduler process.
- **What happens if Prometheus is down?** Defaults are used; the log shows them.
- **What happens if the ML service is down?** The same formula uses current CPU.
- **Does it respect requests and taints?** Yes, those are filters before scoring.
- **Does it support preemption?** No.
