Set-Location (Split-Path $PSScriptRoot -Parent)
$env:BACKEND_PORT = '3010'
Start-Process cmd -ArgumentList '/c','npm run dev -- --port 3005' -RedirectStandardOutput '(Join-Path (Split-Path $PSScriptRoot -Parent) 'logs\frontend-3005.log') -RedirectStandardError '(Join-Path (Split-Path $PSScriptRoot -Parent) 'logs\frontend-3005-err.log') -PassThru -WindowStyle Hidden