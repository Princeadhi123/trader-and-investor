# Sends your keys and settings from backend\.env, and from the Snowflake file it names, to your server. The values are not shown.
#
#   powershell -ExecutionPolicy Bypass -File deploy\keys.ps1 ubuntu@203.0.113.10
#
# -Key names the file of your SSH key, if it is not the usual one.
param([Parameter(Mandatory)][string]$Server, [string]$Key = "")
$ErrorActionPreference = "Stop"
$options = if ($Key) { @("-i", $Key) } else { @() }
$lines = @(Get-Content (Join-Path (Split-Path $PSScriptRoot) "backend\.env"))
$other = $lines | Where-Object { $_ -match '^\s*SNOWFLAKE_ENV_FILE\s*=\s*(.+)$' } | ForEach-Object { $Matches[1].Trim().Trim('"', "'") } | Select-Object -First 1
if ($other) { $lines = @(Get-Content $other | Where-Object { $_ -match '^\s*SNOWFLAKE_(ACCOUNT_HOST|PAT|WAREHOUSE|ROLE)\s*=' }) + $lines }
$send = $lines | Where-Object { $_ -match '^\s*((SNOWFLAKE|ALPACA|CORE|FRACTIONAL|INVESTOR|TRADER)_[A-Z_]+)\s*=\s*(\S.*)$' } | ForEach-Object { $Matches[1] + "=" + $Matches[3].Trim() }
if (-not $send) { throw "There are no keys in backend\.env." }
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$send | ssh @options $Server "bash ~/stock-trader-and-investor/deploy/keys.sh"
if ($LASTEXITCODE -ne 0) { throw "Sending the keys did not work." }
