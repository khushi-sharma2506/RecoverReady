# One-command local run (Windows PowerShell): creates .venv, installs pinned deps, starts on :8080.
# Usage: .\scripts\run.ps1 [-Port 8080]
param([int]$Port = $(if ($env:APP_PORT) { [int]$env:APP_PORT } else { 8080 }))
$ErrorActionPreference = 'Stop'
$Root = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $Root
$py = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
if (-not (Test-Path .venv)) { & $py -m venv .venv; if ($LASTEXITCODE -ne 0) { throw 'venv creation failed' } }
$vpy = Join-Path $Root '.venv\Scripts\python.exe'
& $vpy -m pip install --quiet --disable-pip-version-check -r code/requirements.txt -c scripts/requirements.lock.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
New-Item -ItemType Directory -Force .local-tmp | Out-Null
$env:SIMULATION_ONLY = 'true'
if (-not $env:RECOVERREADY_DB_PATH) { $env:RECOVERREADY_DB_PATH = Join-Path $Root '.local-tmp\recoverready.db' }
$env:PYTHONPATH = Join-Path $Root 'code'
Write-Host "RecoverReady (simulation only) -> http://127.0.0.1:$Port"
Set-Location code
& $vpy -m uvicorn src.main:app --host 127.0.0.1 --port $Port
