from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """Return True when running from a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Directory containing bundled read-only assets (frontend/, bin/ffmpeg.exe)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_app_dir() -> Path:
    """Portable writable base directory (next to the .exe when frozen, repo root otherwise)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    return get_app_dir() / "data"


def get_frontend_dir() -> Path:
    return get_bundle_dir() / "frontend"


def get_bundled_ffmpeg_path() -> Path:
    exe_name = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
    return get_bundle_dir() / "bin" / exe_name
