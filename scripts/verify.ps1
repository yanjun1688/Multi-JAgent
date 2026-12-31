$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    python -m venv .venv
    & $python -m pip install --disable-pip-version-check -q -e ".[dev]"
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

Write-Host "== ruff =="
& $python -m ruff check src tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== compileall =="
& $python -m compileall -q src
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== node syntax checks =="
node --check src/multijagent/web/static/js/constants.js
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
node --check src/multijagent/web/static/js/inspector.js
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
node --check src/multijagent/web/static/js/views_workspace.js
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
node --check src/multijagent/web/static/app.js
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== pytest (unit + integration; real local deployments) =="
& $python -m pytest tests -q
exit $LASTEXITCODE
