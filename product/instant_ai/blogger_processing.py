"""Push-triggered post-processing for ordinary blogger transfers.

Beijing remains the only collector. Verified transfer and audio attachment
callbacks enqueue local processing without polling for new source content.
"""
from __future__ import annotations

import hashlib
import json
import re
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from . import blogger_recording_asr, doubao_asr, model_mr_keywords, model_mr_titles
from .blogger_library import BLOGGER_LIBRARY, BloggerLibrary, _canonical_creator_id
from .model_mr_metadata import clean_keyword_info, keyword_revision
from .model_mr_processing import PROVIDER_LOCK
from .asr_audio import ASR_AUDIO_STORES


DAILY_CALL_LIMIT = 20
MAX_VIDEO_SECONDS = 30 * 60
AUTO_POLICY_VERSION = 1
ASR_ONLY_KINDS = {"asr", "audio_asr"}
# One owner-authorized continuation, bound to the exact reviewed attempt and audio digest.
APPROVED_AUDIO_RETRY_DIGEST = "e52f5eb15b88bdbe2e2ee092292d7de42c2b42e4605f382664a79cf676d74964"
APPROVED_AUDIO_RETRY_EXPIRES = 1797292800
# Owner-approved enrollment for one verified creator and test work.
APPROVED_CREATOR_HANDOFF = "dd4e981a5cc658d403e89804a0707100d889162ba78979863ea1cab7a00b3e88"
APPROVED_CREATOR_HANDOFF_EXPIRES = 1797436800
MESSAGES = {
    "queued": "等待串行处理",
    "running": "处理中",
    "done": "处理完成",
    "configuration": "缺少豆包配置；尚未发起本阶段付费调用",
    "review": "处理未完成，请核对调用记录；没有自动重试",
    "quota": "今日20次调用额度已用完，等待次日",
    "conflict": "原文或关键词已变化，结果未覆盖；请重新查看",
}


