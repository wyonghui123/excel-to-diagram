# 启动后端到3010
$env:PORT = '3010'
Set-Location (Split-Path $PSScriptRoot -Parent)
Start-Process pythonw -ArgumentList 'meta/server.py' -RedirectStandardOutput (Join-Path (Split-Path $PSScriptRoot -Parent) 'logs\backend.log') -RedirectStandardError (Join-Path (Split-Path $PSScriptRoot -Parent) 'logs\backend-err.log') -PassThru -WindowStyle Hidden