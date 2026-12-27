<#
.SYNOPSIS
  Single command interface for KubeSpot: doctor, up, down, demo, test, e2e, reset.

.EXAMPLE
  .\run.ps1 doctor
  .\run.ps1 up
  .\run.ps1 up -Warm
  .\run.ps1 down
  .\run.ps1 demo
  .\run.ps1 test
  .\run.ps1 e2e
  .\run.ps1 reset
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("doctor", "up", "down", "demo", "test", "e2e", "reset")]
    [string]$Command = "up",
    [switch]$Warm,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

$Python = if (Test-Path (Join-Path $Root "venv\Scripts\python.exe")) { Join-Path $Root "venv\Scripts\python.exe" } else { "python" }
$Cluster = if ($env:KUBESPOT_CLUSTER_NAME) { $env:KUBESPOT_CLUSTER_NAME } else { "kubespot-cluster" }
$RunDir = Join-Path $Root ".run"
$Namespace = "kubespot"
$PromService = "prometheus-kube-prometheus-prometheus"
$Ports = [ordered]@{ prometheus = 9090; ml = 8000; backend = 8080; controller = 8090; frontend = 5173 }

if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir | Out-Null }

function Invoke-Native {
    param([string[]]$Cmd)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Cmd[0] $Cmd[1..($Cmd.Count - 1)] 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Test-PortFree([int]$Port) {
    $null -eq (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Save-Pid([string]$Name, [int]$ProcId) {
    Set-Content -Path (Join-Path $RunDir "$Name.pid") -Value $ProcId
}

function Wait-Http([string]$Url, [int]$TimeoutSeconds = 60) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return $true }
        } catch { Start-Sleep -Milliseconds 800 }
    }
    return $false
}

function Run-Doctor {
    $failed = $false
    Write-Host "KubeSpot Doctor" -ForegroundColor Cyan

    $tools = @(
        @{ name = "docker";  fix = "Install Docker Desktop and add to PATH" },
        @{ name = "kind";    fix = "winget install Kubernetes.kind  (or choco install kind)" },
        @{ name = "kubectl"; fix = "winget install Kubernetes.kubectl" },
        @{ name = "python";  fix = "Install Python 3.12+ from python.org" },
        @{ name = "node";    fix = "Install Node.js 20+ from nodejs.org" },
        @{ name = "npm";     fix = "Install Node.js 20+ (includes npm)" }
    )
    foreach ($t in $tools) {
        $found = Get-Command $t.name -ErrorAction SilentlyContinue
        if ($found) {
            Write-Host ("  [OK]   {0,-10} {1}" -f $t.name, $found.Source) -ForegroundColor Green
        } else {
            Write-Host ("  [FAIL] {0,-10} MISSING -> {1}" -f $t.name, $t.fix) -ForegroundColor Red
            $failed = $true
        }
    }

    if (Get-Command docker -ErrorAction SilentlyContinue) {
        if (Invoke-Native @("docker", "info", "--format", "{{.ServerVersion}}")) {
            Write-Host "  [OK]   dockerd    daemon is running" -ForegroundColor Green
        } else {
            Write-Host "  [FAIL] dockerd    daemon not running -> Start Docker Desktop" -ForegroundColor Red
            $failed = $true
        }
    }

    foreach ($kv in $Ports.GetEnumerator()) {
        if (Test-PortFree $kv.Value) {
            Write-Host ("  [OK]   port {0,-5} ({1}) is free" -f $kv.Value, $kv.Key) -ForegroundColor Green
        } else {
            Write-Host ("  [WARN] port {0,-5} ({1}) is in use (stop existing listener or run '.\run.ps1 down')" -f $kv.Value, $kv.Key) -ForegroundColor Yellow
        }
    }

    if (Test-PortFree 5432) {
        Write-Host "  [OK]   port 5432  (postgres host) is free" -ForegroundColor Green
    } else {
        Write-Host "  [WARN] port 5432  (postgres host) is in use -> Compose test profile uses port 5433" -ForegroundColor Yellow
    }

    if (-not (Test-Path (Join-Path $Root "venv\Scripts\python.exe"))) {
        Write-Host "  [WARN] venv       not found -> run 'python -m venv venv && venv\Scripts\pip install -r requirements-dev.txt'" -ForegroundColor Yellow
    } else {
        Write-Host "  [OK]   venv       present" -ForegroundColor Green
    }

    if ($failed) { return 1 }
    return 0
}

