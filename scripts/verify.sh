#!/usr/bin/env bash
#
# Multi-JAgent 本地全量校验（Linux / macOS / Git Bash / WSL）。
#
# 执行顺序：ruff -> compileall -> 前端（npm run check / npm run build / dist 产物断言）-> pytest。
# 前端已拆分为顶层独立工程 frontend/（Vite），后端 src/multijagent/web/ 不再承载静态资源，
# 因此原先的 `shopt -s globstar` + `node --check src/multijagent/web/static/**/*.js` 循环已移除。
#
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

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# --------------------------------------------------------------------------- #
# 1) ruff
# --------------------------------------------------------------------------- #
echo "== ruff =="
"$PYTHON" -m ruff check src tests

# --------------------------------------------------------------------------- #
# 2) compileall
# --------------------------------------------------------------------------- #
echo "== compileall =="
"$PYTHON" -m compileall -q src

# --------------------------------------------------------------------------- #
# 3) 前端：npm run check + npm run build + dist 产物断言
# --------------------------------------------------------------------------- #
echo "== frontend: npm run check / npm run build / dist assertions =="

[[ -f frontend/package.json ]] || fail "missing frontend/package.json (frontend Vite project expected at frontend/)"
command -v npm >/dev/null 2>&1 || fail "npm not found: install Node.js (npm must be on PATH), then re-run scripts/verify.sh"

if [[ ! -d frontend/node_modules ]]; then
  echo "-- frontend install (node_modules missing) --"
  npm --prefix frontend install --no-audit --no-fund
else
  echo "-- frontend install skipped (frontend/node_modules already present) --"
fi

echo "-- npm run check --"
npm --prefix frontend run check

echo "-- npm run build --"
npm --prefix frontend run build

echo "-- dist assertions --"
DIST="frontend/dist"
INDEX="$DIST/index.html"

[[ -f "$INDEX" ]] || fail "missing build output: $INDEX (did vite build run?)"
[[ -s "$INDEX" ]] || fail "$INDEX is empty"

grep -q 'id="app"' "$INDEX" || fail "$INDEX does not contain the mount point id=\"app\""
if grep -q '/static/' "$INDEX"; then
  fail "$INDEX still references /static/ (backend no longer serves frontend assets)"
fi
if grep -q '/src/' "$INDEX"; then
  fail "$INDEX still references /src/ (dev entry not rewritten by vite build)"
fi

# 从 index.html 抽取 /assets/*.js 与 /assets/*.css 引用并去重，逐个确认产物存在。
refs="$(grep -oE '/assets/[A-Za-z0-9._-]+\.(js|css)' "$INDEX" | sort -u || true)"
[[ -n "$refs" ]] || fail "$INDEX references no /assets/*.js or *.css bundle"

while IFS= read -r ref; do
  [[ -z "$ref" ]] && continue
  target="$DIST$ref"
  [[ -f "$target" ]] || fail "index.html references a missing asset: $target"
  echo "ok   $ref"
done <<< "$refs"

[[ -d "$DIST/assets" ]] || fail "missing build output directory: $DIST/assets"

shopt -s nullglob
js_assets=("$DIST"/assets/*.js)
css_assets=("$DIST"/assets/*.css)
jpg_assets=("$DIST"/assets/home-backdrop*.jpg)
shopt -u nullglob

[[ ${#js_assets[@]} -gt 0 ]] || fail "no *.js bundle found under $DIST/assets"
[[ ${#css_assets[@]} -gt 0 ]] || fail "no *.css bundle found under $DIST/assets"
[[ ${#jpg_assets[@]} -gt 0 ]] || fail "no home-backdrop*.jpg asset found under $DIST/assets"

echo "frontend dist ok: ${#js_assets[@]} js / ${#css_assets[@]} css / ${#jpg_assets[@]} backdrop image(s)"

# --------------------------------------------------------------------------- #
# 4) pytest —— 单元 + 集成（含真实本地部署冒烟）
# --------------------------------------------------------------------------- #
echo "== pytest (unit + integration; real local deployments) =="
"$PYTHON" -m pytest tests -q
