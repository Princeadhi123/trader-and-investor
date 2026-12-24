# Sends the program, as it was last saved in git, from this computer to your server. For the first time and for every update:
#
#   powershell -ExecutionPolicy Bypass -File deploy\send.ps1 ubuntu@203.0.113.10
#
# Your keys, accounts and prices are not sent.  -Key names the file of your SSH key, if it is not the usual one.
param([Parameter(Mandatory)][string]$Server, [string]$Key = "")
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot
$work = Join-Path $env:TEMP ("trader-" + [guid]::NewGuid())
$options = if ($Key) { @("-i", $Key) } else { @() }
function Invoke-Step([string]$what, [scriptblock]$step) {
    & $step
    if ($LASTEXITCODE -ne 0) { throw "$what did not work." }
}
New-Item -ItemType Directory $work | Out-Null
try {
    if (git -C $root status --porcelain) { Write-Host "Note: changes that are not saved in git are not sent." }
    if (-not (Test-Path "$root\frontend\dist\index.html")) { throw "Build the dashboard first: npx vite build  in the frontend folder." }
    Invoke-Step "Packing the program" { git -C $root -c core.autocrlf=false -c core.eol=lf archive --format=tar -o "$work\program.tar" HEAD }
    Invoke-Step "Packing the dashboard" { & "$env:SystemRoot\System32\tar.exe" -cf "$work\page.tar" -C "$root\frontend" dist }
    Invoke-Step "Copying" { scp @options "$work\program.tar" "$work\page.tar" "${Server}:" }
    $there = 'set -e; d=~/stock-trader-and-investor; mkdir -p $d/frontend; tar -xf ~/program.tar -C $d; rm -rf $d/frontend/dist; tar -xf ~/page.tar -C $d/frontend; rm ~/program.tar ~/page.tar; ' +
             'if systemctl -q is-active trader; then cd $d/backend; venv/bin/python -m pip install -q -r requirements.txt; sudo systemctl restart trader; echo Updated and restarted.; else echo Sent.; fi'
    Invoke-Step "Unpacking on the server" { ssh @options $Server $there }
}
finally { Remove-Item -Recurse -Force $work }
