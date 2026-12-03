param(
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv .venv
    Write-Host "Installing dependencies..." -ForegroundColor Cyan
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}

$url = "http://127.0.0.1:$Port"
Write-Host ""
Write-Host "Starting StreamFetch at $url" -ForegroundColor Green
Write-Host "Press Ctrl+C to stop." -ForegroundColor DarkGray
Write-Host ""

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($targetUrl)
        Start-Sleep -Seconds 2
        Start-Process $targetUrl
    } -ArgumentList $url | Out-Null
}

.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
