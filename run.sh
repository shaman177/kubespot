#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
CMD="${1:-up}"
shift || true

CLUSTER="${KUBESPOT_CLUSTER_NAME:-kubespot-cluster}"
NAMESPACE="kubespot"
RUN_DIR=".run"
mkdir -p "$RUN_DIR"

if [[ -x venv/bin/python ]]; then PYTHON="venv/bin/python"
elif [[ -x venv/Scripts/python.exe ]]; then PYTHON="venv/Scripts/python.exe"
else PYTHON="python3"; fi

doctor() {
  local fail=0
  echo "KubeSpot Doctor"
  for tool in docker kind kubectl python3 node npm; do
    if command -v "$tool" >/dev/null 2>&1; then
      printf "  [OK]   %-10s %s\n" "$tool" "$(command -v "$tool")"
    else
      printf "  [FAIL] %-10s MISSING\n" "$tool"
      fail=1
    fi
  done
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "  [OK]   dockerd    daemon is running"
  else
    echo "  [FAIL] dockerd    daemon not running"
    fail=1
  fi
  return "$fail"
}

case "$CMD" in
  doctor) doctor ;;
  test)   ./scripts/check.sh ;;
  down)
    for pidf in "$RUN_DIR"/*.pid; do
      [[ -e "$pidf" ]] || continue
      kill "$(cat "$pidf")" 2>/dev/null || true
      rm -f "$pidf"
    done
    kind delete cluster --name "$CLUSTER" 2>/dev/null || true
    docker compose down --remove-orphans 2>/dev/null || true
    echo "KubeSpot stack torn down."
    ;;
  up)
    doctor
    if ! kind get clusters | grep -qx "$CLUSTER"; then
      kind create cluster --name "$CLUSTER" --config kind-config.yaml --image kindest/node:v1.36.4 --wait 180s
    fi
    docker build -f services/ml/Dockerfile -t kubespot-ml:dev .
    docker build -f backend/Dockerfile -t kubespot-backend:dev .
    docker build -f controller/Dockerfile -t kubespot-controller:dev .
    kind load docker-image kubespot-ml:dev --name "$CLUSTER"
    kind load docker-image kubespot-backend:dev --name "$CLUSTER"
    kind load docker-image kubespot-controller:dev --name "$CLUSTER"
    kubectl apply -f deploy/
    kubectl -n "$NAMESPACE" rollout restart deployment/kubespot-ml deployment/kubespot-backend deployment/kubespot-controller
    for dep in postgres prometheus kubespot-ml kubespot-backend kubespot-controller; do
      kubectl -n "$NAMESPACE" rollout status "deployment/$dep" --timeout=300s
    done
    kubectl -n "$NAMESPACE" port-forward svc/prometheus 9090:9090 >/dev/null 2>&1 & echo $! >"$RUN_DIR/pf-prometheus.pid"
    kubectl -n "$NAMESPACE" port-forward svc/kubespot-ml 8000:8000 >/dev/null 2>&1 & echo $! >"$RUN_DIR/pf-ml.pid"
    kubectl -n "$NAMESPACE" port-forward svc/kubespot-backend 8080:8080 >/dev/null 2>&1 & echo $! >"$RUN_DIR/pf-backend.pid"
    kubectl -n "$NAMESPACE" port-forward svc/kubespot-controller 8090:8090 >/dev/null 2>&1 & echo $! >"$RUN_DIR/pf-controller.pid"
    (cd frontend && npm run dev -- --host 127.0.0.1 --port 5173 >"../$RUN_DIR/frontend.log" 2>&1) & echo $! >"$RUN_DIR/frontend.pid"
    echo "KubeSpot is UP: http://localhost:5173 (Backend :8080, ML :8000, Prom :9090)"
    ;;
  demo)
    curl -fsS -X POST http://localhost:8080/api/v1/demo/run >/dev/null
    for _ in $(seq 1 90); do
      st=$(curl -fsS http://localhost:8080/api/v1/demo/status)
      echo "$st"
      echo "$st" | grep -q '"status":"completed"' && break
      echo "$st" | grep -q '"status":"failed"' && exit 1
      sleep 2
    done
    ;;
  reset) curl -fsS -X POST http://localhost:8080/api/v1/demo/reset ;;
  e2e)   "$PYTHON" -m pytest -m e2e -v ;;
  *)     echo "Usage: $0 {doctor|up|down|demo|test|e2e|reset}" >&2; exit 2 ;;
esac
