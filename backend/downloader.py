from __future__ import annotations

import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import DownloadError, download_range_func

from backend.models import (
    DownloadJob,
    InspectResponse,
    MediaFormatPreset,
    PlaylistEntry,
    SettingsModel,
)
from backend.paths import get_bundled_ffmpeg_path, get_data_dir

STANDARD_VIDEO_HEIGHTS = [2160, 1440, 1080, 720, 480, 360]
AUDIO_PRESETS: list[MediaFormatPreset] = [
    MediaFormatPreset(
        id="audio-mp3-320",
        label="MP3 · 320 kbps (High)",
        kind="audio",
        ext="mp3",
        quality="320",
    ),
    MediaFormatPreset(
        id="audio-mp3-192",
        label="MP3 · 192 kbps (Standard)",
        kind="audio",
        ext="mp3",
        quality="192",
    ),
    MediaFormatPreset(
        id="audio-mp3-128",
        label="MP3 · 128 kbps (Compact)",
        kind="audio",
        ext="mp3",
        quality="128",
    ),
    MediaFormatPreset(
        id="audio-m4a-192",
        label="M4A (AAC) · 192 kbps",
        kind="audio",
        ext="m4a",
        quality="192",
    ),
    MediaFormatPreset(
        id="audio-opus-160",
        label="Opus · 160 kbps",
        kind="audio",
        ext="opus",
        quality="160",
    ),
    MediaFormatPreset(
        id="audio-flac-0",
        label="FLAC · Lossless",
        kind="audio",
        ext="flac",
        quality="0",
    ),
    MediaFormatPreset(
        id="audio-wav-0",
        label="WAV · Uncompressed",
        kind="audio",
        ext="wav",
        quality="0",
    ),
]

SUPPORTED_BROWSERS = {"chrome", "edge", "firefox", "brave", "opera", "vivaldi", "safari"}


class DownloadCancelledError(Exception):
    """Raised inside yt-dlp hooks when a user cancels an active download."""


def get_yt_dlp_version() -> str:
    return getattr(yt_dlp.version, "__version__", "unknown")


def resolve_ffmpeg() -> tuple[Optional[str], str]:
    """Return (ffmpeg_executable_path, source) using bundled portable binary, PATH, or imageio-ffmpeg."""
    portable_ffmpeg = get_bundled_ffmpeg_path()
    if portable_ffmpeg.exists():
        return str(portable_ffmpeg), "portable"

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg, "system"

    try:
        import imageio_ffmpeg  # type: ignore

        bundled_src = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if bundled_src.exists():
            bin_dir = get_data_dir() / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            dest = bin_dir / exe_name
            if not dest.exists() or dest.stat().st_size != bundled_src.stat().st_size:
                shutil.copy2(bundled_src, dest)
            return str(dest), "bundled"
    except Exception:
        pass

    return None, "missing"


def validate_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// media URL.")
    return cleaned


def detect_platform(url: str, extractor: Optional[str] = None) -> str:
    hint = f"{extractor or ''} {urlparse(url).netloc}".lower()
    mapping = [
        ("youtube", "YouTube"),
        ("youtu.be", "YouTube"),
        ("tiktok", "TikTok"),
        ("facebook", "Facebook"),
        ("fb.watch", "Facebook"),
        ("instagram", "Instagram"),
        ("twitter", "X (Twitter)"),
        ("x.com", "X (Twitter)"),
        ("vimeo", "Vimeo"),
        ("soundcloud", "SoundCloud"),
        ("twitch", "Twitch"),
        ("reddit", "Reddit"),
        ("dailymotion", "Dailymotion"),
        ("bilibili", "Bilibili"),
    ]
    for needle, label in mapping:
        if needle in hint:
            return label

    if extractor:
        return extractor.split(":")[0].replace("_", " ").title()
    host = urlparse(url).netloc.replace("www.", "")
    return host or "Web"


