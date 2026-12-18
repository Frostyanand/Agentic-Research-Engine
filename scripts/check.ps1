. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $script:VenvPy)) { Write-Host "[FAIL] venv missing - run SETUP.bat"; exit 1 }
& $script:VenvPy -m research_engine.cli doctor
$rc = $LASTEXITCODE
$h = Get-Health
if ($h -and $h.ok) { Write-Host "[OK] service running on :$($script:Port) (v$($h.version))" } else { Write-Host "[--] service not running (on_demand: START.bat or Core ensure wakes it)" }
exit $rc
