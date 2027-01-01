#requires -Version 5.1
<#
.SYNOPSIS
    Multi-JAgent 本地全量校验（Windows PowerShell 5.1+ / PowerShell 7 兼容）。

.DESCRIPTION
    执行顺序：ruff -> compileall -> 前端（npm run check / npm run build / dist 产物断言）-> pytest。

    注意：本文件刻意保持纯 ASCII 内容 —— Windows PowerShell 5.1 在没有 BOM 时会按系统
    代码页解析 .ps1，UTF-8 中文非 ASCII 字节可能被误判，故输出与注释统一使用英文，
    以确保在 PS 5.1 与 PS 7 下行为一致。

    前端已拆分为顶层独立工程 frontend/（Vite），后端 src/multijagent/web/ 不再承载
    任何静态资源，因此原 `node --check src/multijagent/web/static/...` 已移除。
#>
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

function Fail([string]$message) {
    Write-Host "FAIL: $message" -ForegroundColor Red
    exit 1
}

# --------------------------------------------------------------------------- #
# 1) ruff —— 静态检查
# --------------------------------------------------------------------------- #
Write-Host "== ruff =="
& $python -m ruff check src tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# --------------------------------------------------------------------------- #
# 2) compileall —— 字节码编译
# --------------------------------------------------------------------------- #
Write-Host "== compileall =="
& $python -m compileall -q src
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# --------------------------------------------------------------------------- #
# 3) 前端：npm run check + npm run build + dist 产物断言
# --------------------------------------------------------------------------- #
Write-Host "== frontend: npm run check / npm run build / dist assertions =="

$frontendDir = Join-Path $root "frontend"
$frontendPkg = Join-Path $frontendDir "package.json"
if (-not (Test-Path -LiteralPath $frontendPkg)) {
    Fail "missing frontend\package.json (frontend Vite project expected at frontend/)"
}

# 定位 npm：npm.cmd 优先（Windows 原生），其次 npm（PS 7 / Node 通过 npm 可执行文件）
$npm = $null
$npmCommand = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $npmCommand) {
    $npmCommand = Get-Command npm -ErrorAction SilentlyContinue
}
if ($npmCommand) {
    $npm = $npmCommand.Source
    if (-not $npm) { $npm = $npmCommand.Path }
}
if (-not $npm) {
    throw "npm not found: install Node.js (npm.cmd must be available on PATH), then re-run scripts\verify.ps1."
}
Write-Host "npm: $npm"

$nodeModules = Join-Path $frontendDir "node_modules"
if (-not (Test-Path -LiteralPath $nodeModules)) {
    Write-Host "-- frontend install (node_modules missing) --"
    & $npm --prefix frontend install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "-- frontend install skipped (frontend\node_modules already present) --"
}

Write-Host "-- npm run check --"
& $npm --prefix frontend run check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "-- npm run build --"
& $npm --prefix frontend run build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "-- dist assertions --"
$distDir = Join-Path $frontendDir "dist"
$indexHtmlPath = Join-Path $distDir "index.html"
if (-not (Test-Path -LiteralPath $indexHtmlPath)) {
    Fail "missing build output: frontend\dist\index.html (did vite build run?)"
}

$html = Get-Content -LiteralPath $indexHtmlPath -Raw -Encoding UTF8
if (-not $html) { Fail "frontend\dist\index.html is empty" }

if ($html -notmatch 'id="app"') {
    Fail "frontend\dist\index.html does not contain the mount point id=`"app`""
}
if ($html -match '/static/') {
    Fail "frontend\dist\index.html still references /static/ (backend no longer serves frontend assets)"
}
if ($html -match '/src/') {
    Fail "frontend\dist\index.html still references /src/ (dev entry not rewritten by vite build)"
}

$assetRefs = @([regex]::Matches($html, '/assets/[A-Za-z0-9._\-]+\.(js|css)') | ForEach-Object { $_.Value })
$uniqueRefs = @($assetRefs | Sort-Object -Unique)
if ($uniqueRefs.Count -eq 0) {
    Fail "frontend\dist\index.html references no /assets/*.js or *.css bundle"
}
foreach ($ref in $uniqueRefs) {
    $assetPath = Join-Path $root ("frontend\dist" + ($ref -replace '/', '\'))
    if (-not (Test-Path -LiteralPath $assetPath)) {
        Fail "index.html references a missing asset: $assetPath"
    }
    Write-Host ("ok   {0}" -f $ref)
}

$assetsDir = Join-Path $distDir "assets"
if (-not (Test-Path -LiteralPath $assetsDir)) {
    Fail "missing build output directory: frontend\dist\assets"
}
$jsAssets = @(Get-ChildItem -LiteralPath $assetsDir -Filter "*.js" -File -ErrorAction SilentlyContinue)
$cssAssets = @(Get-ChildItem -LiteralPath $assetsDir -Filter "*.css" -File -ErrorAction SilentlyContinue)
$jpgAssets = @(Get-ChildItem -LiteralPath $assetsDir -Filter "home-backdrop*.jpg" -File -ErrorAction SilentlyContinue)
if ($jsAssets.Count -eq 0) { Fail "no *.js bundle found under frontend\dist\assets" }
if ($cssAssets.Count -eq 0) { Fail "no *.css bundle found under frontend\dist\assets" }
if ($jpgAssets.Count -eq 0) { Fail "no home-backdrop*.jpg asset found under frontend\dist\assets" }
Write-Host ("frontend dist ok: {0} js / {1} css / {2} backdrop image(s)" -f $jsAssets.Count, $cssAssets.Count, $jpgAssets.Count)

# --------------------------------------------------------------------------- #
# 4) pytest —— 单元 + 集成（含真实本地部署冒烟）
# --------------------------------------------------------------------------- #
Write-Host "== pytest (unit + integration; real local deployments) =="
& $python -m pytest tests -q
exit $LASTEXITCODE