function Stop-LocalProcesses {
    $stopped = 0
    Get-ChildItem $RunDir -Filter "*.pid" -ErrorAction SilentlyContinue | ForEach-Object {
        $procId = 0
        if ([int]::TryParse((Get-Content $_.FullName -Raw), [ref]$procId) -and $procId -gt 0) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            if ($?) { $stopped++ }
        }
        Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
    }
    foreach ($port in $Ports.Values) {
        Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)" -ErrorAction SilentlyContinue
            if ($owner -and $owner.CommandLine -match "port-forward|vite|uvicorn|controller") {
                Stop-Process -Id $owner.ProcessId -Force -ErrorAction SilentlyContinue
                $stopped++
            }
        }
    }
    Write-Host "Stopped $stopped local process(es)." -ForegroundColor Yellow
}

function Run-Down {
    Stop-LocalProcesses
    if (Get-Command kind -ErrorAction SilentlyContinue) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $clusters = kind get clusters 2>$null
        $ErrorActionPreference = $prev
        if ($clusters -contains $Cluster) {
            Write-Host "Deleting kind cluster '$Cluster'..."
            kind delete cluster --name $Cluster
        }
    }
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        docker compose -f (Join-Path $Root "docker-compose.yml") down --remove-orphans 2>$null | Out-Null
        $ErrorActionPreference = $prev
    }
    Write-Host "KubeSpot stack torn down." -ForegroundColor Green
}

function Ensure-DockerRunning {
    if (Invoke-Native @("docker", "info", "--format", "{{.ServerVersion}}")) { return }
    $dockerExe = @(
        "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Docker\Docker Desktop.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $dockerExe) { throw "Docker daemon is not running and Docker Desktop executable was not found." }
    Write-Host "Starting Docker Desktop..."
    Start-Process $dockerExe | Out-Null
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Invoke-Native @("docker", "info", "--format", "{{.ServerVersion}}")) { return }
    }
    throw "Docker daemon did not become ready within 120s."
}

