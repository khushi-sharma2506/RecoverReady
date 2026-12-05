#!/usr/bin/env bash
# One-command local run: creates .venv, installs pinned deps, starts the simulator on :8080.
# Usage: scripts/run.sh [port]      (default 8080; override DB with RECOVERREADY_DB_PATH)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${APP_PORT:-8080}}"
PY="${PYTHON:-python3}"
cd "$ROOT"
[ -d .venv ] || "$PY" -m venv .venv
if [ -x .venv/bin/python ]; then VPY=.venv/bin/python; else VPY=.venv/Scripts/python.exe; fi
"$VPY" -m pip install --quiet --disable-pip-version-check -r code/requirements.txt -c scripts/requirements.lock.txt
mkdir -p .local-tmp
export SIMULATION_ONLY=true
export RECOVERREADY_DB_PATH="${RECOVERREADY_DB_PATH:-$ROOT/.local-tmp/recoverready.db}"
export PYTHONPATH="$ROOT/code"
echo "RecoverReady (simulation only) -> http://127.0.0.1:${PORT}"
cd code
exec "../$VPY" -m uvicorn src.main:app --host 127.0.0.1 --port "$PORT"
