# StreamFetch — Local Video & Audio Downloader

A lightweight local web app for downloading videos and extracting audio from **YouTube, TikTok, Facebook, Instagram, X (Twitter)**, and 1,000+ other sites supported by `yt-dlp`.

## Features

- **Inspect Before Downloading**: Preview thumbnail, title, uploader, duration, and available resolutions/formats.
- **Video & Audio Modes**:
  - **Video**: Best available, 4K, 1440p, 1080p, 720p, 480p, 360p in `MP4`, `MKV`, or `WebM`.
  - **Audio**: Extract to `MP3` (320 / 192 / 128 kbps), `M4A`, `Opus`, `FLAC`, or `WAV`.
- **Playlists & Batch Downloads**: Select specific items from a playlist or paste multiple URLs at once.
- **Live Queue & Progress**: Concurrent downloads with real-time progress bars, speed, ETA, cancel, and retry via Server-Sent Events (SSE).
- **Advanced Options**: Clip trimming (`MM:SS` start/end), subtitle downloads, embedded metadata, and browser cookie import (for login-gated Facebook/Instagram or age-restricted YouTube videos).
- **Zero-Friction FFmpeg**: Uses system `ffmpeg` if installed, or automatically falls back to the bundled `imageio-ffmpeg` binary.
- **One-Click `yt-dlp` Updater**: Update the extractor engine directly from Settings when platforms change.

## Quick Start (Windows)

Double-click **`run.bat`** or run from PowerShell:

```powershell
.\run.ps1
```

The app starts locally at **`http://127.0.0.1:8765`** and opens automatically in your browser.

## Portable Edition (Shareable & Always-Ready)

Build a completely self-contained Windows portable package (no Python or FFmpeg install needed on the target PC):

```powershell
.\build_portable.ps1
```

This outputs:
- `dist\StreamFetch-Portable\StreamFetch.exe` — Silent system-tray desktop app (no console window, single-instance safe, portable `data/` folder).
- `dist\StreamFetch-Portable-Windows.zip` — Ready-to-share archive.

**Use without launching each time:** Right-click the StreamFetch tray icon (or open **Settings** in the web UI) and turn on **Start with Windows**. Bookmark `http://127.0.0.1:8765` and StreamFetch will stay quietly ready whenever Windows starts.

## Manual Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Project Structure

```text
media-downloader/
├── backend/
│   ├── main.py            # FastAPI endpoints, SSE stream, static UI hosting
│   ├── downloader.py      # yt-dlp + FFmpeg wrapper, metadata & format presets
│   ├── queue_manager.py   # Async bounded download queue, cancellation & retries
│   ├── storage.py         # SQLite settings & download history persistence
│   └── models.py          # Pydantic schemas
├── frontend/
│   ├── index.html         # Single-page UI
│   ├── styles.css         # Dark/light theme styles
│   └── app.js             # Inspection, playlist picker, SSE live queue updates
├── tests/
│   └── test_app.py        # Unit & API tests
├── requirements.txt
├── run.ps1
└── run.bat
```

## Disclaimer

Intended for personal and authorized use only (such as downloading your own content, Creative Commons media, or content where downloading is permitted). Please respect copyright laws and platform Terms of Service.