function Run-Up {
    if ((Run-Doctor) -ne 0) {
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "Missing required tools; see doctor output." }
        Ensure-DockerRunning
    }

    if (-not (Test-Path (Join-Path $Root "venv\Scripts\python.exe"))) {
        Write-Host "Creating venv and installing requirements..."
        python -m venv venv
        & (Join-Path $Root "venv\Scripts\python.exe") -m pip install -r requirements-dev.txt
    }
    if (-not (Test-Path (Join-Path $Root "frontend\node_modules"))) {
        Write-Host "Installing frontend dependencies..."
        Push-Location frontend
        try { npm install } finally { Pop-Location }
    }
    if (-not (Test-Path (Join-Path $Root "kubesopt_model.joblib")) -or -not (Test-Path (Join-Path $Root "kubespot_mem_model.joblib"))) {
        Write-Host "Training bootstrap CPU+Memory models..."
        $env:PYTHONPATH = ".;shared"
        & $Python -c "from services.ml.forecaster import train_models; train_models()"
    }

    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $clusters = kind get clusters 2>$null
    $ErrorActionPreference = $prev
    if ($clusters -notcontains $Cluster) {
        Write-Host "Creating 4-node kind cluster '$Cluster' (1 control-plane + 3 workers)..."
        kind create cluster --name $Cluster --config kind-config.yaml --image kindest/node:v1.36.4 --wait 180s
        if ($LASTEXITCODE -ne 0) { throw "kind create cluster failed" }
    } else {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $stoppedContainers = docker ps -a --filter "name=$Cluster-" --filter "status=exited" --format "{{.Names}}" 2>$null
        if ($stoppedContainers) {
            Write-Host "Starting stopped kind node containers..."
            $stoppedContainers | ForEach-Object { docker start $_ | Out-Null }
        }
        kind export kubeconfig --name $Cluster 2>$null | Out-Null
        kubectl config use-context "kind-$Cluster" 2>$null | Out-Null
        $kDeadline = (Get-Date).AddSeconds(60)
        while ((Get-Date) -lt $kDeadline) {
            kubectl --context "kind-$Cluster" get nodes 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { break }
            Start-Sleep -Seconds 2
        }
        $ErrorActionPreference = $prev
    }

    Write-Host "Building container images (ml, backend, controller)..."
    docker build -f services/ml/Dockerfile -t kubespot-ml:dev .
    if ($LASTEXITCODE -ne 0) { throw "docker build ml failed" }
    docker build -f backend/Dockerfile -t kubespot-backend:dev .
    if ($LASTEXITCODE -ne 0) { throw "docker build backend failed" }
    docker build -f controller/Dockerfile -t kubespot-controller:dev .
    if ($LASTEXITCODE -ne 0) { throw "docker build controller failed" }

    Write-Host "Loading images into kind..."
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    kubectl config use-context "kind-$Cluster" 2>$null | Out-Null
    $workerNodes = ((kubectl --context "kind-$Cluster" get nodes -l "!node-role.kubernetes.io/control-plane" -o jsonpath="{.items[*].metadata.name}" 2>$null) -split "\s+") | Where-Object { $_ }
    $ErrorActionPreference = $prev
    $nodeArgs = if ($workerNodes.Count -gt 0) { @("--nodes", ($workerNodes -join ",")) } else { @() }
    kind load docker-image kubespot-ml:dev --name $Cluster @nodeArgs
    if ($LASTEXITCODE -ne 0) { throw "kind load ml failed" }
    kind load docker-image kubespot-backend:dev --name $Cluster @nodeArgs
    if ($LASTEXITCODE -ne 0) { throw "kind load backend failed" }
    kind load docker-image kubespot-controller:dev --name $Cluster @nodeArgs
    if ($LASTEXITCODE -ne 0) { throw "kind load controller failed" }

    # Apply namespace and secrets first
    kubectl apply -f deploy/00-namespace.yaml
    if (Test-Path (Join-Path $Root ".env")) {
        $geminiLine = Get-Content (Join-Path $Root ".env") | Where-Object { $_ -match '^GEMINI_API_KEY=(.+)$' } | Select-Object -First 1
        if ($geminiLine) {
            $keyVal = $geminiLine.Split("=", 2)[1].Trim()
            if ($keyVal) {
                kubectl -n $Namespace create secret generic kubespot-secrets --from-literal="GEMINI_API_KEY=$keyVal" --dry-run=client -o yaml | kubectl apply -f - | Out-Null
            }
        }
    }

    # Detect existing kube-prometheus-stack or deploy bundled prometheus
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $rows = kubectl get svc -A --no-headers -o custom-columns="NS:.metadata.namespace,NAME:.metadata.name" 2>$null
    $ErrorActionPreference = $prev
    $match = $rows | Where-Object { ($_ -split "\s+")[1] -eq $PromService } | Select-Object -First 1
    $promUrl = "http://prometheus:9090/api/v1/query"
    $promNs = $Namespace
    $promSvc = "prometheus"
    if ($match) {
        $promNs = ($match -split "\s+")[0]
        $promSvc = $PromService
        $promUrl = "http://$PromService.$promNs.svc.cluster.local:9090/api/v1/query"
        Get-ChildItem deploy\*.yaml | Where-Object { $_.Name -ne "30-prometheus.yaml" } | ForEach-Object { kubectl apply -f $_.FullName }
    } else {
        kubectl apply -f deploy/
    }

    kubectl -n $Namespace set env deployment/kubespot-backend "KUBESPOT_PROMETHEUS_URL=$promUrl" | Out-Null
    kubectl -n $Namespace set env deployment/kubespot-controller "KUBESPOT_PROMETHEUS_URL=$promUrl" | Out-Null
    kubectl -n $Namespace rollout restart deployment/kubespot-ml deployment/kubespot-backend deployment/kubespot-controller | Out-Null

    Write-Host "Waiting for in-cluster deployments..."
    foreach ($dep in @("postgres", $(if ($promSvc -eq "prometheus") { "prometheus" }), "kubespot-ml", "kubespot-backend", "kubespot-controller") | Where-Object { $_ }) {
        kubectl -n $Namespace rollout status "deployment/$dep" --timeout=300s
        if ($LASTEXITCODE -ne 0) { throw "Deployment $dep failed rollout" }
    }

    if (Test-PortFree $Ports.prometheus) {
        $pf = Start-Process kubectl -ArgumentList "-n", $promNs, "port-forward", "svc/$promSvc", "$($Ports.prometheus):9090" -WindowStyle Hidden -PassThru
        Save-Pid "pf-prometheus" $pf.Id
    }
    if (Test-PortFree $Ports.ml) {
        $pf = Start-Process kubectl -ArgumentList "-n", $Namespace, "port-forward", "svc/kubespot-ml", "$($Ports.ml):8000" -WindowStyle Hidden -PassThru
        Save-Pid "pf-ml" $pf.Id
    }
    if (Test-PortFree $Ports.backend) {
        $pf = Start-Process kubectl -ArgumentList "-n", $Namespace, "port-forward", "svc/kubespot-backend", "$($Ports.backend):8080" -WindowStyle Hidden -PassThru
        Save-Pid "pf-backend" $pf.Id
    }
    if (Test-PortFree $Ports.controller) {
        $pf = Start-Process kubectl -ArgumentList "-n", $Namespace, "port-forward", "svc/kubespot-controller", "$($Ports.controller):8090" -WindowStyle Hidden -PassThru
        Save-Pid "pf-controller" $pf.Id
    }
    if (Test-PortFree $Ports.frontend) {
        $fe = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "cd /d `"$Root\frontend`" && npm run dev -- --host 127.0.0.1 --port $($Ports.frontend)" `
            -WindowStyle Hidden -RedirectStandardOutput (Join-Path $RunDir "frontend.log") -RedirectStandardError (Join-Path $RunDir "frontend.err.log") -PassThru
        Save-Pid "frontend" $fe.Id
    }

    $checks = @(
        @{ Service = "Prometheus"; Url = "http://localhost:$($Ports.prometheus)/-/healthy" },
        @{ Service = "ML Service"; Url = "http://localhost:$($Ports.ml)/healthz" },
        @{ Service = "Backend";    Url = "http://localhost:$($Ports.backend)/readyz" },
        @{ Service = "Controller"; Url = "http://localhost:$($Ports.controller)/healthz" },
        @{ Service = "Frontend";   Url = "http://localhost:$($Ports.frontend)/" }
    )
    $table = foreach ($c in $checks) {
        $ok = Wait-Http $c.Url 60
        [pscustomobject]@{ Service = $c.Service; Url = $c.Url; Status = $(if ($ok) { "UP" } else { "TIMEOUT" }) }
    }
    $table | Format-Table -AutoSize | Out-String | Write-Host

    if ($Warm) {
        Write-Host "Warming accuracy loop to 30+ real checks..." -ForegroundColor Cyan
        $deadline = (Get-Date).AddMinutes(16)
        while ((Get-Date) -lt $deadline) {
            try {
                $eval = Invoke-RestMethod -Uri "http://localhost:$($Ports.backend)/api/v1/evaluation" -TimeoutSec 5
                $count = [int]$eval.summary.total_checks
                Write-Host ("  checks: {0}/30" -f $count)
                if ($count -ge 30) { break }
            } catch {}
            Start-Sleep -Seconds 20
        }
    }

    if ($Open) { Start-Process "http://localhost:$($Ports.frontend)" }
}

