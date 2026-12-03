from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.downloader import (
    DownloadCancelledError,
    build_ydl_options,
    detect_platform,
    format_friendly_error,
    parse_timestamp_to_seconds,
    resolve_ffmpeg,
    validate_url,
)
from backend.main import create_app
from backend.models import DownloadJob, SettingsModel
from backend.storage import AppStorage, utc_now_iso


# ---------- Unit Tests: Downloader Helpers ----------


def test_validate_url():
    assert validate_url("  https://www.youtube.com/watch?v=abc  ") == "https://www.youtube.com/watch?v=abc"
    with pytest.raises(ValueError):
        validate_url("not-a-url")
    with pytest.raises(ValueError):
        validate_url("ftp://example.com/file.mp4")


def test_detect_platform():
    assert detect_platform("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "YouTube"
    assert detect_platform("https://youtu.be/dQw4w9WgXcQ") == "YouTube"
    assert detect_platform("https://www.tiktok.com/@user/video/12345") == "TikTok"
    assert detect_platform("https://fb.watch/xyz/") == "Facebook"
    assert detect_platform("https://www.instagram.com/reel/abc/") == "Instagram"
    assert detect_platform("https://x.com/user/status/123") == "X (Twitter)"


def test_parse_timestamp_to_seconds():
    assert parse_timestamp_to_seconds(None) is None
    assert parse_timestamp_to_seconds("") is None
    assert parse_timestamp_to_seconds("45") == 45.0
    assert parse_timestamp_to_seconds("01:30") == 90.0
    assert parse_timestamp_to_seconds("1:02:05.5") == 3725.5
    with pytest.raises(ValueError):
        parse_timestamp_to_seconds("bad")
    with pytest.raises(ValueError):
        parse_timestamp_to_seconds("-10")


def test_format_friendly_error():
    err = RuntimeError("ERROR: Sign in to confirm your age")
    assert "Browser Cookies" in format_friendly_error(err)
    assert "private" in format_friendly_error(RuntimeError("This video is private")).lower()
    assert "geo-restricted" in format_friendly_error(RuntimeError("Not available in your country")).lower()


def test_resolve_ffmpeg_finds_executable():
    ffmpeg_path, source = resolve_ffmpeg()
    assert ffmpeg_path is not None
    assert source in {"system", "bundled"}
    assert Path(ffmpeg_path).exists()


def test_build_ydl_options_video_and_audio(tmp_path: Path):
    settings = SettingsModel(output_dir=str(tmp_path))
    now = utc_now_iso()
    base_job = DownloadJob(
        id="job1",
        url="https://www.youtube.com/watch?v=test",
        title="Test Video",
        platform="YouTube",
        mode="video",
        quality="1080",
        output_format="mp4",
        subtitles=True,
        subtitle_lang="en",
        start_time="00:10",
        end_time="00:30",
        created_at=now,
        updated_at=now,
    )
    opts = build_ydl_options(
        job=base_job,
        settings=settings,
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
        on_stage=lambda _: None,
        ffmpeg_path="ffmpeg.exe",
        result_holder={},
    )
    assert "height<=1080" in opts["format"]
    assert opts["merge_output_format"] == "mp4"
    assert opts["writesubtitles"] is True
    assert "download_ranges" in opts
    assert any(pp["key"] == "FFmpegEmbedSubtitle" for pp in opts["postprocessors"])

    # Audio mode
    audio_job = base_job.model_copy(
        update={
            "mode": "audio",
            "quality": "320",
            "output_format": "mp3",
            "subtitles": False,
            "start_time": None,
            "end_time": None,
        }
    )
    aopts = build_ydl_options(
        job=audio_job,
        settings=settings,
        cancel_event=threading.Event(),
        on_progress=lambda _: None,
        on_stage=lambda _: None,
        ffmpeg_path="ffmpeg.exe",
        result_holder={},
    )
    assert aopts["format"] == "bestaudio/best"
    assert any(
        pp["key"] == "FFmpegExtractAudio"
        and pp["preferredcodec"] == "mp3"
        and pp["preferredquality"] == "320"
        for pp in aopts["postprocessors"]
    )


def test_build_ydl_options_invalid_clip_range(tmp_path: Path):
    settings = SettingsModel(output_dir=str(tmp_path))
    now = utc_now_iso()
    bad_job = DownloadJob(
        id="job2",
        url="https://www.youtube.com/watch?v=test",
        title="Test",
        platform="YouTube",
        mode="video",
        quality="720",
        output_format="mp4",
        start_time="01:00",
        end_time="00:30",
        created_at=now,
        updated_at=now,
    )
    with pytest.raises(ValueError, match="greater than start time"):
        build_ydl_options(
            job=bad_job,
            settings=settings,
            cancel_event=threading.Event(),
            on_progress=lambda _: None,
            on_stage=lambda _: None,
            ffmpeg_path="ffmpeg.exe",
            result_holder={},
        )


# ---------- Storage Persistence & Recovery Tests ----------


def test_storage_persists_settings_and_recovers_interrupted_jobs(tmp_path: Path):
    db_file = tmp_path / "test.db"
    storage = AppStorage(db_path=db_file)
    out_dir = tmp_path / "saved"
    saved = storage.save_settings(SettingsModel(output_dir=str(out_dir), max_concurrent=4))
    assert saved.max_concurrent == 4
    assert Path(saved.output_dir).exists()

    now = utc_now_iso()
    running_job = DownloadJob(
        id="interrupted1",
        url="https://youtu.be/abc",
        title="Halfway Video",
        platform="YouTube",
        mode="video",
        quality="1080",
        output_format="mp4",
        status="downloading",
        progress=42.0,
        created_at=now,
        updated_at=now,
    )
    storage.upsert_job(running_job)

    # Simulate restart by instantiating fresh AppStorage on same DB
    storage_restarted = AppStorage(db_path=db_file)
    recovered = storage_restarted.get_job("interrupted1")
    assert recovered is not None
    assert recovered.status == "failed"
    assert "Interrupted" in (recovered.error or "")


# ---------- FastAPI Integration Tests ----------


def _make_mock_runner(tmp_path: Path, should_fail: bool = False, delay: float = 0.02):
    def runner(job, settings, cancel_event, on_progress, on_stage, on_metadata):
        on_metadata({"title": f"Resolved {job.mode}", "platform": "YouTube"})
        for pct in (25.0, 60.0):
            if cancel_event.is_set():
                raise DownloadCancelledError("cancelled")
            on_progress({"progress": pct, "speed": 1_500_000.0, "eta": 2})
            time.sleep(delay)
        if should_fail:
            raise RuntimeError("Simulated upstream failure")
        on_stage("processing")
        out_file = tmp_path / f"{job.id}.{job.output_format}"
        out_file.write_bytes(b"fake-media-bytes")
        return {
            "filepath": str(out_file),
            "filename": out_file.name,
            "filesize": out_file.stat().st_size,
        }

    return runner


def test_api_status_settings_and_download_lifecycle(tmp_path: Path):
    storage = AppStorage(db_path=tmp_path / "api.db")
    storage.save_settings(SettingsModel(output_dir=str(tmp_path / "dl")))
    app = create_app(storage=storage, runner=_make_mock_runner(tmp_path))

    with TestClient(app) as client:
        # Frontend served
        idx = client.get("/")
        assert idx.status_code == 200
        assert "StreamFetch" in idx.text

        # Status endpoint
        st = client.get("/api/status").json()
        assert st["ffmpeg_available"] is True
        assert st["yt_dlp_version"]

        # Update settings
        cur_set = client.get("/api/settings").json()
        cur_set["max_concurrent"] = 3
        upd = client.put("/api/settings", json=cur_set)
        assert upd.status_code == 200
        assert upd.json()["max_concurrent"] == 3

        # Enqueue download
        resp = client.post(
            "/api/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=test123",
                "mode": "audio",
                "quality": "192",
                "output_format": "mp3",
            },
        )
        assert resp.status_code == 200
        job_id = resp.json()["id"]

        # Wait for completion
        final = None
        for _ in range(50):
            jobs = client.get("/api/downloads").json()
            final = next(j for j in jobs if j["id"] == job_id)
            if final["status"] == "completed":
                break
            time.sleep(0.05)

        assert final is not None
        assert final["status"] == "completed"
        assert final["progress"] == 100.0
        assert final["filename"] == f"{job_id}.mp3"

        # Delete finished job
        del_resp = client.delete(f"/api/downloads/{job_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["action"] == "deleted"


def test_api_failure_and_retry(tmp_path: Path):
    storage = AppStorage(db_path=tmp_path / "fail.db")
    storage.save_settings(SettingsModel(output_dir=str(tmp_path / "dl")))
    state = {"fail": True}

    def toggle_runner(job, settings, cancel_event, on_progress, on_stage, on_metadata):
        return _make_mock_runner(tmp_path, should_fail=state["fail"], delay=0.01)(
            job, settings, cancel_event, on_progress, on_stage, on_metadata
        )

    app = create_app(storage=storage, runner=toggle_runner)

    with TestClient(app) as client:
        resp = client.post(
            "/api/downloads",
            json={
                "url": "https://www.tiktok.com/@creator/video/999",
                "mode": "video",
                "quality": "720",
                "output_format": "mp4",
            },
        )
        job_id = resp.json()["id"]

        # Wait for failure
        for _ in range(50):
            job = next(j for j in client.get("/api/downloads").json() if j["id"] == job_id)
            if job["status"] == "failed":
                break
            time.sleep(0.03)
        assert job["status"] == "failed"

        # Flip runner to succeed and retry
        state["fail"] = False
        retry = client.post(f"/api/downloads/{job_id}/retry")
        assert retry.status_code == 200

        for _ in range(50):
            job = next(j for j in client.get("/api/downloads").json() if j["id"] == job_id)
            if job["status"] == "completed":
                break
            time.sleep(0.03)
        assert job["status"] == "completed"
