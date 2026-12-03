from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.autostart import (
    is_autostart_enabled,
    is_autostart_supported,
    set_autostart,
)
from backend.downloader import (
    get_yt_dlp_version,
    inspect_url,
    resolve_ffmpeg,
    validate_url,
)
from backend.models import (
    AutostartRequest,
    BatchDownloadRequest,
    DownloadJob,
    DownloadRequest,
    InspectRequest,
    InspectResponse,
    SettingsModel,
    SystemStatus,
)
from backend.paths import get_frontend_dir, is_frozen
from backend.queue_manager import DownloadQueueManager, DownloadRunner
from backend.storage import AppStorage

FRONTEND_DIR = get_frontend_dir()


def _open_in_file_manager(target_path: Path, select_file: bool = False) -> None:
    if os.name == "nt":
        if select_file and target_path.exists():
            subprocess.Popen(["explorer", "/select,", str(target_path)])
        else:
            folder = target_path if target_path.is_dir() else target_path.parent
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        args = ["open", "-R", str(target_path)] if select_file and target_path.exists() else ["open", str(target_path)]
        subprocess.Popen(args)
    else:
        folder = target_path if target_path.is_dir() else target_path.parent
        subprocess.Popen(["xdg-open", str(folder)])


def create_app(
    storage: Optional[AppStorage] = None,
    runner: Optional[DownloadRunner] = None,
) -> FastAPI:
    app_storage = storage or AppStorage()
    queue_mgr = (
        DownloadQueueManager(app_storage, runner=runner)
        if runner is not None
        else DownloadQueueManager(app_storage)
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        await queue_mgr.shutdown()

    app = FastAPI(
        title="StreamFetch Media Downloader",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.storage = app_storage
    app.state.queue = queue_mgr

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/status", response_model=SystemStatus)
    async def api_status() -> SystemStatus:
        ffmpeg_path, source = resolve_ffmpeg()
        settings = app_storage.get_settings()
        return SystemStatus(
            ffmpeg_available=ffmpeg_path is not None,
            ffmpeg_path=ffmpeg_path,
            ffmpeg_source=source,
            yt_dlp_version=get_yt_dlp_version(),
            output_dir=settings.output_dir,
            portable_mode=is_frozen(),
            autostart_supported=is_autostart_supported(),
            autostart_enabled=is_autostart_enabled(),
        )

    @app.post("/api/autostart")
    async def api_set_autostart(req: AutostartRequest) -> dict[str, Any]:
        if not is_autostart_supported():
            raise HTTPException(
                status_code=400,
                detail="Auto-start with OS is only supported on Windows.",
            )
        try:
            enabled = set_autostart(req.enabled)
            return {
                "autostart_enabled": enabled,
                "message": (
                    "StreamFetch will now start silently in the system tray when Windows boots."
                    if enabled
                    else "Removed StreamFetch from Windows startup."
                ),
            }
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Could not update startup setting: {exc}") from exc

    @app.post("/api/inspect", response_model=InspectResponse)
    async def api_inspect(req: InspectRequest) -> InspectResponse:
        try:
            validate_url(req.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        settings = app_storage.get_settings()
        cookies = req.cookies_from_browser or settings.cookies_from_browser
        try:
            return await asyncio.to_thread(
                inspect_url,
                req.url,
                cookies,
                req.allow_playlist,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/downloads", response_model=list[DownloadJob])
    async def api_list_downloads() -> list[DownloadJob]:
        return queue_mgr.list_jobs()

    @app.post("/api/downloads", response_model=DownloadJob)
    async def api_create_download(req: DownloadRequest) -> DownloadJob:
        try:
            return await queue_mgr.enqueue(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/downloads/batch", response_model=list[DownloadJob])
    async def api_create_batch(req: BatchDownloadRequest) -> list[DownloadJob]:
        try:
            return await queue_mgr.enqueue_batch(req.items)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/downloads/{job_id}/retry", response_model=DownloadJob)
    async def api_retry_download(job_id: str) -> DownloadJob:
        try:
            return await queue_mgr.retry_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/downloads/{job_id}")
    async def api_cancel_or_delete(job_id: str) -> dict[str, Any]:
        try:
            return await queue_mgr.cancel_or_delete(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/downloads")
    async def api_clear_finished() -> dict[str, int]:
        removed = await queue_mgr.clear_finished()
        return {"removed": removed}

    @app.get("/api/events")
    async def api_events() -> StreamingResponse:
        async def event_stream():
            async for event in queue_mgr.subscribe():
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/settings", response_model=SettingsModel)
    async def api_get_settings() -> SettingsModel:
        return app_storage.get_settings()

    @app.put("/api/settings", response_model=SettingsModel)
    async def api_update_settings(settings: SettingsModel) -> SettingsModel:
        try:
            saved = app_storage.save_settings(settings)
            queue_mgr.on_settings_updated()
            return saved
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/open-folder/{job_id}")
    async def api_open_job_folder(job_id: str) -> dict[str, str]:
        job = queue_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        settings = app_storage.get_settings()
        if job.filepath and Path(job.filepath).exists():
            _open_in_file_manager(Path(job.filepath), select_file=True)
            return {"opened": job.filepath}
        out_dir = Path(job.output_dir or settings.output_dir).expanduser()
        _open_in_file_manager(out_dir, select_file=False)
        return {"opened": str(out_dir)}

    @app.post("/api/open-output-dir")
    async def api_open_output_dir() -> dict[str, str]:
        settings = app_storage.get_settings()
        out_dir = Path(settings.output_dir).expanduser()
        _open_in_file_manager(out_dir, select_file=False)
        return {"opened": str(out_dir)}

    @app.post("/api/update-ytdlp")
    async def api_update_ytdlp() -> dict[str, Any]:
        if is_frozen():
            return {
                "status": "portable",
                "message": (
                    "You are running the standalone portable build (yt-dlp "
                    f"{get_yt_dlp_version()}). Rebuild or download a newer portable release to update yt-dlp."
                ),
                "current_version": get_yt_dlp_version(),
            }

        def _upgrade() -> tuple[int, str]:
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            output = (proc.stdout or "") + "\n" + (proc.stderr or "")
            return proc.returncode, output.strip()

        code, output = await asyncio.to_thread(_upgrade)
        if code != 0:
            raise HTTPException(status_code=500, detail=f"Update failed: {output[-400:]}")
        return {
            "status": "updated",
            "message": "yt-dlp updated. Restart the app if a newer version was installed.",
            "current_version": get_yt_dlp_version(),
        }

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