def parse_timestamp_to_seconds(value: Optional[str]) -> Optional[float]:
    """Parse 'SS', 'MM:SS', or 'HH:MM:SS' (optional decimals) into seconds."""
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) > 3:
        raise ValueError(f"Invalid timestamp '{value}'. Use SS, MM:SS, or HH:MM:SS.")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Invalid timestamp '{value}'. Use SS, MM:SS, or HH:MM:SS.") from exc
    if any(n < 0 for n in nums):
        raise ValueError("Timestamps cannot be negative.")

    if len(nums) == 1:
        return nums[0]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def format_friendly_error(exc: Exception) -> str:
    msg = str(exc).strip()
    # Strip ANSI escape codes from yt-dlp error messages
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)
    low = msg.lower()

    if "sign in to confirm your age" in low or "login required" in low or "sign in" in low:
        return (
            "This media requires login or age verification. "
            "Open Settings and select your browser under 'Browser Cookies' (e.g. Chrome/Edge), then retry."
        )
    if "private video" in low or "this video is private" in low:
        return "This video is private or restricted to specific accounts."
    if "not available in your country" in low or "geo" in low:
        return "This content is geo-restricted in your region."
    if "unsupported url" in low:
        return "This URL is not supported by yt-dlp or does not point to playable media."
    if "video unavailable" in low or "has been removed" in low:
        return "This video is unavailable or has been removed by the uploader."
    if "could not copy chrome cookie database" in low or "dpapi" in low:
        return (
            "Could not read browser cookies while the browser is locked. "
            "Try closing that browser briefly or choosing Firefox."
        )
    if "ffmpeg" in low:
        return f"Media conversion error (FFmpeg): {msg}"
    if msg.startswith("ERROR:"):
        msg = msg[len("ERROR:") :].strip()
    return msg or "Download failed due to an unexpected error."


def _build_video_presets(formats: list[dict[str, Any]]) -> list[MediaFormatPreset]:
    presets: list[MediaFormatPreset] = [
        MediaFormatPreset(
            id="video-best",
            label="Best Available Quality",
            kind="video",
            ext="mp4",
            quality="best",
        )
    ]

    best_by_height: dict[int, dict[str, Any]] = {}
    for fmt in formats or []:
        vcodec = fmt.get("vcodec")
        height = fmt.get("height")
        if not height or vcodec in (None, "none"):
            continue
        # Snap to closest standard tier if exact height matches or keep exact tier
        tier = int(height)
        existing = best_by_height.get(tier)
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
        existing_size = (
            (existing.get("filesize") or existing.get("filesize_approx") or 0)
            if existing
            else -1
        )
        if existing is None or size > existing_size:
            best_by_height[tier] = fmt

    if not best_by_height:
        # Provide sensible defaults for playlists or sites that don't expose per-height formats on flat inspect
        for h in [1080, 720, 480]:
            presets.append(
                MediaFormatPreset(
                    id=f"video-{h}",
                    label=f"{h}p HD" if h >= 720 else f"{h}p SD",
                    kind="video",
                    ext="mp4",
                    quality=str(h),
                    height=h,
                )
            )
        return presets

    selected_heights: list[int] = []
    available_sorted = sorted(best_by_height.keys(), reverse=True)
    for target in STANDARD_VIDEO_HEIGHTS:
        matches = [h for h in available_sorted if abs(h - target) <= 40]
        if matches:
            selected_heights.append(matches[0])
    # Include any unusual high resolution not in standard tiers (e.g. vertical TikTok 1920 or 1024)
    if not selected_heights:
        selected_heights = available_sorted[:5]

    seen: set[int] = set()
    for h in selected_heights:
        if h in seen:
            continue
        seen.add(h)
        fmt = best_by_height[h]
        fps = fmt.get("fps")
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        tag = "4K" if h >= 2160 else ("2K" if h >= 1440 else ("Full HD" if h >= 1080 else ("HD" if h >= 720 else "SD")))
        fps_str = f" {int(round(fps))}fps" if fps and fps >= 48 else ""
        presets.append(
            MediaFormatPreset(
                id=f"video-{h}",
                label=f"{h}p {tag}{fps_str}",
                kind="video",
                ext="mp4",
                quality=str(h),
                height=h,
                fps=fps,
                filesize_approx=size,
            )
        )
    return presets


def _extract_subtitle_langs(info: dict[str, Any]) -> list[str]:
    langs: set[str] = set()
    for key in ("subtitles", "automatic_captions"):
        sub_map = info.get(key) or {}
        if isinstance(sub_map, dict):
            for lang in sub_map.keys():
                if lang and lang != "live_chat":
                    langs.add(str(lang))
    priority = ["en", "fr", "es", "de", "pt", "ar", "ja", "ko", "zh-Hans"]
    ordered = [lang for lang in priority if lang in langs]
    rest = sorted(lang for lang in langs if lang not in priority)
    return (ordered + rest)[:25]


