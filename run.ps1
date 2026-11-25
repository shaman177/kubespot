<#
.SYNOPSIS
  One file to bring the whole KubeSopt project live.

.DESCRIPTION
  Starts everything that is not already running:
    - Docker + kind cluster + ML service + scheduler + Prometheus (via setup.ps1)
    - port-forwards for Prometheus (:9090) and the ML service (:8000)
    - Node Lab service (:8100)
    - Streamlit dashboard (:8501)
  and prints a status table with every URL.

.EXAMPLE
  .\run.ps1              # start whatever is not running yet
  .\run.ps1 -Terminal    # also open the live monitoring terminal window
  .\run.ps1 -Setup       # force a rebuild/redeploy of the cluster first
  .\run.ps1 -Open        # open the dashboard in the browser when ready
  .\run.ps1 -Stop        # stop everything this script started
#>
[CmdletBinding()]
param(
    [switch]$Setup,
    [switch]$Stop,
    [switch]$Terminal,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

$Python = if (Test-Path (Join-Path $Root "venv\Scripts\python.exe")) { "venv\Scripts\python.exe" } else { "python" }
$Streamlit = if (Test-Path (Join-Path $Root "venv\Scripts\streamlit.exe")) { "venv\Scripts\streamlit.exe" } else { "streamlit" }
$RunDir = Join-Path $Root ".run"
$Cluster = if ($env:KUBESOPT_CLUSTER) { $env:KUBESOPT_CLUSTER } else { "kubesopt-cluster" }
$PrometheusService = "prometheus-kube-prometheus-prometheus"
$Ports = [ordered]@{ prometheus = 9090; ml = 8000; lab = 8100; dashboard = 8501 }

if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir | Out-Null }

