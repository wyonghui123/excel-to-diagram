$env:PORT = '3010'
Set-Location (Split-Path $PSScriptRoot -Parent)
& python meta/server.py