def inspect_url(
    url: str,
    cookies_from_browser: Optional[str] = None,
    allow_playlist: bool = True,
) -> InspectResponse:
    cleaned = validate_url(url)
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": not allow_playlist,
        "socket_timeout": 20,
    }
    if cookies_from_browser and cookies_from_browser.lower() in SUPPORTED_BROWSERS:
        ydl_opts["cookiesfrombrowser"] = (cookies_from_browser.lower(),)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(cleaned, download=False)
    except Exception as exc:
        raise RuntimeError(format_friendly_error(exc)) from exc

    if not info:
        raise RuntimeError("Could not extract media information from that URL.")

    platform = detect_platform(cleaned, info.get("extractor_key") or info.get("extractor"))
    is_playlist = info.get("_type") == "playlist" or (
        isinstance(info.get("entries"), list) and len(info.get("entries") or []) > 1
    )

    entries: list[PlaylistEntry] = []
    if is_playlist:
        raw_entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        for idx, item in enumerate(raw_entries[:200], start=1):
            item_url = item.get("webpage_url") or item.get("url") or ""
            if item_url and not item_url.startswith(("http://", "https://")):
                # YouTube flat playlist entries often return bare video IDs
                if "youtube" in platform.lower():
                    item_url = f"https://www.youtube.com/watch?v={item_url}"
            if not item_url:
                continue
            thumb = item.get("thumbnail")
            if not thumb and isinstance(item.get("thumbnails"), list) and item["thumbnails"]:
                thumb = item["thumbnails"][-1].get("url")
            entries.append(
                PlaylistEntry(
                    id=str(item.get("id") or idx),
                    title=str(item.get("title") or f"Item {idx}"),
                    url=item_url,
                    duration=item.get("duration"),
                    thumbnail=thumb,
                    uploader=item.get("uploader") or item.get("channel"),
                )
            )

    thumb = info.get("thumbnail")
    if not thumb and entries:
        thumb = entries[0].thumbnail

    return InspectResponse(
        url=cleaned,
        platform=platform,
        title=str(info.get("title") or "Untitled Media"),
        uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
        duration=info.get("duration"),
        thumbnail=thumb,
        is_playlist=is_playlist and len(entries) > 0,
        playlist_count=len(entries),
        entries=entries,
        video_presets=_build_video_presets(info.get("formats") or []),
        audio_presets=list(AUDIO_PRESETS),
        subtitles_available=_extract_subtitle_langs(info),
    )


