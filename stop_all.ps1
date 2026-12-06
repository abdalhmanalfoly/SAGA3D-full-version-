<#!
Stop SAGA 3D processes started by .\run_all.ps1.

Only stops launcher-owned PIDs recorded in .saga_runtime\run_all.state.json.
#>
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$venv = Join-Path $Root '.venv\Scripts\python.exe'
$py = if (Test-Path $venv) { $venv } else { (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "Python not found." }

& $py (Join-Path $Root 'scripts\stop_all.py')
exit $LASTEXITCODE
