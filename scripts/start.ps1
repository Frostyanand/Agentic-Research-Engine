. "$PSScriptRoot\common.ps1"
$h = Get-Health
if ($h -and $h.ok) { Write-Host "research-engine already running (v$($h.version))"; exit 0 }
if (-not (Test-Path $script:VenvPy)) { Write-Host "Not set up. Run SETUP.bat first."; exit 1 }
$logDir = Join-Path $script:ModuleDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'research-engine.log'
$p = Start-Process -FilePath $script:VenvPy -ArgumentList @('-m', 'research_engine.cli', 'serve') -WorkingDirectory $script:ModuleDir `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput $log -RedirectStandardError (Join-Path $logDir 'research-engine.err.log')
Set-Content -Path (Join-Path $logDir 'research-engine.pid') -Value $p.Id
Set-Content -Path (Join-Path $logDir 'research_engine.port') -Value $script:Port
for ($i = 0; $i -lt 80; $i++) {
    Start-Sleep -Milliseconds 500
    $h = Get-Health
    if ($h -and $h.ok) { Write-Host "research-engine up on http://127.0.0.1:$($script:Port) (pid $($p.Id))"; exit 0 }
    if ($p.HasExited) { break }
}
Write-Host "research-engine failed to start; see $log"
exit 1
