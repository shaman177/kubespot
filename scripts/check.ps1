$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = if (Test-Path "venv\Scripts\python.exe") { "venv\Scripts\python.exe" } else { "python" }

Write-Host "==> Running ruff lint..." -ForegroundColor Cyan
& $Python -m ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> Running pytest..." -ForegroundColor Cyan
& $Python -m pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (Test-Path "frontend\package.json") {
    Write-Host "==> Checking frontend (tsc, eslint, vitest)..." -ForegroundColor Cyan
    Push-Location frontend
    try {
        npm run lint
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run typecheck
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm test -- --run
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
}

if ((Test-Path "scheduler-go\go.mod") -and (Get-Command go -ErrorAction SilentlyContinue)) {
    Write-Host "==> Checking Go scheduler & reclaimer..." -ForegroundColor Cyan
    Push-Location scheduler-go
    try {
        go vet ./...
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        go test ./...
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
}

Write-Host "All checks passed." -ForegroundColor Green
