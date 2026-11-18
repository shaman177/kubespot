$ErrorActionPreference = "Stop"
$Cluster = if ($env:KUBESOPT_CLUSTER) { $env:KUBESOPT_CLUSTER } else { "kubesopt-cluster" }
$Python = if (Test-Path "venv\Scripts\python.exe") { "venv\Scripts\python.exe" } else { "python" }
$PrometheusService = "prometheus-kube-prometheus-prometheus"

foreach ($tool in @("docker", "kind", "kubectl")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool is required but was not found on PATH."
    }
}

if (-not (Test-Path "kubesopt_model.joblib") -or -not (Test-Path "model_meta.json")) {
    Write-Host "Training the model first..."
    & $Python train-model.py
}

$clusters = kind get clusters
if ($clusters -notcontains $Cluster) {
    Write-Host "Creating kind cluster '$Cluster'..."
    kind create cluster --name $Cluster --config kind-config.yaml
} else {
    Write-Host "kind cluster '$Cluster' already exists."
    kubectl config use-context "kind-$Cluster" | Out-Null
}

Write-Host "Building images..."
docker build -f Dockerfile.ml -t kubesopt-ml:dev .
docker build -f Dockerfile.scheduler -t kubesopt-scheduler:dev .
docker build -f Dockerfile.dashboard -t kubesopt-dashboard:dev .

Write-Host "Loading images into kind..."
kind load docker-image kubesopt-ml:dev --name $Cluster
kind load docker-image kubesopt-scheduler:dev --name $Cluster

# Reuse an existing kube-prometheus-stack instead of deploying a second
# node-exporter that would fight over hostPort 9100.
$PrometheusUrl = $env:KUBESOPT_PROMETHEUS_URL
if (-not $PrometheusUrl) {
    $rows = kubectl get svc -A --no-headers -o custom-columns="NS:.metadata.namespace,NAME:.metadata.name" 2>$null
    $match = $rows | Where-Object { ($_ -split "\s+")[1] -eq $PrometheusService } | Select-Object -First 1
    if ($match) {
        $namespace = ($match -split "\s+")[0]
        $PrometheusUrl = "http://$PrometheusService.$namespace.svc.cluster.local:9090/api/v1/query"
        Write-Host "Reusing existing Prometheus in namespace '$namespace'."
    }
}

Write-Host "Applying manifests..."
if ($PrometheusUrl) {
    Get-ChildItem deploy\*.yaml | Where-Object { $_.Name -ne "30-prometheus.yaml" } |
        ForEach-Object { kubectl apply -f $_.FullName }
} else {
    kubectl apply -f deploy/
    $PrometheusUrl = "http://prometheus:9090/api/v1/query"
}

kubectl -n kubesopt set env deployment/kubesopt-scheduler "KUBESOPT_PROMETHEUS_URL=$PrometheusUrl" | Out-Null

kubectl -n kubesopt rollout status deployment/kubesopt-ml --timeout=180s
kubectl -n kubesopt rollout status deployment/kubesopt-scheduler --timeout=180s
if (-not $PrometheusUrl.StartsWith("http://prometheus-kube-prometheus-prometheus")) {
    kubectl -n kubesopt rollout status deployment/prometheus --timeout=180s
}

Write-Host "Starting port-forwards (Prometheus :9090, ML :8000)..."
$promNamespace = if ($PrometheusUrl -match "prometheus-kube-prometheus-prometheus\.([^.]+)\.svc") { $Matches[1] } else { "kubesopt" }
$promServiceName = if ($PrometheusUrl -match "prometheus-kube-prometheus") { $PrometheusService } else { "prometheus" }
Start-Process kubectl -ArgumentList "-n", $promNamespace, "port-forward", "svc/$promServiceName", "9090:9090" -WindowStyle Hidden
Start-Process kubectl -ArgumentList "-n", "kubesopt", "port-forward", "svc/kubesopt-ml", "8000:8000" -WindowStyle Hidden

Write-Host ""
Write-Host "KubeSopt is ready. Prometheus URL: $PrometheusUrl"
Write-Host "Deploy a workload:  kubectl apply -f ml-deployment.yaml"
Write-Host "Open the dashboard:  venv\Scripts\streamlit.exe run dashboard.py"
Write-Host "Fetch cluster logs:  .\scripts\fetch_logs.ps1"
Write-Host "Verify a pod:        venv\Scripts\python.exe scripts\smoke_test.py"