# --------------------------------------------------------------------- helpers
function Test-Listening([int]$Port) {
    $null -ne (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Start-Background {
    param([string]$Name, [string]$FilePath, [string[]]$ArgumentList)
    $proc = Start-Process -FilePath $FilePath -ArgumentList $ArgumentList `
        -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $RunDir "$Name.log") `
        -RedirectStandardError (Join-Path $RunDir "$Name.err.log") `
        -PassThru
    Set-Content -Path (Join-Path $RunDir "$Name.pid") -Value $proc.Id
    return $proc.Id
}

function Wait-Http {
    param([string]$Url, [int]$TimeoutSeconds = 45)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) { return $true }
        } catch { Start-Sleep -Milliseconds 700 }
    }
    return $false
}

function Save-Pid([string]$Name, [int]$ProcId) {
    Set-Content -Path (Join-Path $RunDir "$Name.pid") -Value $ProcId
}

function Stop-Everything {
    $stopped = 0
    Get-ChildItem $RunDir -Filter "*.pid" -ErrorAction SilentlyContinue | ForEach-Object {
        $procId = 0
        if ([int]::TryParse((Get-Content $_.FullName -Raw), [ref]$procId) -and $procId -gt 0) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            if ($?) { $stopped++ }
        }
        Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
    }
    # Fallback: listeners on our ports whose command line is unmistakably ours.
    foreach ($port in $Ports.Values) {
        Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)" -ErrorAction SilentlyContinue
            if ($owner -and $owner.CommandLine -match "node_service|streamlit|dashboard\.py|ml_service|port-forward") {
                Stop-Process -Id $owner.ProcessId -Force -ErrorAction SilentlyContinue
                $stopped++
            }
        }
    }
    Write-Host "stopped $stopped process(es); logs kept in .run/" -ForegroundColor Yellow
}

if ($Stop) { Stop-Everything; exit 0 }

# ------------------------------------------------------------------- stop hint
Write-Host "KubeSopt run" -ForegroundColor Cyan

# --------------------------------------------------------------- python + model
if (-not (Test-Path (Join-Path $Root "venv\Scripts\python.exe"))) {
    Write-Host "creating venv and installing requirements..."
    python -m venv venv
    & "venv\Scripts\python.exe" -m pip install -r requirements.txt
}
if (-not (Test-Path (Join-Path $Root "kubesopt_model.joblib"))) {
    Write-Host "training the model..."
    & $Python train-model.py | Out-Null
}

# Native commands write to stderr; with ErrorActionPreference=Stop that becomes
# a terminating error in Windows PowerShell, so downgrade while probing them.
function Invoke-Native {
    param([string[]]$CommandLine)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $CommandLine[0] $CommandLine[1..($CommandLine.Count - 1)] 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prev
    }
}

# ---------------------------------------------------------------------- docker
$dockerUp = $false
if (Get-Command docker -ErrorAction SilentlyContinue) {
    $dockerUp = Invoke-Native @("docker", "info", "--format", "{{.ServerVersion}}")
}
if (-not $dockerUp) {
    $dockerExe = @(
        "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Programs\DockerDesktop\Docker Desktop.exe",
        "$env:LOCALAPPDATA\Docker\Docker Desktop.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($dockerExe) {
        Write-Host "starting Docker Desktop..."
        Start-Process $dockerExe | Out-Null
        $deadline = (Get-Date).AddSeconds(120)
        while ((Get-Date) -lt $deadline -and -not $dockerUp) {
            Start-Sleep -Seconds 3
            $dockerUp = Invoke-Native @("docker", "info", "--format", "{{.ServerVersion}}")
        }
    }
}

# -------------------------------------------------------------------- cluster
$clusterOk = $false
if ($dockerUp -and (Get-Command kind -ErrorAction SilentlyContinue) -and (Get-Command kubectl -ErrorAction SilentlyContinue)) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $clusters = kind get clusters 2>$null
    $ErrorActionPreference = $prev
    if ($clusters -contains $Cluster) {
        kubectl config use-context "kind-$Cluster" | Out-Null
        $clusterOk = $true
    }
}
if ($Setup -or (-not $clusterOk -and $dockerUp)) {
    Write-Host "running setup.ps1 (build, load, deploy)..."
    & (Join-Path $Root "setup.ps1")
    $clusterOk = $true
    $dockerUp = $true
}
if (-not $clusterOk) {
    Write-Host "cluster services skipped (Docker/kind not ready). Local services still start." -ForegroundColor DarkYellow
}

# ------------------------------------------------------- port-forwards + local
if ($clusterOk) {
    if (-not (Test-Listening $Ports.prometheus)) {
        $prev = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $rows = kubectl get svc -A --no-headers -o custom-columns="NS:.metadata.namespace,NAME:.metadata.name" 2>$null
        $ErrorActionPreference = $prev
        $match = $rows | Where-Object { ($_ -split "\s+")[1] -eq $PrometheusService } | Select-Object -First 1
        if ($match) {
            $namespace = ($match -split "\s+")[0]
            $pf = Start-Process kubectl -ArgumentList "-n", $namespace, "port-forward", "svc/$PrometheusService", "9090:9090" -WindowStyle Hidden -PassThru
            Save-Pid "port-forward-prometheus" $pf.Id
        }
    }
    if (-not (Test-Listening $Ports.ml)) {
        $pf = Start-Process kubectl -ArgumentList "-n", "kubesopt", "port-forward", "svc/kubesopt-ml", "8000:8000" -WindowStyle Hidden -PassThru
        Save-Pid "port-forward-ml" $pf.Id
    }
}

if (-not (Test-Listening $Ports.lab)) {
    Write-Host "starting Node Lab (:$($Ports.lab))..."
    Start-Background "node_service" $Python @("-m", "uvicorn", "node_service:app", "--host", "127.0.0.1", "--port", "$($Ports.lab)") | Out-Null
}
if (-not (Test-Listening $Ports.dashboard)) {
    Write-Host "starting dashboard (:$($Ports.dashboard))..."
    Start-Background "dashboard" $Streamlit @("run", "dashboard.py", "--server.port", "$($Ports.dashboard)", "--server.headless", "true", "--browser.gatherUsageStats", "false") | Out-Null
}

# ----------------------------------------------------------------- health wait
$checks = @(
    @{ name = "Node Lab";    url = "http://localhost:$($Ports.lab)/health" },
    @{ name = "Dashboard";   url = "http://localhost:$($Ports.dashboard)/" }
)
if ($clusterOk) {
    $checks += @(
        @{ name = "ML service";  url = "http://localhost:$($Ports.ml)/health" },
        @{ name = "Prometheus";  url = "http://localhost:$($Ports.prometheus)/-/healthy" }
    )
}
$table = foreach ($check in $checks) {
    $up = Wait-Http $check.url 45
    [pscustomobject]@{ Service = $check.name; Url = $check.url; Status = $(if ($up) { "UP" } else { "TIMEOUT" }) }
}
$table | Format-Table -AutoSize | Out-String | Write-Host

Write-Host "dashboard:  http://localhost:$($Ports.dashboard)" -ForegroundColor Green
Write-Host "node lab:   http://localhost:$($Ports.lab)/state" -ForegroundColor Green
Write-Host "terminal:   $Python scripts\terminal.py" -ForegroundColor Green
Write-Host "stop all:   .\run.ps1 -Stop" -ForegroundColor Green

if ($Terminal) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Root'; & '$Python' scripts\terminal.py"
}
if ($Open) { Start-Process "http://localhost:$($Ports.dashboard)" }
