$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

$env:ENABLE_DEV_ENDPOINTS = '1'
python app\server.py --host 127.0.0.1 --port 47615
