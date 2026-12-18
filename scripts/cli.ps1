param([Parameter(ValueFromRemainingArguments = $true)]$Rest)
. "$PSScriptRoot\common.ps1"
& $script:VenvPy -m research_engine.cli @Rest
exit $LASTEXITCODE
