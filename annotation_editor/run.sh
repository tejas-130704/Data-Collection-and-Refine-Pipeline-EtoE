#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

# Load .env for HOST and PORT (python-dotenv does this for the app itself,
# but we read them here too so we can print the right URL).
if [[ -f "$ROOT/.env" ]]; then
  # shellcheck disable=SC2046
  export $(grep -v '^#' "$ROOT/.env" | grep -v '^\s*$' | xargs)
fi

if [[ ! -d .venv ]]; then
  echo "[setup] Creating virtual environment in .venv ..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5000}"

# Allow --host / --port CLI overrides (passed through to app.py)
EXTRA_ARGS=("$@")

echo "[run] Starting annotation editor on http://${HOST}:${PORT}"
echo "[run] Using ROOT_DIR=${ROOT_DIR:-<not set — check .env>}"

exec .venv/bin/python app.py "${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}"
