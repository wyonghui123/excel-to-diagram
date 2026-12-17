# [2026-12-17 A7] 部署打包入口（薄封装，唯一实现 = tools/lib/package_core.py）
# 用法:
#   powershell -File scripts/build-deploy-package.ps1 --skip-frontend
#   powershell -File scripts/build-deploy-package.ps1 --env staging --what-if
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RestArgs
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$OldPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = if ($OldPythonPath) { "$RepoRoot\tools;$OldPythonPath" } else { "$RepoRoot\tools" }
Push-Location $RepoRoot
try {
    $argv = @('-m', 'tools.lib.package_core', 'build', '--repo-root', $RepoRoot) + $RestArgs
    & $Python @argv
    exit $LASTEXITCODE
}
finally {
    Pop-Location
    $env:PYTHONPATH = $OldPythonPath
}
