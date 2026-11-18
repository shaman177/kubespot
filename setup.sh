#!/usr/bin/env bash
set -euo pipefail

CLUSTER="${KUBESOPT_CLUSTER:-kubesopt-cluster}"
PYTHON="${PYTHON:-python}"
PROMETHEUS_SERVICE="prometheus-kube-prometheus-prometheus"

for tool in docker kind kubectl; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool is required"; exit 1; }
done

if [[ ! -f kubesopt_model.joblib || ! -f model_meta.json ]]; then
  echo "Training the model first..."
  "$PYTHON" train-model.py
fi

if ! kind get clusters | grep -qx "$CLUSTER"; then
  echo "Creating kind cluster '$CLUSTER'..."
  kind create cluster --name "$CLUSTER" --config kind-config.yaml
else
  kubectl config use-context "kind-$CLUSTER" >/dev/null
fi

docker build -f Dockerfile.ml -t kubesopt-ml:dev .
docker build -f Dockerfile.scheduler -t kubesopt-scheduler:dev .
docker build -f Dockerfile.dashboard -t kubesopt-dashboard:dev .

kind load docker-image kubesopt-ml:dev --name "$CLUSTER"
kind load docker-image kubesopt-scheduler:dev --name "$CLUSTER"

# Reuse an existing kube-prometheus-stack instead of deploying a second
# node-exporter that would fight over hostPort 9100.
PROM_URL="${KUBESOPT_PROMETHEUS_URL:-}"
if [[ -z "$PROM_URL" ]]; then
  found="$(kubectl get svc -A --no-headers -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name' \
    | awk -v name="$PROMETHEUS_SERVICE" '$2 == name { print $1; exit }')"
  if [[ -n "$found" ]]; then
    PROM_URL="http://$PROMETHEUS_SERVICE.$found.svc.cluster.local:9090/api/v1/query"
    echo "Reusing existing Prometheus in namespace '$found'."
  fi
fi

if [[ -n "$PROM_URL" ]]; then
  for manifest in deploy/*.yaml; do
    [[ "$manifest" == *30-prometheus.yaml ]] && continue
    kubectl apply -f "$manifest"
  done
else
  kubectl apply -f deploy/
  PROM_URL="http://prometheus:9090/api/v1/query"
fi

kubectl -n kubesopt set env deployment/kubesopt-scheduler "KUBESOPT_PROMETHEUS_URL=$PROM_URL" >/dev/null

kubectl -n kubesopt rollout status deployment/kubesopt-ml --timeout=180s
kubectl -n kubesopt rollout status deployment/kubesopt-scheduler --timeout=180s
if [[ "$PROM_URL" != *prometheus-kube-prometheus-prometheus* ]]; then
  kubectl -n kubesopt rollout status deployment/prometheus --timeout=180s
fi

echo "Start port-forwards in separate shells:"
echo "  kubectl port-forward svc/$PROMETHEUS_SERVICE 9090:9090"
echo "  kubectl -n kubesopt port-forward svc/kubesopt-ml 8000:8000"
echo "Then: kubectl apply -f ml-deployment.yaml && streamlit run dashboard.py"
