# Kubernetes Pending state troubleshooting

A pod stays in `Pending` when no node satisfies its requirements. Common causes:

- The pod requests more CPU or memory than any node has allocatable.
- Every candidate node has an untolerated `NoSchedule` taint, such as the
  control-plane taint.
- `nodeSelector` or required node affinity matches no node labels.
- The scheduler named in `spec.schedulerName` is not running.
- A PersistentVolumeClaim is unbound because no matching PersistentVolume exists.
- Port conflicts on `hostPort` prevent placement.

Useful commands:

```bash
kubectl describe pod <pod> -n <namespace>
kubectl get events -n <namespace> --sort-by=.lastTimestamp
kubectl describe node <node>
```

KubeSopt records why each node was rejected in the `filtered_out` field of
`scheduling_logs.jsonl`, which is also indexed for the RAG assistant.
