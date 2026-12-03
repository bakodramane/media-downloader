from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


DownloadMode = Literal["video", "audio"]
DownloadStatus = Literal[
    "queued",
    "downloading",
    "processing",
    "completed",
    "failed",
    "cancelled",
]


class MediaFormatPreset(BaseModel):
    id: str
    label: str
    kind: DownloadMode
    ext: str
    quality: str
    height: Optional[int] = None
    fps: Optional[float] = None
    filesize_approx: Optional[int] = None


class PlaylistEntry(BaseModel):
    id: str
    title: str
    url: str
    duration: Optional[float] = None
    thumbnail: Optional[str] = None
    uploader: Optional[str] = None


class InspectRequest(BaseModel):
    url: str = Field(..., min_length=4)
    cookies_from_browser: Optional[str] = None
    allow_playlist: bool = True


class InspectResponse(BaseModel):
    url: str
    platform: str
    title: str
    uploader: Optional[str] = None
    duration: Optional[float] = None
    thumbnail: Optional[str] = None
    is_playlist: bool = False
    playlist_count: int = 0
    entries: list[PlaylistEntry] = Field(default_factory=list)
    video_presets: list[MediaFormatPreset] = Field(default_factory=list)
    audio_presets: list[MediaFormatPreset] = Field(default_factory=list)
    subtitles_available: list[str] = Field(default_factory=list)


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=4)
    mode: DownloadMode = "video"
    quality: str = "best"
    output_format: str = "mp4"
    subtitles: bool = False
    subtitle_lang: str = "en"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    cookies_from_browser: Optional[str] = None
    output_dir: Optional[str] = None
    title_hint: Optional[str] = None
    thumbnail_hint: Optional[str] = None
    platform_hint: Optional[str] = None


class BatchDownloadRequest(BaseModel):
    items: list[DownloadRequest] = Field(..., min_length=1, max_length=200)


class DownloadJob(BaseModel):
    id: str
    url: str
    title: str
    platform: str
    thumbnail: Optional[str] = None
    mode: DownloadMode
    quality: str
    output_format: str
    subtitles: bool = False
    subtitle_lang: str = "en"
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    cookies_from_browser: Optional[str] = None
    output_dir: Optional[str] = None
    status: DownloadStatus = "queued"
    progress: float = 0.0
    speed: Optional[float] = None
    eta: Optional[int] = None
    downloaded_bytes: Optional[int] = None
    total_bytes: Optional[int] = None
    filepath: Optional[str] = None
    filename: Optional[str] = None
    filesize: Optional[int] = None
    error: Optional[str] = None
    created_at: str
    updated_at: str


class SettingsModel(BaseModel):
    output_dir: str
    max_concurrent: int = Field(default=2, ge=1, le=5)
    default_mode: DownloadMode = "video"
    default_video_format: str = "mp4"
    default_video_quality: str = "1080"
    default_audio_format: str = "mp3"
    default_audio_quality: str = "192"
    cookies_from_browser: Optional[str] = None
    filename_template: str = "%(title)s [%(id)s].%(ext)s"


class SystemStatus(BaseModel):
    ffmpeg_available: bool
    ffmpeg_path: Optional[str] = None
    ffmpeg_source: str
    yt_dlp_version: str
    output_dir: str
    portable_mode: bool = False
    autostart_supported: bool = False
    autostart_enabled: bool = False


class AutostartRequest(BaseModel):
    enabled: bool
