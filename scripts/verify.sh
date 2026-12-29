#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON=".venv/bin/python"

if [[ ! -x "$PYTHON" ]]; then
  python3 -m venv .venv
  .venv/bin/pip install --disable-pip-version-check -q -e '.[dev]'
fi

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

echo "== ruff =="
"$PYTHON" -m ruff check src tests
echo "== compileall =="
"$PYTHON" -m compileall -q src
echo "== node syntax checks =="
node --check src/multijagent/web/static/app.js
node --check src/multijagent/demo_scenario/files/app/static/app.js
echo "== pytest (unit + integration; real local deployments) =="
"$PYTHON" -m pytest tests -q
