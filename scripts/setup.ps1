param([switch]$SkipBrowser, [switch]$SkipModels)
. "$PSScriptRoot\common.ps1"
Write-Host "research-engine SETUP ($(if ($script:FabricRoot) {'fabric'} else {'standalone'}) mode)"
Write-Host "  workspace: $script:Workspace"
& $script:Uv sync --project $script:ModuleDir --python 3.11
if ($LASTEXITCODE -ne 0) { Write-Host "uv sync failed"; exit 1 }
if (-not $SkipBrowser) {
    Write-Host "Installing headless Chromium (patchright) into .browsers ..."
    & $script:VenvPy -m patchright install chromium
    if ($LASTEXITCODE -ne 0) { Write-Host "Chromium install failed (JS rendering will be unavailable)"; }
}
if (-not $SkipModels) {
    Write-Host "Downloading ranking models (embeddings + reranker, ~200 MB, CPU) ..."
    & $script:VenvPy -m research_engine.cli doctor --warm
} else {
    & $script:VenvPy -m research_engine.cli doctor
}
exit 0
