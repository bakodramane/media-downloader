from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from backend.models import DownloadJob, SettingsModel
from backend.paths import get_app_dir, get_data_dir

PROJECT_ROOT = get_app_dir()
DEFAULT_DATA_DIR = get_data_dir()
DEFAULT_DOWNLOADS_DIR = Path.home() / "Downloads" / "MediaDownloader"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AppStorage:
    """Thread-safe SQLite persistence for app settings and download history."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or (DEFAULT_DATA_DIR / "app.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        self._recover_interrupted_jobs()

    def _recover_interrupted_jobs(self) -> None:
        """Mark any previously running jobs as failed on clean startup."""
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, payload FROM downloads").fetchall()
            for row in rows:
                data = json.loads(row["payload"])
                if data.get("status") in {"queued", "downloading", "processing"}:
                    data["status"] = "failed"
                    data["error"] = "Interrupted when app closed. Click Retry to resume."
                    data["speed"] = None
                    data["eta"] = None
                    data["updated_at"] = now
                    conn.execute(
                        "UPDATE downloads SET payload = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(data), now, row["id"]),
                    )
            conn.commit()

    def default_settings(self) -> SettingsModel:
        DEFAULT_DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        return SettingsModel(output_dir=str(DEFAULT_DOWNLOADS_DIR))

    def get_settings(self) -> SettingsModel:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = 'app_settings'"
            ).fetchone()
            if not row:
                defaults = self.default_settings()
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES ('app_settings', ?)",
                    (defaults.model_dump_json(),),
                )
                conn.commit()
                return defaults
            stored = json.loads(row["value"])
            defaults = self.default_settings().model_dump()
            defaults.update(stored)
            return SettingsModel(**defaults)

    def save_settings(self, settings: SettingsModel) -> SettingsModel:
        out_path = Path(settings.output_dir).expanduser()
        out_path.mkdir(parents=True, exist_ok=True)
        normalized = settings.model_copy(update={"output_dir": str(out_path)})
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('app_settings', ?)",
                (normalized.model_dump_json(),),
            )
            conn.commit()
        return normalized

    def upsert_job(self, job: DownloadJob) -> None:
        payload = job.model_dump_json()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO downloads (id, payload, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (job.id, payload, job.created_at, job.updated_at),
            )
            conn.commit()

    def get_job(self, job_id: str) -> Optional[DownloadJob]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM downloads WHERE id = ?", (job_id,)
            ).fetchone()
            if not row:
                return None
            return DownloadJob(**json.loads(row["payload"]))

    def list_jobs(self, limit: int = 200) -> list[DownloadJob]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM downloads ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [DownloadJob(**json.loads(row["payload"])) for row in rows]

    def delete_job(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM downloads WHERE id = ?", (job_id,))
            conn.commit()
            return cur.rowcount > 0

    def clear_finished_jobs(self) -> int:
        removed = 0
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, payload FROM downloads").fetchall()
            to_delete = [
                row["id"]
                for row in rows
                if json.loads(row["payload"]).get("status")
                in {"completed", "failed", "cancelled"}
            ]
            for jid in to_delete:
                conn.execute("DELETE FROM downloads WHERE id = ?", (jid,))
                removed += 1
            conn.commit()
        return removed
