from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import deque
from typing import Any, AsyncIterator, Callable, Optional

from backend.downloader import (
    DownloadCancelledError,
    detect_platform,
    execute_download,
    validate_url,
)
from backend.models import DownloadJob, DownloadRequest, SettingsModel
from backend.storage import AppStorage, utc_now_iso


DownloadRunner = Callable[
    [
        DownloadJob,
        SettingsModel,
        threading.Event,
        Callable[[dict[str, Any]], None],
        Callable[[str], None],
        Callable[[dict[str, Any]], None],
    ],
    dict[str, Any],
]


class DownloadQueueManager:
    """Manages bounded concurrent downloads, cancellation, retries, and SSE events."""

    def __init__(
        self,
        storage: AppStorage,
        runner: DownloadRunner = execute_download,
    ) -> None:
        self.storage = storage
        self.runner = runner
        self._jobs: dict[str, DownloadJob] = {
            job.id: job for job in storage.list_jobs(limit=500)
        }
        self._pending: deque[str] = deque()
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._last_broadcast: dict[str, float] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        loop = asyncio.get_running_loop()
        self._loop = loop
        return loop

    def list_jobs(self) -> list[DownloadJob]:
        return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def get_job(self, job_id: str) -> Optional[DownloadJob]:
        return self._jobs.get(job_id)

    def _broadcast(self, event: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def _broadcast_job(self, job: DownloadJob, persist: bool = True) -> None:
        if persist:
            self.storage.upsert_job(job)
        self._broadcast({"type": "job_update", "job": job.model_dump()})

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        self._ensure_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=250)
        self._subscribers.add(queue)
        try:
            yield {
                "type": "snapshot",
                "jobs": [j.model_dump() for j in self.list_jobs()],
            }
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield event
                except asyncio.TimeoutError:
                    yield {"type": "heartbeat", "ts": utc_now_iso()}
        finally:
            self._subscribers.discard(queue)

    async def enqueue(self, req: DownloadRequest) -> DownloadJob:
        self._ensure_loop()
        cleaned_url = validate_url(req.url)
        now = utc_now_iso()
        job = DownloadJob(
            id=uuid.uuid4().hex[:12],
            url=cleaned_url,
            title=(req.title_hint or cleaned_url).strip(),
            platform=(req.platform_hint or detect_platform(cleaned_url)).strip(),
            thumbnail=req.thumbnail_hint,
            mode=req.mode,
            quality=req.quality,
            output_format=req.output_format,
            subtitles=req.subtitles,
            subtitle_lang=req.subtitle_lang,
            start_time=req.start_time,
            end_time=req.end_time,
            embed_thumbnail=req.embed_thumbnail,
            embed_metadata=req.embed_metadata,
            cookies_from_browser=req.cookies_from_browser,
            output_dir=req.output_dir,
            status="queued",
            progress=0.0,
            created_at=now,
            updated_at=now,
        )
        self._jobs[job.id] = job
        self._pending.append(job.id)
        self._broadcast_job(job, persist=True)
        self._dispatch()
        return job

    async def enqueue_batch(self, items: list[DownloadRequest]) -> list[DownloadJob]:
        jobs: list[DownloadJob] = []
        for item in items:
            jobs.append(await self.enqueue(item))
        return jobs

    async def retry_job(self, job_id: str) -> DownloadJob:
        self._ensure_loop()
        job = self._jobs.get(job_id)
        if not job:
            raise KeyError("Download job not found.")
        if job.status in {"queued", "downloading", "processing"}:
            return job

        job.status = "queued"
        job.progress = 0.0
        job.speed = None
        job.eta = None
        job.error = None
        job.updated_at = utc_now_iso()
        self._pending.append(job.id)
        self._broadcast_job(job, persist=True)
        self._dispatch()
        return job

    async def cancel_or_delete(self, job_id: str) -> dict[str, Any]:
        self._ensure_loop()
        job = self._jobs.get(job_id)
        if not job:
            raise KeyError("Download job not found.")

        if job.status == "queued":
            try:
                self._pending.remove(job_id)
            except ValueError:
                pass
            job.status = "cancelled"
            job.error = "Cancelled before starting."
            job.updated_at = utc_now_iso()
            self._broadcast_job(job, persist=True)
            return {"action": "cancelled", "job": job.model_dump()}

        if job.status in {"downloading", "processing"}:
            cancel_ev = self._cancel_events.get(job_id)
            if cancel_ev:
                cancel_ev.set()
            job.status = "cancelled"
            job.speed = None
            job.eta = None
            job.error = "Cancelled by user."
            job.updated_at = utc_now_iso()
            self._broadcast_job(job, persist=True)
            return {"action": "cancelled", "job": job.model_dump()}

        # Already finished / failed / cancelled -> delete from history
        self._jobs.pop(job_id, None)
        self.storage.delete_job(job_id)
        self._broadcast({"type": "job_deleted", "id": job_id})
        return {"action": "deleted", "id": job_id}

    async def clear_finished(self) -> int:
        self._ensure_loop()
        removed = self.storage.clear_finished_jobs()
        to_remove = [
            jid
            for jid, j in self._jobs.items()
            if j.status in {"completed", "failed", "cancelled"}
        ]
        for jid in to_remove:
            self._jobs.pop(jid, None)
        self._broadcast({"type": "jobs_cleared"})
        return removed

    def on_settings_updated(self) -> None:
        if self._loop and not self._loop.is_closed():
            self._dispatch()

    def _dispatch(self) -> None:
        settings = self.storage.get_settings()
        max_conc = max(1, settings.max_concurrent)
        while len(self._active_tasks) < max_conc and self._pending:
            job_id = self._pending.popleft()
            job = self._jobs.get(job_id)
            if not job or job.status != "queued":
                continue
            task = asyncio.create_task(self._run_job(job_id))
            self._active_tasks[job_id] = task

    async def _run_job(self, job_id: str) -> None:
        loop = self._ensure_loop()
        job = self._jobs.get(job_id)
        if not job:
            self._active_tasks.pop(job_id, None)
            return

        cancel_event = threading.Event()
        self._cancel_events[job_id] = cancel_event

        job.status = "downloading"
        job.progress = 0.0
        job.error = None
        job.updated_at = utc_now_iso()
        self._broadcast_job(job, persist=True)

        settings = self.storage.get_settings()

        def handle_progress(payload: dict[str, Any]) -> None:
            now_mono = time.monotonic()
            last = self._last_broadcast.get(job_id, 0.0)
            if now_mono - last < 0.15:
                return
            self._last_broadcast[job_id] = now_mono

            def _apply() -> None:
                cur = self._jobs.get(job_id)
                if not cur or cur.status in {"cancelled", "completed", "failed"}:
                    return
                cur.progress = payload.get("progress", cur.progress)
                cur.speed = payload.get("speed")
                cur.eta = payload.get("eta")
                cur.downloaded_bytes = payload.get("downloaded_bytes")
                cur.total_bytes = payload.get("total_bytes")
                cur.updated_at = utc_now_iso()
                self._broadcast_job(cur, persist=False)

            loop.call_soon_threadsafe(_apply)

        def handle_stage(stage: str) -> None:
            def _apply() -> None:
                cur = self._jobs.get(job_id)
                if not cur or cur.status in {"cancelled", "completed", "failed"}:
                    return
                if stage == "processing":
                    cur.status = "processing"
                    cur.progress = max(cur.progress, 99.0)
                    cur.speed = None
                    cur.eta = None
                    cur.updated_at = utc_now_iso()
                    self._broadcast_job(cur, persist=True)

            loop.call_soon_threadsafe(_apply)

        def handle_metadata(meta: dict[str, Any]) -> None:
            def _apply() -> None:
                cur = self._jobs.get(job_id)
                if not cur:
                    return
                if meta.get("title"):
                    cur.title = str(meta["title"])
                if meta.get("thumbnail"):
                    cur.thumbnail = str(meta["thumbnail"])
                if meta.get("platform"):
                    cur.platform = str(meta["platform"])
                cur.updated_at = utc_now_iso()
                self._broadcast_job(cur, persist=True)

            loop.call_soon_threadsafe(_apply)

        try:
            result = await asyncio.to_thread(
                self.runner,
                job.model_copy(),
                settings,
                cancel_event,
                handle_progress,
                handle_stage,
                handle_metadata,
            )
            cur = self._jobs.get(job_id)
            if cur and cur.status != "cancelled":
                cur.status = "completed"
                cur.progress = 100.0
                cur.speed = None
                cur.eta = 0
                cur.filepath = result.get("filepath")
                cur.filename = result.get("filename")
                cur.filesize = result.get("filesize")
                cur.updated_at = utc_now_iso()
                self._broadcast_job(cur, persist=True)
        except DownloadCancelledError:
            cur = self._jobs.get(job_id)
            if cur:
                cur.status = "cancelled"
                cur.speed = None
                cur.eta = None
                cur.error = "Cancelled by user."
                cur.updated_at = utc_now_iso()
                self._broadcast_job(cur, persist=True)
        except Exception as exc:
            cur = self._jobs.get(job_id)
            if cur and cur.status != "cancelled":
                cur.status = "failed"
                cur.speed = None
                cur.eta = None
                cur.error = str(exc)
                cur.updated_at = utc_now_iso()
                self._broadcast_job(cur, persist=True)
        finally:
            self._cancel_events.pop(job_id, None)
            self._active_tasks.pop(job_id, None)
            self._last_broadcast.pop(job_id, None)
            self._dispatch()

    async def shutdown(self) -> None:
        for ev in self._cancel_events.values():
            ev.set()
        tasks = list(self._active_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