class BloggerProcessor:
    def __init__(self, library: BloggerLibrary = BLOGGER_LIBRARY):
        self.library = library
        self.path = library.root / "database" / "blogger_processing.sqlite3"
        self._worker_active = False
        self._worker_last_seen = 0

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings(
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    failures INTEGER NOT NULL DEFAULT 0,
                    enabled_since INTEGER NOT NULL DEFAULT 0,
                    last_reconciled INTEGER NOT NULL DEFAULT 0,
                    policy_version INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO settings(id,enabled) VALUES(1,1);
                CREATE TABLE IF NOT EXISTS jobs(
                    id INTEGER PRIMARY KEY, dedupe TEXT UNIQUE NOT NULL,
                    work_key TEXT NOT NULL, kind TEXT NOT NULL,
                    automatic INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                    phase TEXT NOT NULL DEFAULT 'asr', revision TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL DEFAULT '{}', updated INTEGER NOT NULL,
                    creator_id TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS creator_automation(
                    creator_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL,
                    enabled_since INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calls(
                    id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL,
                    phase TEXT NOT NULL, day TEXT NOT NULL
                );
                """
            )
            connection.execute("BEGIN IMMEDIATE")
            if "creator_id" not in {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}:
                connection.execute("ALTER TABLE jobs ADD COLUMN creator_id TEXT NOT NULL DEFAULT ''")
            setting_columns = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(settings)")
            }
            if "enabled_since" not in setting_columns:
                connection.execute(
                    "ALTER TABLE settings ADD COLUMN enabled_since INTEGER NOT NULL DEFAULT 0"
                )
            if "last_reconciled" not in setting_columns:
                connection.execute(
                    "ALTER TABLE settings ADD COLUMN last_reconciled INTEGER NOT NULL DEFAULT 0"
                )
            if "policy_version" not in setting_columns:
                connection.execute(
                    "ALTER TABLE settings ADD COLUMN policy_version INTEGER NOT NULL DEFAULT 0"
                )
            # v1 makes post-processing the default for future pushed arrivals.
            # The migration boundary is "now", so no historical transfer is
            # silently billed. Once migrated, an owner's pause remains intact.
            migration_boundary = int(time.time())
            migrating = bool(
                connection.execute(
                    "SELECT policy_version<? FROM settings WHERE id=1",
                    (AUTO_POLICY_VERSION,),
                ).fetchone()[0]
            )
            connection.execute(
                "UPDATE settings SET enabled=1,enabled_since=?,last_reconciled=0,policy_version=? "
                "WHERE policy_version<?",
                (migration_boundary, AUTO_POLICY_VERSION, AUTO_POLICY_VERSION),
            )
            if migrating:
                connection.execute(
                    "UPDATE jobs SET state='review',updated=? WHERE automatic=1 "
                    "AND state IN ('queued','quota','configuration') AND updated<?",
                    (migration_boundary, migration_boundary),
                )
            connection.commit()
            with connection:
                yield connection
        finally:
            connection.close()

    def status(self) -> dict[str, Any]:
        # Merely opening the page must not create queue state.
        creator_automation = {}
        if not self.path.exists():
            enabled, failures, enabled_since, items = True, 0, 0, []
            persisted_counts: dict[str, int] = {}
        else:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
                connection.row_factory = sqlite3.Row
                setting_columns = {
                    str(row[1]) for row in connection.execute("PRAGMA table_info(settings)")
                }
                setting_fields = ["enabled", "failures"]
                setting_fields.extend(
                    name for name in ("enabled_since", "last_reconciled") if name in setting_columns
                )
                setting = connection.execute(
                    f"SELECT {','.join(setting_fields)} FROM settings WHERE id=1"
                ).fetchone()
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='creator_automation'"
                ).fetchone():
                    creator_automation = {
                        row["creator_id"]: bool(row["enabled"])
                        for row in connection.execute("SELECT creator_id,enabled FROM creator_automation")
                    }
                enabled, failures = bool(setting["enabled"]), int(setting["failures"])
                enabled_since = int(setting["enabled_since"]) if "enabled_since" in setting.keys() else 0
                rows = connection.execute(
                    "SELECT id,work_key,kind,automatic,state,phase,updated,result "
                    "FROM jobs ORDER BY id DESC LIMIT 30"
                ).fetchall()
                items = [dict(row) for row in rows]
                for item in items:
                    result = json.loads(item.pop("result") or "{}")
                    item.update(self._safe_error(result.get("last_error")))
                    item["asr_progress"] = self._asr_progress(result, item)
                persisted_counts = {
                    str(row["state"]): int(row["count"])
                    for row in connection.execute(
                        "SELECT state,count(*) AS count FROM jobs GROUP BY state"
                    )
                }
        labels = self.library.processing_labels([str(item["work_key"]) for item in items])
        for item in items:
            item.update(labels.get(str(item["work_key"]), {}))
            item.setdefault("title", "作品资料待刷新")
            item.setdefault("creator_name", "博主待确认")
            item["automatic"] = bool(item["automatic"])
            item["mode"] = "自动处理" if item["automatic"] else "手动补做"
            item["message"] = MESSAGES.get(str(item["state"]), "状态待确认")
            if item["state"] == "review" and item.get("error_message"):
                item["message"] = item["error_message"]
            item["steps"] = self._step_status(item)
        state_counts = {
            state: persisted_counts.get(state, 0)
            for state in ("queued", "running", "done", "configuration", "review", "quota", "conflict")
        }
        return {
            "enabled": enabled,
            "failures": failures,
            "enabled_since": enabled_since,
            "creator_automation": creator_automation,
            "arrival_mode": "push_callback_only",
            "worker_running": self._worker_active,
            "worker_last_seen": self._worker_last_seen,
            "daily_call_limit": DAILY_CALL_LIMIT,
            "max_video_minutes": MAX_VIDEO_SECONDS // 60,
            "speech_configured": doubao_asr.is_configured(),
            "keywords_configured": model_mr_keywords.is_configured(),
            "summary": {**state_counts, "total": sum(persisted_counts.values())},
            "items": items,
        }

    @staticmethod
    def _step_status(job: dict[str, Any]) -> dict[str, dict[str, str]]:
        """Project a job state into the two owner-visible pipeline steps."""
        state = str(job.get("state") or "queued")
        kind = str(job.get("kind") or "arrival")
        phase = "keywords" if kind == "keywords" else str(job.get("phase") or "asr")
        current = {
            "queued": "queued",
            "running": "running",
            "configuration": "blocked",
            "review": "review",
            "quota": "waiting",
            "conflict": "review",
        }.get(state, "waiting")
        if kind in ASR_ONLY_KINDS:
            return {
                "asr": {"state": "done" if state == "done" else current,
                        "message": "识别结果待核对保存" if state == "done" else BloggerProcessor._asr_step_message(job)},
                "keywords": {"state": "skipped", "message": "本次只识别原文"},
            }
        if kind == "keywords":
            return {
                "asr": {"state": "skipped", "message": "使用已有视频原文"},
                "keywords": {
                    "state": "done" if state == "done" else current,
                    "message": "已完成" if state == "done" else MESSAGES.get(state, "等待处理"),
                },
            }
        if state == "done" or phase == "complete":
            return {
                "asr": {"state": "done", "message": "已完成或复用已有原文"},
                "keywords": {"state": "done", "message": "已完成或复用已有关键词"},
            }
        if phase == "keywords":
            return {
                "asr": {"state": "done", "message": "已完成或复用已有原文"},
                "keywords": {"state": current, "message": MESSAGES.get(state, "等待处理")},
            }
        return {
            "asr": {"state": current, "message": BloggerProcessor._asr_step_message(job)},
            "keywords": {"state": "waiting", "message": "等待视频原文"},
        }

    @staticmethod
    def _asr_progress(result: dict[str, Any], job: dict[str, Any]) -> dict[str, int]:
        parts = result.get("asr_batch", {}).get("parts", [])
        running = job["state"] == "running" and job["phase"] == "asr"
        started = int(result.get("asr_started_at") or 0) if running else 0
        return {
            "total": len(parts),
            "complete": sum(part.get("state") == "done" for part in parts),
            "provider_queue": sum(part.get("state") == "provider_queue" for part in parts),
            "recognizing": sum(part.get("state") == "recognizing" for part in parts),
            "query_retry": sum(part.get("state") == "query_retry" for part in parts),
            "elapsed_seconds": max(0, int(time.time()) - started) if started else 0,
        }

    @staticmethod
    def _asr_step_message(job: dict[str, Any]) -> str:
        state = job.get("state")
        if state != "running":
            return str(job.get("error_message") or MESSAGES.get(state, "等待处理"))
        progress = job.get("asr_progress") or {}
        total, complete = progress.get("total", 0), progress.get("complete", 0)
        if not total:
            return "正在准备音频或查询已有识别请求。"
        message = f"已完成 {complete}/{total} 段"
        for key, label in (("provider_queue", "豆包排队"), ("recognizing", "豆包识别中"), ("query_retry", "查询暂未连通")):
            if count := progress.get(key, 0):
                message += f" · {label} {count} 段"
        if minutes := progress.get("elapsed_seconds", 0) // 60:
            message += f" · 已等 {minutes} 分钟"
        return message

    def set_enabled(self, enabled: bool, creator_id: object = None) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError("自动处理开关必须为布尔值。")
        if creator_id is not None:
            canonical = _canonical_creator_id(creator_id)
            if canonical is None or self.library.creator_works(canonical) is None:
                raise ValueError("博主不存在。")
            with self.db() as connection:
                connection.execute(
                    "INSERT INTO creator_automation(creator_id,enabled,enabled_since) VALUES(?,?,?) "
                    "ON CONFLICT(creator_id) DO UPDATE SET enabled=excluded.enabled, "
                    "enabled_since=CASE WHEN enabled<>excluded.enabled THEN excluded.enabled_since ELSE enabled_since END",
                    (canonical, int(enabled), int(time.time())),
                )
                if enabled:
                    connection.execute("UPDATE settings SET failures=0 WHERE id=1")
            return self.status()
        with self.db() as connection:
            current = bool(connection.execute("SELECT enabled FROM settings WHERE id=1").fetchone()[0])
            if enabled and not current:
                connection.execute(
                    "UPDATE settings SET enabled=1,failures=0,enabled_since=?,last_reconciled=0 WHERE id=1",
                    (int(time.time()),),
                )
            else:
                connection.execute(
                    "UPDATE settings SET enabled=?,failures=0 WHERE id=1",
                    (int(enabled),),
                )
        return self.status()

    def enqueue_transfer(self, transfer_id: str) -> None:
        arrival = self.library.processing_arrival(transfer_id)
        if not arrival:
            return
        work_key = arrival["work_key"]
        creator_id = arrival["creator_id"]
        approval = hashlib.sha256(f"blogger-arrival-handoff/v1\n{creator_id}\n{work_key}".encode()).hexdigest()
        now = int(time.time())
        with self.db() as connection:
            if now <= APPROVED_CREATOR_HANDOFF_EXPIRES and approval == APPROVED_CREATOR_HANDOFF:
                connection.execute(
                    "INSERT OR IGNORE INTO creator_automation(creator_id,enabled,enabled_since) VALUES(?,1,?)",
                    (creator_id, now),
                )
            enabled = connection.execute(
                "SELECT COALESCE(c.enabled,s.enabled) FROM settings s "
                "LEFT JOIN creator_automation c ON c.creator_id=? WHERE s.id=1",
                (creator_id,),
            ).fetchone()[0]
            if not enabled:
                return
        self._enqueue(
            work_key,
            f"arrival:{work_key}:{arrival['media_hash']}",
            "arrival",
            True,
            "",
            creator_id=creator_id,
        )

    def enqueue_audio(self, work_key: str, media_hash: str) -> None:
        """Queue only the verified companion recording supplied by the receiver."""
        with self.db() as connection:
            if not connection.execute("SELECT enabled FROM settings WHERE id=1").fetchone()[0]:
                return
        if not self.library.saved_transcription(work_key):
            self._enqueue(work_key, f"audio-asr:{work_key}:{media_hash}", "audio_asr", True, "")

    @staticmethod
    def _safe_error(value: Any) -> dict[str, str]:
        value = value if isinstance(value, dict) else {}
        code = str(value.get("code") or "")
        labels = {
            "duration_limit": f"上次因时长超限停在音频提取。当前每条最长 {MAX_VIDEO_SECONDS // 60} 分钟。",
            "extract_failed": "音频提取失败或超时，未提交识别。",
            "request_timeout": "语音接口连接超时；任务保留，未自动重新提交。",
            "result_timeout": "识别等待超时；任务保留，核对后继续查询。",
            "submit_rejected": "识别提交被拒绝，请核对提供器权限或音频读取。",
            "submit_unconfirmed": "豆包未确认是否接受任务，核对后可继续查询原请求。",
            "recognition_rejected": "提供器识别失败，请核对任务记录。",
            "asr_media_changed": "媒体文件已变化，已保留旧分段结果。",
            "no_speech": "音频中未识别到人声。",
            "asr_failed": "语音识别未完成，请核对任务；没有自动重试。",
            "keywords_failed": "关键词处理未完成；已有原文保留，没有自动重试。",
        }
        if re.fullmatch(r"http_[45]\d{2}", code):
            message = f"语音接口返回HTTP {code[5:]}；请核对服务权限或限流状态。"
        else:
            message = labels.get(code, "")
            code = code if code in labels else ""
        stage = str(value.get("stage") or "")
        provider_code = str(value.get("provider_code") or "")
        provider_code = provider_code if provider_code.isdigit() and len(provider_code) <= 12 else ""
        if code == "recognition_rejected" and stage == "query":
            message = {
                "55001010": "豆包识别耗时过长，已结束本次任务。核对后可分段重试。",
                "55001011": "豆包排队时间过长，已结束本次任务。核对后可重试。",
            }.get(provider_code, message)
        if message and provider_code:
            message += f"（服务码 {provider_code}）"
        return {"error_code": code, "error_message": message,
                "provider_code": provider_code,
                "error_stage": stage if stage in {"extract", "submit", "query", "asr", "keywords"} else ""}

    def work_status(self, work_key: str) -> dict[str, Any]:
        """Read only one work's safe diagnostic metadata, never ASR text/URLs."""
        if not self.path.exists() or not self.library._valid_work_key(work_key):
            return {"state": "not_requested"}
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT id,kind,state,phase,updated,result FROM jobs WHERE work_key=? ORDER BY id DESC LIMIT 1", (work_key,)).fetchone()
        if row is None:
            return {"state": "not_requested", "note": "旧版直接识别请求未记录在后台队列中。"}
        value = dict(row)
        cached = json.loads(value.pop("result") or "{}")
        value.update(self._safe_error(cached.get("last_error")))
        value["has_cached_asr"] = bool(cached.get("asr_text"))
        parts = cached.get("asr_batch", {}).get("parts", [])
        previous = cached.get("asr_task") or {}
        value["has_remote_task"] = bool(previous.get("task_id") or any(part.get("task_id") for part in parts))
        value["asr_progress"] = self._asr_progress(cached, value)
        if value["state"] == "review" and not value["error_code"]:
            value["note"] = "旧任务未保留具体失败原因，不能据此断定时长或上游错误。"
        return value

    def request_transcription(self, work_key: str) -> dict[str, Any]:
        self.library.processing_detail(work_key)
        saved = self.library.saved_transcription(work_key)
        if saved:
            return {**saved, "state": "done"}
        candidate = self.library.processing_candidate(work_key)
        if candidate is None:
            audio = self.library.companion_audio_asset(work_key)
            if audio is None:
                raise ValueError("这条作品没有已完成传输的可识别音频或视频。")
            return self._enqueue(
                work_key, f"audio-asr:{work_key}:{audio[1]}", "audio_asr", False, "",
                resume_configuration=doubao_asr.is_configured(), promote_manual=True,
            )
        with self.db() as db:
            existing = db.execute("SELECT id,state FROM jobs WHERE work_key=? AND phase='asr' AND state IN ('queued','running','review','quota','configuration') AND (automatic=0 OR state IN ('running','review')) ORDER BY id DESC LIMIT 1", (work_key,)).fetchone()
        if existing:
            return {"ok": True, "job_id": existing["id"], "state": existing["state"], "message": MESSAGES[existing["state"]]}
        return self._enqueue(work_key, f"asr:{work_key}:{candidate['media_hash']}", "asr", False, "",
                             resume_configuration=doubao_asr.is_configured())

    def request_pipeline(self, work_key: str) -> dict[str, Any]:
        """Explicitly repair ASR and keyword extraction for one selected work."""
        detail = self.library.processing_detail(work_key)
        candidate = self.library.processing_candidate(work_key)
        if candidate is None:
            raise ValueError("这条作品没有已完成传输的可识别视频。")
        text = str(detail.get("video_text", {}).get("text") or "").strip()
        info = clean_keyword_info(detail.get("keyword_info"), detail.get("keywords"))
        title_context = self.library.title_generation_context(work_key)
        if (
            text
            and (info["keywords"] or info["confirmed_at"] or info["schema_version"])
            and not title_context["needs_title"]
        ):
            return {"ok": True, "state": "done", "message": "原文和关键词均已存在，没有调用 API"}
        return self._enqueue(
            work_key,
            f"arrival:{work_key}:{candidate['media_hash']}",
            "pipeline",
            False,
            "",
            resume_configuration=(bool(text) or doubao_asr.is_configured())
            and model_mr_keywords.is_configured(),
            promote_manual=True,
        )

    def request_keywords(self, work_key: str, revision: str) -> dict[str, Any]:
        detail = self.library.processing_detail(work_key)
        text = str(detail.get("video_text", {}).get("text") or "")
        if not text.strip():
            raise ValueError("请先保存视频原文，再提炼关键词。")
        current_revision = str(detail.get("keyword_revision") or "")
        if revision != current_revision:
            raise ValueError("关键词已变化，请刷新详情后重试。")
        info = clean_keyword_info(detail.get("keyword_info"), detail.get("keywords"))
        title_context = self.library.title_generation_context(work_key)
        if (
            info.get("source_hash") == model_mr_keywords.source_hash(text)
            and info["schema_version"] == model_mr_keywords.SCHEMA_VERSION
            and not title_context["needs_title"]
        ):
            return {"ok": True, "state": "done", "message": "原文未变化，沿用已保存关键词，没有调用 API"}
        return self._enqueue(
            work_key,
            f"keywords:{work_key}:{model_mr_keywords.source_hash(text)}:"
            f"{model_mr_keywords.SCHEMA_VERSION}:{int(title_context['needs_title'])}:{revision}",
            "keywords",
            False,
            revision,
            resume_configuration=model_mr_keywords.is_configured(),
        )

    def _enqueue(
        self,
        work_key: str,
        dedupe: str,
        kind: str,
        automatic: bool,
        revision: str,
        *,
        resume_configuration: bool = False,
        promote_manual: bool = False,
        creator_id: str = "",
    ) -> dict[str, Any]:
        self.library.processing_detail(work_key)
        phase = "keywords" if kind == "keywords" else "asr"
        with self.db() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO jobs(dedupe,work_key,kind,automatic,phase,revision,updated,creator_id) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (dedupe, work_key, kind, int(automatic), phase, revision, int(time.time()), creator_id),
            )
            if creator_id:
                connection.execute(
                    "UPDATE jobs SET creator_id=? WHERE dedupe=? AND automatic=1 AND creator_id=''",
                    (creator_id, dedupe),
                )
            row = connection.execute(
                "SELECT id,state,automatic FROM jobs WHERE dedupe=?", (dedupe,)
            ).fetchone()
            if promote_manual and bool(row["automatic"]):
                connection.execute(
                    "UPDATE jobs SET automatic=0,updated=? WHERE id=?",
                    (int(time.time()), row["id"]),
                )
            if resume_configuration and row["state"] == "configuration":
                # Repeating this paid keyword POST is an explicit owner action.
                # A known pre-call configuration stop is safe to resume after
                # configuration recovery; ambiguous review jobs and automatic
                # arrival jobs keep their separate confirmation boundaries.
                connection.execute(
                    "UPDATE jobs SET state='queued',updated=? WHERE id=?",
                    (int(time.time()), row["id"]),
                )
                return {
                    "ok": True,
                    "job_id": row["id"],
                    "state": "queued",
                    "message": MESSAGES["queued"],
                }
            return {"ok": True, "job_id": row["id"], "state": row["state"], "message": MESSAGES[row["state"]]}

    def retry(self, job_id: int) -> dict[str, Any]:
        with self.db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT state,phase,result FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["state"] not in {"review", "configuration"}:
                raise ValueError("此任务不可重试；已完成结果不会重复调用。")
            result = json.loads(row["result"])
            if row["phase"] == "asr":
                error = self._safe_error(result.get("last_error"))
                if (error["error_stage"] == "query" and error["error_code"] == "recognition_rejected"
                        and error["provider_code"] in doubao_asr.TERMINAL_TIMEOUT_CODES):
                    # 0.39.0 recordings used one UUID. An explicit retry of a
                    # provider-confirmed terminal timeout can start the new plan.
                    result.pop("asr_task", None)
                for part in result.get("asr_batch", {}).get("parts", []):
                    if part.get("terminal_code") in doubao_asr.TERMINAL_TIMEOUT_CODES:
                        part.pop("terminal_code")
                        part.pop("task_id", None)
                        part.pop("state", None)
            connection.execute(
                "UPDATE jobs SET state='queued',automatic=0,result=?,updated=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), int(time.time()), job_id),
            )
        return {"ok": True, "message": "已按主人确认重新排队；已缓存的结果不会重复调用。"}

    def resume_approved_audio_retry(self) -> bool:
        """Consume the release's approval for one specific manual audio attempt."""
        now = int(time.time())
        if now >= APPROVED_AUDIO_RETRY_EXPIRES:
            return False
        with self.db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT id,updated,dedupe FROM jobs "
                "WHERE kind='audio_asr' AND automatic=0 AND state='review' AND phase='asr'"
            )
            for job in rows:
                identity = f"{job['id']}\n{job['updated']}\n{job['dedupe']}"
                if hashlib.sha256(identity.encode()).hexdigest() != APPROVED_AUDIO_RETRY_DIGEST:
                    continue
                stored = connection.execute("SELECT result FROM jobs WHERE id=?", (job["id"],)).fetchone()
                result = json.loads(stored["result"])
                error = self._safe_error(result.get("last_error"))
                if (
                    error["error_stage"] != "query"
                    or error["error_code"] != "recognition_rejected"
                    or error["provider_code"] not in doubao_asr.TERMINAL_TIMEOUT_CODES
                    or result.get("approved_audio_retry")
                    or not result.get("asr_batch", {}).get("parts")
                ):
                    return False
                result["approved_audio_retry"] = "pending"
                connection.execute(
                    "UPDATE jobs SET state='queued',result=?,updated=? WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), now, job["id"]),
                )
                return True
        return False

    def resume_configured_jobs(self) -> int:
        """Resume only known pre-call automatic stops after provider recovery."""
        if not doubao_asr.is_configured():
            return 0
        with self.db() as connection:
            cursor = connection.execute(
                "UPDATE jobs SET state='queued',updated=? WHERE automatic=1 AND state='configuration' "
                "AND (kind='audio_asr' OR ?) "
                "AND EXISTS (SELECT 1 FROM settings s LEFT JOIN creator_automation c ON c.creator_id=jobs.creator_id "
                "WHERE s.id=1 AND COALESCE(c.enabled,s.enabled)=1 AND jobs.updated>=COALESCE(c.enabled_since,s.enabled_since))",
                (int(time.time()), model_mr_keywords.is_configured()),
            )
            return max(0, int(cursor.rowcount))

    def _update(
        self,
        job_id: int,
        state: str,
        phase: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> None:
        with self.db() as connection:
            connection.execute("UPDATE jobs SET state=?,updated=? WHERE id=?", (state, int(time.time()), job_id))
            if phase is not None:
                connection.execute("UPDATE jobs SET phase=? WHERE id=?", (phase, job_id))
            if result is not None:
                connection.execute(
                    "UPDATE jobs SET result=? WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), job_id),
                )

    @staticmethod
    def _day() -> str:
        return datetime.now(timezone(timedelta(hours=8))).date().isoformat()

    def _reserve_or_wait(self, job_id: int, phase: str) -> str | None:
        with self.db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            automatic, enabled = connection.execute(
                "SELECT j.automatic,COALESCE(c.enabled,s.enabled) FROM jobs j CROSS JOIN settings s "
                "LEFT JOIN creator_automation c ON c.creator_id=j.creator_id WHERE j.id=? AND s.id=1",
                (job_id,),
            ).fetchone()
            if automatic and not enabled:
                return "queued"
            used = connection.execute("SELECT count(*) FROM calls WHERE day=?", (self._day(),)).fetchone()[0]
            if used >= DAILY_CALL_LIMIT:
                return "quota"
            connection.execute(
                "INSERT INTO calls(job_id,phase,day) VALUES(?,?,?)",
                (job_id, phase, self._day()),
            )
            return None

    def _reserve_call(self, job_id: int, phase: str) -> bool:
        blocked = self._reserve_or_wait(job_id, phase)
        if blocked:
            self._update(job_id, blocked)
        return blocked is None

    def process_one(self) -> bool:
        # Model Mr and ordinary bloggers share one provider lock and cannot bill concurrently.
        if not PROVIDER_LOCK.acquire(blocking=False):
            return False
        try:
            with self.db() as connection:
                connection.execute("BEGIN IMMEDIATE")
                enabled, failures = connection.execute("SELECT enabled,failures FROM settings WHERE id=1").fetchone()
                if connection.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone():
                    return False
                row = connection.execute(
                    "SELECT j.* FROM jobs j LEFT JOIN creator_automation c ON c.creator_id=j.creator_id "
                    "WHERE (j.state='queued' OR (j.state='quota' AND NOT EXISTS "
                    "(SELECT 1 FROM calls WHERE day=? GROUP BY day HAVING count(*)>=?))) "
                    "AND (j.automatic=0 OR (COALESCE(c.enabled,?)=1 AND ?<3)) ORDER BY j.id LIMIT 1",
                    (self._day(), DAILY_CALL_LIMIT, enabled, failures),
                ).fetchone()
                if row is None:
                    return False
                job = dict(row)
                connection.execute(
                    "UPDATE jobs SET state='running',updated=? WHERE id=?",
                    (int(time.time()), job["id"]),
                )
            self._run(job)
            return True
        finally:
            PROVIDER_LOCK.release()

    def _run(self, job: dict[str, Any]) -> None:
        job_id, work_key = int(job["id"]), str(job["work_key"])
        cached: dict[str, Any] = {}
        try:
            cached = json.loads(job["result"])
            cached.pop("last_error", None)
            detail = self.library.processing_detail(work_key)
            text = str(detail.get("video_text", {}).get("text") or "").strip()
            if job["kind"] in ASR_ONLY_KINDS:
                if not self.library.saved_transcription(work_key):
                    if not doubao_asr.is_configured():
                        self._update(job_id, "configuration", "asr")
                        return
                    result = {"text": cached["asr_text"], "engine": "doubao-recording-asr-2.0"} if cached.get("asr_text") else self._transcribe(job, cached)
                    if result is None:
                        return
                    self._cache_transcription(job_id, cached, result["text"])
                    self.library.store_transcription(work_key, result)
                self._finish(job_id)
                return
            if not text and job["kind"] in {"arrival", "pipeline"}:
                text = str(cached.get("asr_text") or "").strip()
                if not text:
                    text = next(
                        (
                            str(item.get("text") or "").strip()
                            for item in detail.get("transcripts", [])
                            if "doubao" in str(item.get("source") or "").lower() and item.get("text")
                        ),
                        "",
                    )
                if not text:
                    if not doubao_asr.is_configured():
                        self._update(job_id, "configuration", "asr")
                        return
                    self._update(job_id, "running", "asr")
                    result = self._transcribe(job, cached)
                    if result is None:
                        return
                    text = str(result.get("text") or "").strip()
                    if not text:
                        raise ValueError("empty text")
                    self._cache_transcription(job_id, cached, text)
                text = self.library.save_auto_video_text(work_key, text)

            detail = self.library.processing_detail(work_key)
            text = str(detail.get("video_text", {}).get("text") or "")
            info = clean_keyword_info(detail.get("keyword_info"), detail.get("keywords"))
            has_keywords = bool(info["keywords"] or info["confirmed_at"] or info["schema_version"])
            title_context = self.library.title_generation_context(work_key)
            if (
                job["kind"] in {"arrival", "pipeline"}
                and has_keywords
                and not title_context["needs_title"]
            ):
                self._finish(job_id)
                return
            current_revision = keyword_revision(info)
            saved_result = cached.get("keywords")
            if (
                job["kind"] == "keywords"
                and isinstance(saved_result, dict)
                and not info["edited_by_owner"]
                and saved_result.get("source_hash") == model_mr_keywords.source_hash(text)
                and all(
                    info.get(key) == saved_result.get(key)
                    for key in ("categories", "keywords", "model", "schema_version", "source_hash")
                )
                and not title_context["needs_title"]
            ):
                self._finish(job_id)
                return
            if job["kind"] == "keywords" and current_revision != job["revision"]:
                self._update(job_id, "conflict", "keywords")
                return
            if not text.strip():
                raise ValueError("missing original")
            result = cached.get("keywords")
            if result is None:
                if not model_mr_keywords.is_configured():
                    self._update(job_id, "configuration", "keywords")
                    return
                if len(text) > 60_000:
                    raise ValueError("original too long")
                self._update(job_id, "running", "keywords")
                job["phase"] = "keywords"
                if not self._reserve_call(job_id, "keywords"):
                    return
                if title_context["needs_title"]:
                    cover_images: list[str] = []
                    local = self.library.video_path(work_key)
                    if local is not None:
                        try:
                            cover_images = model_mr_titles.extract_cover_frame_data_urls(
                                local[0],
                                int(work_key[:12], 16),
                            )
                        except (model_mr_titles.CoverFrameUnavailable, OSError):
                            cover_images = []
                    result = model_mr_keywords.extract_keywords(
                        text,
                        need_title=True,
                        cover_images=cover_images,
                    )
                    cached["title_expected"] = title_context["title"]
                else:
                    result = model_mr_keywords.extract_keywords(text)
                cached["keywords"] = result
                cached["keyword_revision"] = current_revision
                self._update(job_id, "running", result=cached)
            if result.get("title") and result.get("title_source") in {"cover_ocr", "ai_video_original"}:
                self.library.save_generated_title(
                    work_key,
                    str(result["title"]),
                    source=str(result["title_source"]),
                    confidence=result.get("title_confidence"),
                    expected_title=str(cached.get("title_expected") or ""),
                )
            try:
                self.library.save_keywords(
                    work_key,
                    result["categories"],
                    result["keywords"],
                    str(cached["keyword_revision"]),
                    ai_info=result,
                )
            except ValueError:
                self._update(job_id, "conflict", "keywords")
                return
            self._finish(job_id)
        except Exception as error:
            # Never persist provider responses, paths, credentials or raw errors.
            code = error.code if isinstance(error, doubao_asr.DoubaoAsrUnavailable) else ("keywords_failed" if job.get("phase") == "keywords" else "asr_failed")
            stage = error.stage if isinstance(error, doubao_asr.DoubaoAsrUnavailable) else ""
            cached["last_error"] = {"code": code, "stage": stage,
                                    "provider_code": error.provider_code if isinstance(error, doubao_asr.DoubaoAsrUnavailable) else ""}
            if isinstance(error, doubao_asr.DoubaoAsrUnavailable) and doubao_asr.rejected_submission(error):
                cached.pop("asr_task", None)
            self._update(job_id, "review", result=cached)
            with self.db() as connection:
                connection.execute("UPDATE settings SET failures=failures+1 WHERE id=1")

    def _transcribe(self, job: dict[str, Any], cached: dict[str, Any]) -> dict[str, Any] | None:
        job_id, work_key = int(job["id"]), str(job["work_key"])
        previous = cached.get("asr_task", {})
        if previous.get("task_id"):
            return doubao_asr.resume_transcription(previous["task_id"], float(previous.get("duration_seconds") or 0), scope="blogger")
        if job["kind"] == "audio_asr":
            audio = self.library.companion_audio_asset(work_key)
            if audio is None:
                raise doubao_asr.DoubaoAsrUnavailable("配套原声不可读取。", code="extract_failed", stage="extract")
            source, digest = audio
            if digest != job["dedupe"].rsplit(":", 1)[-1]:
                raise doubao_asr.DoubaoAsrUnavailable("配套原声已变化。", code="asr_media_changed", stage="extract")
        else:
            video = self.library.video_asset(work_key)
            if video is None or not video[2]:
                raise ValueError("missing video")
            source, _, digest = video
        cached["asr_started_at"] = int(time.time())

        def persist() -> None:
            self._update(job_id, "running", "asr", result=cached)

        persist()
        result = blogger_recording_asr.recognize(
            source, int(work_key[:12], 16), digest, cached,
            max_duration_seconds=MAX_VIDEO_SECONDS,
            reserve=lambda: self._reserve_or_wait(job_id, "asr"),
            persist=persist,
        )
        if isinstance(result, str):
            self._update(job_id, result, "asr", result=cached)
            return None
        return result

    def _cache_transcription(self, job_id: int, cached: dict[str, Any], text: str) -> None:
        cached["asr_text"] = text
        for part in cached.get("asr_batch", {}).get("parts", []):
            part.pop("text", None)  # The complete text is now in the same transaction.
        self._update(job_id, "running", result=cached)

    def _finish(self, job_id: int) -> None:
        self._update(job_id, "done", "complete")
        with self.db() as connection:
            connection.execute("UPDATE settings SET failures=0 WHERE id=1")

    def run(self, stop: threading.Event | None = None) -> None:
        import fcntl

        stop = stop or threading.Event()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            self._worker_active = True
            try:
                with self.db() as connection:
                    # An interrupted provider request may already have incurred a charge.
                    connection.execute("UPDATE jobs SET state='review' WHERE state='running'")
                approval_checked = False
                while not stop.is_set():
                    self._worker_last_seen = int(time.time())
                    try:
                        if not approval_checked:
                            self.resume_approved_audio_retry()
                            approval_checked = True
                        self.resume_configured_jobs()
                        self.process_one()
                        for store in ASR_AUDIO_STORES.values():
                            store.cleanup()
                    except Exception:
                        pass
                    stop.wait(3)
            finally:
                self._worker_active = False


BLOGGER_PROCESSOR = BloggerProcessor()


__all__ = ["BLOGGER_PROCESSOR", "BloggerProcessor"]
