. "$PSScriptRoot\common.ps1"
$pidFile = Join-Path $script:ModuleDir 'logs\research-engine.pid'
if (Get-Health) {
    try { Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$($script:Port)/v1/admin/shutdown" -TimeoutSec 5 | Out-Null } catch { }
    for ($i = 0; $i -lt 20; $i++) { Start-Sleep -Milliseconds 500; if (-not (Get-Health)) { break } }
}
if ((Get-Health) -and (Test-Path $pidFile)) { $pid2 = [int](Get-Content $pidFile -Raw); taskkill /PID $pid2 /T /F | Out-Null }
if (-not (Get-Health)) { Write-Host "research-engine stopped"; Remove-Item $pidFile -ErrorAction SilentlyContinue; exit 0 }
Write-Host "research-engine still answering on $($script:Port)"; exit 1
