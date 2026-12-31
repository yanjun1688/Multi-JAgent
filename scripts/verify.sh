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
shopt -s globstar nullglob
js_files=(src/multijagent/web/static/**/*.js)
if [[ ${#js_files[@]} -eq 0 ]]; then
  echo "no frontend JavaScript files found" >&2
  exit 1
fi
for js_file in "${js_files[@]}"; do
  echo "node --check $js_file"
  node --check "$js_file"
done
echo "== pytest (unit + integration; real local deployments) =="
"$PYTHON" -m pytest tests -q
