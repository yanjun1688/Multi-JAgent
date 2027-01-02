#!/usr/bin/env bash
# Run the bundled demo delivery end to end.
# Usage: ./scripts/demo.sh [port]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PORT="${1:-8765}"
PYTHON=".venv/bin/python"

if [[ ! -x "$PYTHON" ]]; then
  echo "未找到虚拟环境，正在创建 .venv 并安装依赖…"
  python3 -m venv .venv
  "$PYTHON" -m pip install --disable-pip-version-check -q -e '.[dev]'
fi

export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
exec "$PYTHON" -m multijagent run --demo --port "$PORT"
