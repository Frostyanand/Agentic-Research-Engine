# Shared environment for every research-engine script: portable uv, module-local venv/cache/browsers. No global installs.
param([switch]$RunTests, [Parameter(ValueFromRemainingArguments = $true)]$Rest)
$ErrorActionPreference = 'Stop'
$script:ModuleDir = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$fabric = Join-Path $script:ModuleDir '..\..'
$script:FabricRoot = $null
if ((Test-Path (Join-Path $fabric 'core')) -and (Test-Path (Join-Path $fabric 'modules'))) { $script:FabricRoot = (Resolve-Path $fabric).Path }

$script:Uv = $null
if ($env:RESEARCH_UV) { $script:Uv = $env:RESEARCH_UV }
elseif ($script:FabricRoot -and (Test-Path (Join-Path $script:FabricRoot 'core\toolchain\uv.exe'))) { $script:Uv = Join-Path $script:FabricRoot 'core\toolchain\uv.exe' }
else { $c = Get-Command uv -ErrorAction SilentlyContinue; if ($c) { $script:Uv = $c.Source } }
if (-not $script:Uv -or -not (Test-Path $script:Uv)) { throw "uv not found. Fabric mode uses core\toolchain\uv.exe; standalone: set RESEARCH_UV to a uv.exe path or put uv on PATH." }

if ($script:FabricRoot) { $script:Workspace = Join-Path $script:FabricRoot 'workspaces\research-engine' } else { $script:Workspace = Join-Path $script:ModuleDir 'workspace' }
if ($env:RESEARCH_WORKSPACE) { $script:Workspace = $env:RESEARCH_WORKSPACE }

$sharedPy = if ($script:FabricRoot) { Join-Path $script:FabricRoot 'core\toolchain\python' } else { $null }
if ($env:RESEARCH_PYTHON_DIR) { $env:UV_PYTHON_INSTALL_DIR = $env:RESEARCH_PYTHON_DIR }
elseif ($sharedPy -and (Test-Path $sharedPy)) { $env:UV_PYTHON_INSTALL_DIR = $sharedPy }
else { $env:UV_PYTHON_INSTALL_DIR = Join-Path $script:ModuleDir '.python' }
$env:UV_PROJECT_ENVIRONMENT = Join-Path $script:ModuleDir '.venv'
$env:UV_CACHE_DIR = Join-Path $script:ModuleDir '.uv-cache'
$env:UV_PYTHON_PREFERENCE = if ($env:RESEARCH_ALLOW_SYSTEM_PYTHON) { 'system' } else { 'only-managed' }
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $script:ModuleDir '.browsers'
$env:RESEARCH_MODELS_DIR = Join-Path $script:ModuleDir '.models'
$env:PYTHONUTF8 = '1'
$env:RESEARCH_WORKSPACE = $script:Workspace
New-Item -ItemType Directory -Force -Path $script:Workspace, (Join-Path $script:Workspace 'logs') | Out-Null

$script:VenvPy = Join-Path $script:ModuleDir '.venv\Scripts\python.exe'
$script:Port = if ($env:RESEARCH_SERVICE__PORT) { [int]$env:RESEARCH_SERVICE__PORT } else { 11470 }
function Get-Health { try { Invoke-RestMethod -Uri "http://127.0.0.1:$($script:Port)/health" -TimeoutSec 3 } catch { $null } }

if ($RunTests) {
    & $script:Uv run --project $script:ModuleDir pytest @Rest
    exit $LASTEXITCODE
}
