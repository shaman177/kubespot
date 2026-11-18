# OOMKilled and CrashLoopBackOff

OOMKilled (exit code 137) means a container exceeded its memory limit defined in
`spec.containers[].resources.limits.memory`. The kernel terminated the process.
Fix it by raising the memory limit, reducing heap usage, or fixing a memory leak.

CrashLoopBackOff means a container starts, exits, and Kubernetes restarts it with
an exponential back-off. Investigate with:

```bash
kubectl logs <pod> --previous
kubectl describe pod <pod>
```

Common causes are a failing startup command, missing environment variables,
unreachable dependencies, failed liveness probes, or a bad image tag.

KubeSopt schedules on predicted CPU load; it does not resize containers and does
not prevent OOMKilled. Resource requests are used only for placement filtering.