def build_ydl_options(
    job: DownloadJob,
    settings: SettingsModel,
    cancel_event: threading.Event,
    on_progress: Callable[[dict[str, Any]], None],
    on_stage: Callable[[str], None],
    ffmpeg_path: Optional[str],
    result_holder: dict[str, Any],
) -> dict[str, Any]:
    out_dir = Path(job.output_dir or settings.output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    template = settings.filename_template.strip() or "%(title)s [%(id)s].%(ext)s"

    def progress_hook(data: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            downloaded = data.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total else 0.0
            on_progress(
                {
                    "progress": round(min(max(pct, 0.0), 99.5), 1),
                    "speed": data.get("speed"),
                    "eta": int(data["eta"]) if data.get("eta") is not None else None,
                    "downloaded_bytes": int(downloaded),
                    "total_bytes": int(total) if total else None,
                }
            )
        elif status == "finished":
            if data.get("filename"):
                result_holder["filepath"] = data["filename"]
            on_stage("processing")

    def postprocessor_hook(data: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")
        if data.get("status") in {"started", "processing"}:
            on_stage("processing")
        info_dict = data.get("info_dict") or {}
        if info_dict.get("filepath"):
            result_holder["filepath"] = info_dict["filepath"]

    opts: dict[str, Any] = {
        "outtmpl": str(out_dir / template),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "retries": 5,
        "fragment_retries": 5,
        "windowsfilenames": os.name == "nt",
        "restrictfilenames": False,
        "concurrent_fragment_downloads": 4,
    }

    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path

    cookies_browser = (job.cookies_from_browser or settings.cookies_from_browser or "").strip().lower()
    if cookies_browser in SUPPORTED_BROWSERS:
        opts["cookiesfrombrowser"] = (cookies_browser,)

    postprocessors: list[dict[str, Any]] = []
    out_fmt = job.output_format.lower().strip()

    if job.mode == "audio":
        opts["format"] = "bestaudio/best"
        if ffmpeg_path:
            codec = out_fmt if out_fmt in {"mp3", "m4a", "opus", "flac", "wav"} else "mp3"
            quality = job.quality if job.quality.isdigit() else "192"
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": codec,
                    "preferredquality": quality,
                }
            )
    else:
        quality = job.quality.lower().strip()
        if ffmpeg_path:
            if quality.isdigit():
                h = int(quality)
                opts["format"] = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
            else:
                opts["format"] = "bestvideo+bestaudio/best"
            opts["merge_output_format"] = (
                out_fmt if out_fmt in {"mp4", "mkv", "webm"} else "mp4"
            )
        else:
            if quality.isdigit():
                h = int(quality)
                opts["format"] = f"best[height<={h}][ext=mp4]/best[height<={h}]/best"
            else:
                opts["format"] = "best[ext=mp4]/best"

    if ffmpeg_path and job.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

    if job.subtitles:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = [job.subtitle_lang or "en"]
        if ffmpeg_path and job.mode == "video" and out_fmt in {"mp4", "mkv", "webm"}:
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    # Clip trimming
    start_sec = parse_timestamp_to_seconds(job.start_time)
    end_sec = parse_timestamp_to_seconds(job.end_time)
    if start_sec is not None or end_sec is not None:
        start_val = start_sec or 0.0
        end_val = end_sec if end_sec is not None else float("inf")
        if end_val <= start_val:
            raise ValueError("Clip end time must be greater than start time.")
        opts["download_ranges"] = download_range_func(None, [(start_val, end_val)])
        opts["force_keyframes_at_cuts"] = True

    if postprocessors:
        opts["postprocessors"] = postprocessors

    return opts


def execute_download(
    job: DownloadJob,
    settings: SettingsModel,
    cancel_event: threading.Event,
    on_progress: Callable[[dict[str, Any]], None],
    on_stage: Callable[[str], None],
    on_metadata: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Run a single yt-dlp download synchronously (called from a worker thread)."""
    cleaned_url = validate_url(job.url)
    ffmpeg_path, _ = resolve_ffmpeg()
    result_holder: dict[str, Any] = {}

    opts = build_ydl_options(
        job=job,
        settings=settings,
        cancel_event=cancel_event,
        on_progress=on_progress,
        on_stage=on_stage,
        ffmpeg_path=ffmpeg_path,
        result_holder=result_holder,
    )

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelled by user.")
            info = ydl.extract_info(cleaned_url, download=True)
            if isinstance(info, dict):
                on_metadata(
                    {
                        "title": info.get("title") or job.title,
                        "thumbnail": info.get("thumbnail") or job.thumbnail,
                        "platform": detect_platform(
                            cleaned_url,
                            info.get("extractor_key") or info.get("extractor"),
                        ),
                    }
                )
                req_dls = info.get("requested_downloads") or []
                if req_dls and isinstance(req_dls[0], dict) and req_dls[0].get("filepath"):
                    result_holder["filepath"] = req_dls[0]["filepath"]
                elif not result_holder.get("filepath"):
                    result_holder["filepath"] = ydl.prepare_filename(info)
    except DownloadCancelledError:
        raise
    except DownloadError as exc:
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.") from exc
        raise RuntimeError(format_friendly_error(exc)) from exc
    except Exception as exc:
        if cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.") from exc
        raise RuntimeError(format_friendly_error(exc)) from exc

    filepath = result_holder.get("filepath")
    if filepath:
        p = Path(filepath)
        if not p.exists():
            # Fallback if postprocessor changed extension (e.g. .webm -> .mp3)
            alt = p.with_suffix(f".{job.output_format.lower()}")
            if alt.exists():
                p = alt
        filepath = str(p)
        filesize = p.stat().st_size if p.exists() else None
        filename = p.name
    else:
        filesize = None
        filename = None

    return {
        "filepath": filepath,
        "filename": filename,
        "filesize": filesize,
    }
