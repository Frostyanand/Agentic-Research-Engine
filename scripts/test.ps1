param([Parameter(ValueFromRemainingArguments = $true)]$Rest)
. "$PSScriptRoot\common.ps1"
& $script:Uv run --project $script:ModuleDir pytest @Rest
exit $LASTEXITCODE
