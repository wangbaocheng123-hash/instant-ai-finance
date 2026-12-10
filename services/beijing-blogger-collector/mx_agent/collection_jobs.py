"""Durable owner-requested video jobs, separate from the delivery outbox."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .collection_errors import ERROR_MESSAGES, error_message, failure_code
from .single_video import WORK_PATH_PATTERN, VideoLinkError


def now() -> str:
    return datetime.now(UTC).isoformat()


class CollectionJobs:
    def __init__(self, path: Path, execute: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.path = path
        self.execute = execute
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS collection_jobs (
                    id TEXT PRIMARY KEY, creator_id TEXT NOT NULL, video_url TEXT NOT NULL,
                    source_work_id TEXT NOT NULL DEFAULT '', options TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                    failure_code TEXT NOT NULL DEFAULT '', local_video_id INTEGER NOT NULL DEFAULT 0,
                    queued_at TEXT NOT NULL, started_at TEXT NOT NULL DEFAULT '',
                    finished_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS collection_jobs_active_link
                    ON collection_jobs(creator_id, video_url) WHERE state IN ('queued', 'running');
                CREATE TABLE IF NOT EXISTS collection_submissions (
                    creator_id TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    receipt TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(creator_id, request_id)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        # Never automatically re-download a job whose previous outcome is unknown.
        with self.connect() as db:
            db.execute("UPDATE collection_jobs SET state='failed', failure_code='task_interrupted', finished_at=?, updated_at=? WHERE state='running'", (now(), now()))
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="collector-video-queue", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def join(self, timeout: float) -> None:
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)

    def enqueue(
        self, creator_id: str, urls: list[str], options: dict[str, Any], *, request_id: str = "",
    ) -> dict[str, Any]:
        added, duplicates = [], []
        fingerprint = hashlib.sha256(json.dumps([urls, options], sort_keys=True).encode()).hexdigest()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if request_id:
                cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat()
                db.execute("DELETE FROM collection_submissions WHERE created_at < ?", (cutoff,))
                saved = db.execute(
                    "SELECT fingerprint, receipt FROM collection_submissions WHERE creator_id=? AND request_id=?",
                    (creator_id, request_id),
                ).fetchone()
                if saved:
                    if saved["fingerprint"] != fingerprint:
                        raise VideoLinkError("该提交编号已有不同的任务设置，请查看队列。")
                    return json.loads(saved["receipt"])
            active = db.execute("SELECT COUNT(*) FROM collection_jobs WHERE state IN ('queued','running')").fetchone()[0]
            for url in urls:
                existing = db.execute("SELECT id FROM collection_jobs WHERE creator_id=? AND video_url=? AND state IN ('queued','running')", (creator_id, url)).fetchone()
                if existing:
                    duplicates.append(existing[0])
                    continue
                if active + len(added) >= 100:
                    raise VideoLinkError("队列最多等待100条，请等待部分任务完成后再添加；本批尚未加入。")
                job_id, timestamp = uuid.uuid4().hex, now()
                match = re.search(f"{WORK_PATH_PATTERN}$", url)
                db.execute("INSERT INTO collection_jobs (id,creator_id,video_url,source_work_id,options,queued_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                    (job_id, creator_id, url, match.group(2) if match else "", json.dumps(options), timestamp, timestamp))
                added.append(job_id)
            receipt = {
                "accepted": True, "creator_id": creator_id, "state": "queued",
                "added": len(added), "duplicates": len(duplicates), "job_ids": added + duplicates,
            }
            if request_id:
                db.execute(
                    "INSERT INTO collection_submissions VALUES (?,?,?,?,?)",
                    (creator_id, request_id, fingerprint, json.dumps(receipt), now()),
                )
        self._wake.set()
        return receipt

    def action(self, job_id: str, action: str) -> dict[str, Any]:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM collection_jobs WHERE id=?", (job_id,)).fetchone()
            if job is None:
                raise VideoLinkError("任务不存在，请刷新页面。")
            if action == "cancel":
                if job["state"] != "queued":
                    raise VideoLinkError("只能取消尚未开始的任务。")
                db.execute("UPDATE collection_jobs SET state='cancelled',finished_at=?,updated_at=? WHERE id=?", (now(), now(), job_id))
            else:
                if job["state"] not in {"failed", "partial", "cancelled"}:
                    raise VideoLinkError("这个任务无需重试或已在队列中。")
                active = db.execute("SELECT COUNT(*) FROM collection_jobs WHERE state IN ('queued','running')").fetchone()[0]
                if active >= 100:
                    raise VideoLinkError("队列已满，请稍后重试。")
                if db.execute("SELECT 1 FROM collection_jobs WHERE creator_id=? AND video_url=? AND state IN ('queued','running')", (job["creator_id"], job["video_url"])).fetchone():
                    raise VideoLinkError("同一链接已有等待或正在运行的任务。")
                # Retry reuses successfully saved media, even if the original was a refresh.
                options = json.loads(job["options"])
                options["redownload"] = False
                db.execute("UPDATE collection_jobs SET state='queued',failure_code='',queued_at=?,updated_at=?,started_at='',finished_at='',options=? WHERE id=?", (now(), now(), json.dumps(options), job_id))
        self._wake.set()
        return {"accepted": True, "job_id": job_id}

    def snapshot(self) -> dict[str, Any]:
        with self.connect() as db:
            counts = {row[0]: row[1] for row in db.execute("SELECT state,COUNT(*) FROM collection_jobs GROUP BY state")}
            rows = db.execute("SELECT * FROM collection_jobs ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, CASE WHEN state='queued' THEN queued_at END, updated_at DESC LIMIT 200").fetchall()
        jobs = []
        for row in rows:
            item = dict(row)
            options = json.loads(item.pop("options"))
            code = item["failure_code"]
            item["failure_code"] = code if code in ERROR_MESSAGES else ""
            item["message"] = error_message(code) if code else ""
            item["comment_collect_minutes"] = int(options.get("comment_collect_minutes", 3))
            item["videos_only"] = bool(options.get("videos_only"))
            item["redownload"] = bool(options.get("redownload"))
            jobs.append(item)
        return {"counts": counts, "jobs": jobs}

    def run_one(self) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM collection_jobs WHERE state='queued' ORDER BY queued_at,id LIMIT 1").fetchone()
            if row is None:
                return False
            db.execute("UPDATE collection_jobs SET state='running',attempts=attempts+1,started_at=?,updated_at=? WHERE id=?", (now(), now(), row["id"]))
        job = dict(row)
        job["options"] = json.loads(job["options"])
        try:
            result = self.execute(job)
            code = str(result.get("failure_code") or "")
            if self._stop.is_set():
                code = "task_interrupted"
            if code and code not in ERROR_MESSAGES:
                code = "collection_failed"
        except Exception as exc:
            code, result = failure_code(exc), {}
        local_id = max(0, int(result.get("local_video_id") or 0))
        state = ("partial" if local_id else "failed") if code else "succeeded"
        source_id = str(result.get("source_work_id") or job["source_work_id"])
        if not re.fullmatch(r"\d{15,22}", source_id):
            source_id = ""
        with self.connect() as db:
            db.execute("UPDATE collection_jobs SET state=?,failure_code=?,local_video_id=?,source_work_id=?,finished_at=?,updated_at=? WHERE id=?", (state,code,local_id,source_id,now(),now(),job["id"]))
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if self.run_one():
                    continue
            except Exception:
                # A DB failure must not spin or leak raw paths/SQL into the UI.
                pass
            self._wake.wait(2)
            self._wake.clear()
