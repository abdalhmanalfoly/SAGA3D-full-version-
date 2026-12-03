@echo off
REM SAGA 3D — Windows double-click / CMD launcher.
REM It delegates to run_all.sh in Git Bash, which starts the one host process.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [saga3d] ERROR: .venv is missing.
  echo [saga3d] One-time setup:
  echo   python -m venv .venv
  echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
  pause
  exit /b 1
)

set "BASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%BASH%" (
  where bash >nul 2>nul
  if errorlevel 1 (
    echo [saga3d] ERROR: Git Bash was not found.
    echo [saga3d] Install Git for Windows or run this from Git Bash: bash run_all.sh
    pause
    exit /b 1
  )
  set "BASH=bash"
)

"%BASH%" run_all.sh
if errorlevel 1 pause
endlocal
