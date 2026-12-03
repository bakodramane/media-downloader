param(
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    python -m venv .venv
    & $python -m pip install --upgrade pip
    & $python -m pip install -r requirements.txt
}

# Ensure PyInstaller and tray libs exist
& $python -c "import PyInstaller, pystray, PIL" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing packaging dependencies..." -ForegroundColor Cyan
    & $python -m pip install pyinstaller pystray pillow
}

Write-Host "1/4 Generating application icon..." -ForegroundColor Cyan
& $python scripts\generate_icon.py

Write-Host "2/4 Resolving FFmpeg binary..." -ForegroundColor Cyan
$ffmpegPath = & $python -c "from backend.downloader import resolve_ffmpeg; p, _ = resolve_ffmpeg(); print(p or '')"
if (-not $ffmpegPath -or -not (Test-Path $ffmpegPath)) {
    throw "Could not resolve an FFmpeg executable to bundle."
}
Write-Host "    Using FFmpeg: $ffmpegPath" -ForegroundColor DarkGray

# Clean previous output
$distDir = Join-Path $PSScriptRoot "dist"
$portableDir = Join-Path $distDir "StreamFetch-Portable"
$buildDir = Join-Path $PSScriptRoot "build"
$zipPath = Join-Path $distDir "StreamFetch-Portable-Windows.zip"

if (Test-Path $portableDir) { Remove-Item -Recurse -Force $portableDir }
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }

Write-Host "3/4 Building standalone portable StreamFetch.exe with PyInstaller..." -ForegroundColor Cyan
& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --noconsole `
    --name "StreamFetch" `
    --icon "assets\icon.ico" `
    --add-data "frontend;frontend" `
    --add-binary "$ffmpegPath;bin" `
    --collect-submodules yt_dlp `
    --collect-submodules uvicorn `
    --hidden-import pystray._win32 `
    --hidden-import email.mime.multipart `
    --hidden-import email.mime.text `
    --exclude-module imageio_ffmpeg `
    --exclude-module pytest `
    --exclude-module _pytest `
    --exclude-module tkinter `
    launcher.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

# Rename dist/StreamFetch -> dist/StreamFetch-Portable and add user guide
Move-Item -Path (Join-Path $distDir "StreamFetch") -Destination $portableDir

$portableReadme = @"
============================================================
 StreamFetch — Portable Video & Audio Downloader (Windows)
============================================================

No Python, no FFmpeg setup, and no installer required.

HOW TO USE
----------
1. Extract this entire folder anywhere you like (e.g. Desktop, Documents, or a USB drive).
2. Double-click  StreamFetch.exe
   - StreamFetch starts quietly in your Windows System Tray (near the clock)
     and opens automatically in your browser at:  http://127.0.0.1:8765

ALWAYS-READY MODE (no need to launch it each time!)
---------------------------------------------------
1. Right-click the StreamFetch icon in the System Tray (or open Settings in the web UI).
2. Enable  "Start with Windows".
3. Bookmark  http://127.0.0.1:8765  in your browser.

From then on, StreamFetch runs silently in the background whenever you log in —
just open your bookmark whenever you want to download a video or audio!

PORTABLE DATA
-------------
- Your settings and download history are saved inside the local "data" folder
  right next to StreamFetch.exe.
- Downloaded files are saved to:  %USERPROFILE%\Downloads\MediaDownloader
  (changeable in Settings).

STOPPING THE APP
----------------
Right-click the StreamFetch icon in the System Tray -> "Quit StreamFetch".
"@

Set-Content -Path (Join-Path $portableDir "README-PORTABLE.txt") -Value $portableReadme -Encoding UTF8

$urlShortcut = @"
[InternetShortcut]
URL=http://127.0.0.1:8765
"@
Set-Content -Path (Join-Path $portableDir "Open StreamFetch UI.url") -Value $urlShortcut -Encoding ASCII

if (-not $SkipZip) {
    Write-Host "4/4 Creating shareable ZIP archive..." -ForegroundColor Cyan
    Compress-Archive -Path $portableDir -DestinationPath $zipPath -CompressionLevel Optimal
    $zipMB = [math]::Round((Get-Item $zipPath).Length / 1MB, 1)
    Write-Host ""
    Write-Host "Portable build complete!" -ForegroundColor Green
    Write-Host "  Folder : $portableDir" -ForegroundColor White
    Write-Host "  ZIP    : $zipPath ($zipMB MB)" -ForegroundColor White
} else {
    Write-Host ""
    Write-Host "Portable folder build complete: $portableDir" -ForegroundColor Green
}