switch ($Command) {
    "doctor" { exit (Run-Doctor) }
    "up"     { Run-Up }
    "down"   { Run-Down }
    "test"   {
        & (Join-Path $Root "scripts\check.ps1")
        exit $LASTEXITCODE
    }
    "demo"   {
        Write-Host "Running KubeSpot 4-step demo scenario..." -ForegroundColor Cyan
        $base = "http://localhost:$($Ports.backend)"
        $st = Invoke-RestMethod -Method Post -Uri "$base/api/v1/demo/run"
        $lastStep = -1
        $deadline = (Get-Date).AddMinutes(3)
        while ((Get-Date) -lt $deadline) {
            $st = Invoke-RestMethod -Method Get -Uri "$base/api/v1/demo/status" -TimeoutSec 5
            if ($st.step -ne $lastStep -or $st.status -in @("completed", "failed")) {
                Write-Host ("  [{0}] {1}" -f $st.status, $st.message)
                $lastStep = $st.step
            }
            if ($st.status -eq "completed") { break }
            if ($st.status -eq "failed") { throw "Demo failed: $($st.error)" }
            Start-Sleep -Seconds 2
        }
        $st | ConvertTo-Json -Depth 5
    }
    "reset"  {
        Write-Host "Resetting KubeSpot demo workloads..." -ForegroundColor Yellow
        Invoke-RestMethod -Method Post -Uri "http://localhost:$($Ports.backend)/api/v1/demo/reset" | ConvertTo-Json -Depth 5
    }
    "e2e"    {
        Write-Host "Running KubeSpot E2E checks..." -ForegroundColor Cyan
        & $Python -m pytest -m e2e -v
        exit $LASTEXITCODE
    }
}
