$ErrorActionPreference = "Stop"
$Namespace = "kubesopt"
$Remote = "/var/log/kubesopt/scheduling_logs.jsonl"
$Output = "scheduling_logs.jsonl"

$content = kubectl -n $Namespace exec deployment/kubesopt-scheduler -- cat $Remote
if ($LASTEXITCODE -ne 0 -or -not $content) {
    Write-Host "No decisions logged yet."
    exit 0
}

$lines = @($content) -split "`r?`n" | Where-Object { $_.Trim() -ne "" }
$target = Join-Path (Get-Location).Path $Output
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($target, ($lines -join "`n") + "`n", $utf8NoBom)

Write-Host "Wrote $($lines.Count) decisions to $Output"
