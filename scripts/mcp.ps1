param([Parameter(ValueFromRemainingArguments = $true)]$Rest)
. "$PSScriptRoot\common.ps1"
& $script:VenvPy -m research_engine.mcp_server @Rest
exit $LASTEXITCODE
