param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
& $Python -c "import yaml, PIL"
if ($LASTEXITCODE -ne 0) { throw '当前 Python 缺少测试依赖；请用同一 Python 执行 -m pip install -r requirements-dev.txt' }
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

& $Python scripts\validate_design.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $Python scripts/test_isolated.py
exit $LASTEXITCODE
