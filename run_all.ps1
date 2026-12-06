<#!
SAGA 3D one-command Windows launcher.

Usage:
  .\run_all.ps1
  .\run_all.ps1 -Session demo1
  .\run_all.ps1 -NoGodot
  .\run_all.ps1 -StatusOnly

Starts the consolidated host (sensor WS/REST + canonical calibration + fusion + /ws/world),
prints the real LAN sensor URL for phones, then launches Godot 4.3 (standard) if available.
#>
[CmdletBinding()]
param(
  [string]$Session = $env:SAGA_SESSION,
  [switch]$NoGodot,
  [switch]$StatusOnly,
  [string]$GodotExe = $env:SAGA_GODOT_EXE
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Find-Python {
  $venv = Join-Path $Root '.venv\Scripts\python.exe'
  if (Test-Path $venv) { return $venv }
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  throw "Python not found. Create venv: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
}

$Py = Find-Python
if (-not $Session) { $Session = 'demo1' }

$argsList = @((Join-Path $Root 'scripts\run_all.py'), '--session', $Session)
if ($NoGodot) { $argsList += '--no-godot' }
if ($StatusOnly) { $argsList += '--status-only' }
if ($GodotExe) { $argsList += @('--godot-exe', $GodotExe) }

& $Py @argsList
exit $LASTEXITCODE
