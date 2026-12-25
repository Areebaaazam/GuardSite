$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (!(Test-Path -LiteralPath ".venv\Scripts\python.exe")) { throw "Run .\setup.ps1 first." }
& ".venv\Scripts\python.exe" -m uvicorn backend.app:app --host 127.0.0.1 --port 8080 --workers 1 --lifespan on
