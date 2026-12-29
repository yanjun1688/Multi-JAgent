param(
    [int]$Port = 8765,
    [switch]$Json
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "未找到虚拟环境，正在创建 .venv 并安装依赖…"
    python -m venv .venv
    & $python -m pip install --disable-pip-version-check -q -e ".[dev]"
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$arguments = @("-m", "multijagent", "run", "--demo", "--port", "$Port")
if ($Json) { $arguments += "--json" }
& $python @arguments
exit $LASTEXITCODE
