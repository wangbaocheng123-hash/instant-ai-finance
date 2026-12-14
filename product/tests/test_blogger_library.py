from __future__ import annotations

import hashlib
import http.client
import gzip
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from instant_ai.blogger_ingest import BloggerIngestStore, MANIFEST_SCHEMA_VERSION, opaque_work_key
from instant_ai.blogger_library import BloggerLibrary, BloggerLibraryUnavailable, MODEL_MR_TRANSFER_CREATOR_ID
from instant_ai.blogger_processing import BloggerProcessor
from instant_ai import model_mr_keywords
from instant_ai.model_mr_metadata import KEYWORD_CATEGORIES
from instant_ai.model_mr_learning import ModelMrLearningConflict
from instant_ai.model_mr_processing import PROVIDER_LOCK
from instant_ai.server import InstantAIHandler


CREATOR_ID = "11111111-2222-4333-8444-555555555555"


class FakeOwnerAuth:
    required = True
    setup_required = False

    @staticmethod
    def session(cookie: str):
        return object() if cookie == "owner=yes" else None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class BloggerLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "blogger-agent"
        self.store = BloggerIngestStore(self.root)
        self.library = BloggerLibrary(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _insert_work(
        self,
        name: str,
        *,
        source_work_id: str,
        revision: int,
        state: str = "accepted",
        is_current: bool = True,
        transport_status: str = "accepted",
        media_state: str = "pending",
        comments_state: str = "pending",
        processing_status: str | None = None,
        received_at: int = 1_788_000_000,
        source_url: str = "https://example.test/work",
        title: str | None = None,
    ) -> tuple[str, str]:
        transfer_id = _digest(f"transfer:{name}")
        revision_sha256 = _digest(f"revision:{name}")
        work_key = opaque_work_key("douyin", CREATOR_ID, source_work_id)
        media_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"
        comments = [
            {
                "source_comment_id": "comment-root",
                "parent_source_comment_id": "",
                "root_source_comment_id": "",
                "reply_to_comment_id": "",
                "author": "读者甲",
                "is_creator": False,
                "text": "这个观点怎么看？",
                "like_count": 23,
                "reply_count": 1,
                "published_at": "2026-08-30T09:10:00Z",
                "captured_at": "2026-08-30T10:00:00Z",
                "kind": "comment",
                "section": "main",
                "sentiment": "neutral",
                "risk_level": "normal",
                "author_liked": True,
                "low_value": False,
                "ip_label": "",
                "public_label": "",
                "actual_reply_user": "",
                "display_order": 0,
            },
            {
                "source_comment_id": "comment-reply",
                "parent_source_comment_id": "comment-root",
                "root_source_comment_id": "comment-root",
                "reply_to_comment_id": "comment-root",
                "author": "测试博主",
                "is_creator": True,
                "text": "谢谢关注。",
                "like_count": 8,
                "reply_count": 0,
                "published_at": "2026-08-30T09:11:00Z",
                "captured_at": "2026-08-30T10:00:00Z",
                "kind": "reply",
                "section": "reply",
                "sentiment": "positive",
                "risk_level": "normal",
                "author_liked": None,
                "low_value": False,
                "ip_label": "",
                "public_label": "作者",
                "actual_reply_user": "读者甲",
                "display_order": 1,
            },
        ]
        plain_comments = b"".join(
            json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
            for item in comments
        )
        compressed_comments = gzip.compress(plain_comments, mtime=0)
        media_sha256 = hashlib.sha256(media_bytes).hexdigest()
        compressed_sha256 = hashlib.sha256(compressed_comments).hexdigest()
        plain_sha256 = hashlib.sha256(plain_comments).hexdigest()
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "captured_at": "2026-08-30T10:00:00Z",
            "collector": {
                "node_id": "beijing-private-node",
                "key_id": "private-key-id",
                "version": "secret-version",
                "source_sequence": revision,
            },
            "creator": {
                "creator_id": CREATOR_ID,
                "display_name": "测试博主",
                "platform": "douyin",
                "platform_user_id": "private-platform-user",
            },
            "work": {
                "platform": "douyin",
                "source_work_id": source_work_id,
                "revision": revision,
                "work_type": "video",
                "title": title if title is not None else f"作品 {name}",
                "description": "只读详情",
                "source_url": source_url,
                "cover_url": r"C:\Users\owner\private-cover.jpg",
                "published_at": "2026-08-30T09:00:00Z",
            },
            "media": [],
            "comment_snapshot": {
                "snapshot_id": "snapshot-private-id",
                "captured_at": "2026-08-30T10:00:00Z",
                "complete": True,
                "expected_total": 3,
                "captured_count": 2,
                "top_level_count": 1,
                "reply_groups": 1,
                "reply_groups_incomplete": 0,
                "missing_replies": 1,
                "orphan_replies": 0,
                "rules_version": "rules-private",
                "bundle": {
                    "bundle_id": _digest(f"bundle:{name}"),
                    "format": "blogger-comments/v1+ndjson",
                    "content_encoding": "gzip",
                    "item_count": 2,
                    "size_bytes": len(compressed_comments),
                    "sha256": compressed_sha256,
                    "uncompressed_size_bytes": len(plain_comments),
                    "uncompressed_sha256": plain_sha256,
                },
            },
            "revision_sha256": revision_sha256,
            "transfer_id": transfer_id,
        }
        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO transfers(
                    transfer_id, schema_version, collector_node_id, collector_key_id,
                    collector_source_sequence, request_sha256, revision_sha256,
                    creator_id, creator_display_name, creator_platform, platform_user_id,
                    work_platform, source_work_id, source_revision, opaque_work_key,
                    state, is_current, transport_status, received_at, completed_at, manifest_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    transfer_id,
                    MANIFEST_SCHEMA_VERSION,
                    "beijing-private-node",
                    "private-key-id",
                    revision,
                    _digest(f"request:{name}"),
                    revision_sha256,
                    CREATOR_ID,
                    "测试博主",
                    "douyin",
                    "private-platform-user",
                    "douyin",
                    source_work_id,
                    revision,
                    work_key,
                    state,
                    int(is_current),
                    transport_status,
                    received_at,
                    received_at if transport_status == "transport_completed" else None,
                    json.dumps(manifest, ensure_ascii=False),
                ),
            )
            connection.execute(
                """
                INSERT INTO artifacts(
                    transfer_id, artifact_id, artifact_kind, expected_size_bytes,
                    expected_sha256, mime_type, source_filename, media_role,
                    ordinal, state, stored_relative_path, verified_at
                ) VALUES(?, ?, 'media', ?, ?, 'video/mp4', ?, 'video', 0, ?, ?, ?)
                """,
                (
                    transfer_id,
                    f"media-{name}",
                    len(media_bytes),
                    media_sha256,
                    r"C:\Users\owner\private-video.mp4",
                    media_state,
                    f"artifacts/{transfer_id}/private.mp4" if media_state == "verified" else None,
                    received_at if media_state == "verified" else None,
                ),
            )
            connection.execute(
                """
                INSERT INTO artifacts(
                    transfer_id, artifact_id, artifact_kind, expected_size_bytes,
                    expected_sha256, mime_type, source_filename, media_role,
                    ordinal, uncompressed_size_bytes, uncompressed_sha256,
                    item_count, state, stored_relative_path, verified_at
                ) VALUES(?, ?, 'comment_bundle', ?, ?, 'application/gzip', '', '',
                         0, ?, ?, 2, ?, ?, ?)
                """,
                (
                    transfer_id,
                    _digest(f"bundle:{name}"),
                    len(compressed_comments),
                    compressed_sha256,
                    len(plain_comments),
                    plain_sha256,
                    comments_state,
                    f"artifacts/{transfer_id}/private.ndjson.gz" if comments_state == "verified" else None,
                    received_at if comments_state == "verified" else None,
                ),
            )
            if processing_status is not None:
                connection.execute(
                    """
                    INSERT INTO processing_queue(
                        transfer_id, opaque_work_key, processing_status, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?)
                    """,
                    (transfer_id, work_key, processing_status, received_at, received_at),
                )
        artifact_root = self.root / "artifacts" / transfer_id
        artifact_root.mkdir(parents=True, exist_ok=True)
        if media_state == "verified":
            (artifact_root / "private.mp4").write_bytes(media_bytes)
        if comments_state == "verified":
            (artifact_root / "private.ndjson.gz").write_bytes(compressed_comments)
        return transfer_id, work_key

    def test_missing_and_empty_databases_are_unavailable_without_initializing_storage(self) -> None:
        missing_root = Path(self.temporary.name) / "missing-library"
        missing = BloggerLibrary(missing_root)
        self.assertFalse(missing.status()["available"])
        self.assertFalse(missing_root.exists())
        self.assertEqual(missing.creators(), {"items": [], "count": 0})

        empty_root = Path(self.temporary.name) / "empty-library"
        database_root = empty_root / "database"
        database_root.mkdir(parents=True)
        database_path = database_root / "blogger_ingest.db"
        database_path.touch()
        before = set(database_root.iterdir())
        status = BloggerLibrary(empty_root).status()
        self.assertFalse(status["available"])
        self.assertEqual(status["counts"]["works"], 0)
        self.assertEqual(set(database_root.iterdir()), before)

    def test_only_current_accepted_revision_is_visible_and_fields_match_client_contract(self) -> None:
        self._insert_work(
            "old",
            source_work_id="work-1",
            revision=1,
            state="superseded",
            is_current=False,
            received_at=1_787_999_000,
        )
        _, current_key = self._insert_work(
            "current",
            source_work_id="work-1",
            revision=2,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
        )
        self._insert_work(
            "future-not-current",
            source_work_id="work-1",
            revision=3,
            is_current=False,
            received_at=1_788_001_000,
        )
        self._insert_work(
            "stale-current-flag",
            source_work_id="work-stale",
            revision=9,
            state="stale",
            is_current=True,
        )

        status = self.library.status()
        self.assertTrue(status["available"])
        self.assertEqual(
            set(status),
            {"available", "module", "mode", "message", "counts"},
        )
        self.assertEqual(status["counts"], {
            "creators": 1,
            "works": 1,
            "transferring": 0,
            "awaiting_asr_approval": 1,
            "ready": 0,
            "failed": 0,
        })

        creators = self.library.creators()
        self.assertEqual(set(creators), {"items", "count"})
        self.assertEqual(creators["count"], 1)
        creator = creators["items"][0]
        self.assertEqual(set(creator), {
            "creator_id", "display_name", "platform", "work_count",
            "latest_published_at", "latest_captured_at", "status_counts",
        })
        self.assertEqual(set(creator["status_counts"]), {
            "works", "transferring", "awaiting_asr_approval", "ready", "failed",
        })

        response = self.library.creator_works(CREATOR_ID)
        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(set(response), {"creator", "items", "count"})
        self.assertEqual(response["count"], 1)
        work = response["items"][0]
        self.assertEqual(work["work_key"], current_key)
        self.assertEqual(work["title"], "作品 current")
        self.assertEqual(set(work), {
            "work_key", "creator_id", "source_work_id", "platform", "work_type",
            "title", "title_source", "title_confidence", "title_updated_at",
            "description", "source_url", "published_at", "captured_at",
            "transfer", "processing_status", "media_available", "video_available",
            "video_url", "audio_url", "image_count", "image_urls", "sequence_number",
            "has_video_text", "has_interpretation", "keywords", "keyword_info",
            "keyword_revision", "comment_count",
        })
        self.assertEqual(set(work["transfer"]), {
            "status", "source_revision", "received_at", "media_expected",
            "media_received", "comments_expected", "comments_received",
        })
        self.assertEqual(work["transfer"]["source_revision"], 2)
        self.assertEqual(work["transfer"]["status"], "verified")
        self.assertEqual(work["processing_status"], "awaiting_asr_approval")

        detail = self.library.work_detail(current_key)
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(set(detail), (set(work) - {"sequence_number"}) | {
            "comment_snapshot", "video_text", "transcripts", "comments",
            "interpretation", "stock_mentions", "comment_total", "capabilities",
        })
        self.assertEqual(set(detail["comment_snapshot"]), {
            "captured_at", "complete", "expected_total", "captured_count",
            "top_level_count", "reply_groups", "missing_replies",
        })
        self.assertTrue(detail["media_available"])
        self.assertTrue(detail["video_available"])
        self.assertEqual(detail["image_urls"], [])
        self.assertEqual(detail["comment_total"], 2)
        self.assertEqual(detail["comments"][1]["kind"], "author_reply")
        self.assertEqual(detail["comments"][0]["thread_key"], detail["comments"][1]["thread_key"])
        self.assertNotIn("source_comment_id", json.dumps(detail, ensure_ascii=False))

    def test_owner_title_video_text_and_cached_transcript_are_git_external(self) -> None:
        _, work_key = self._insert_work(
            "owner-content",
            source_work_id="work-owner-content",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
        )
        self.assertEqual(self.library.save_title(work_key, "主人修改标题")["title"], "主人修改标题")
        self.assertEqual(self.library.save_video_text(work_key, "正式视频原文")["text"], "正式视频原文")
        detail = self.library.work_detail(work_key)
        assert detail is not None
        self.assertEqual(detail["title"], "主人修改标题")
        self.assertEqual(detail["video_text"]["text"], "正式视频原文")
        self.assertEqual(detail["processing_status"], "ready")
        cached = self.library.transcribe(work_key, "cached")
        self.assertTrue(cached["cached"])
        self.assertEqual(cached["text"], "正式视频原文")
        self.assertTrue(self.library.owner_database_path.is_file())

    def test_pushed_image_work_exposes_original_gallery_without_entering_asr(self) -> None:
        transfer_id, work_key = self._insert_work(
            "image-work",
            source_work_id="7788990011223344557",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
            title="图文作品标题",
        )
        image_bytes = b"\x89PNG\r\n\x1a\n" + b"x" * 64
        image_hash = hashlib.sha256(image_bytes).hexdigest()
        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            manifest = json.loads(connection.execute(
                "SELECT manifest_json FROM transfers WHERE transfer_id=?", (transfer_id,)
            ).fetchone()[0])
            manifest["work"]["work_type"] = "image"
            manifest["work"]["description"] = "北京采集器推送的完整图文正文。"
            connection.execute(
                "UPDATE transfers SET manifest_json=? WHERE transfer_id=?",
                (json.dumps(manifest, ensure_ascii=False), transfer_id),
            )
            connection.execute(
                """
                UPDATE artifacts SET expected_size_bytes=?, expected_sha256=?, mime_type='image/png',
                    source_filename='image.png', media_role='image', stored_relative_path=?
                WHERE transfer_id=? AND artifact_kind='media'
                """,
                (len(image_bytes), image_hash, f"artifacts/{transfer_id}/image.png", transfer_id),
            )
        artifact_root = self.root / "artifacts" / transfer_id
        (artifact_root / "private.mp4").unlink()
        (artifact_root / "image.png").write_bytes(image_bytes)

        detail = self.library.work_detail(work_key)
        self.assertTrue(detail["media_available"])
        self.assertFalse(detail["video_available"])
        self.assertEqual(detail["image_count"], 1)
        self.assertEqual(
            detail["image_urls"],
            [f"/media/blogger/works/{work_key}/images/0"],
        )
        self.assertEqual(detail["description"], "北京采集器推送的完整图文正文。")
        self.assertEqual(detail["processing_status"], "ready")
        self.assertEqual(self.library.status()["counts"]["awaiting_asr_approval"], 0)
        self.assertEqual(self.library.status()["counts"]["ready"], 1)
        self.assertIsNone(self.library.processing_arrival(transfer_id))
        image = self.library.image_path(work_key, 0)
        self.assertIsNotNone(image)
        self.assertEqual(image[0].read_bytes(), image_bytes)
        self.assertEqual(image[1], "image/png")

    def test_learning_is_per_creator_and_rejects_stale_or_cross_creator_marks(self) -> None:
        _, first = self._insert_work("learn-first", source_work_id="first", revision=1)
        _, second = self._insert_work("learn-second", source_work_id="second", revision=1)
        other = "21111111-2222-4333-8444-555555555555"
        empty = {"revision": 0, "learned_work_ids": [], "last_work_id": None}
        self.assertEqual(self.library.learning(CREATOR_ID), empty)
        self.assertEqual(list(self.root.glob("database/learning-*.sqlite3")), [])
        self.assertIsNone(self.library.save_learned(other, first, True, 0))
        self.assertEqual(self.library.save_learned(CREATOR_ID, second, True, 0)["last_work_id"], second)
        with self.assertRaises(ModelMrLearningConflict):
            self.library.save_learned(CREATOR_ID, first, True, 0)
        marked = self.library.save_learned(CREATOR_ID, first, True, 1)
        self.assertEqual(marked, {"revision": 2, "learned_work_ids": [first, second], "last_work_id": first})
        self.assertEqual(BloggerLibrary(self.root).learning(CREATOR_ID), marked)
        self.assertEqual(self.library.learning(other), empty)
        self.assertEqual(self.library.save_learned(CREATOR_ID, first, False, 2)["last_work_id"], second)

    def test_owner_keywords_interpretation_auto_text_and_stock_report_are_preserved(self) -> None:
        transfer_id, work_key = self._insert_work(
            "owner-parity",
            source_work_id="work-owner-parity",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
        )
        arrival = self.library.processing_arrival(transfer_id)
        self.assertEqual(arrival["work_key"], work_key)
        self.assertEqual(len(arrival["media_hash"]), 64)

        self.assertEqual(self.library.save_auto_video_text(work_key, "自动识别原文"), "自动识别原文")
        detail = self.library.work_detail(work_key)
        self.assertFalse(detail["video_text"]["official"])
        self.assertEqual(detail["video_text"]["source"], "doubao-auto-unreviewed")
        self.library.save_video_text(work_key, "主人核对原文")

        revision = self.library.work_detail(work_key)["keyword_revision"]
        categories = {name: [] for name in KEYWORD_CATEGORIES}
        categories["行业与板块"] = ["黄金", "贵金属"]
        saved = self.library.save_keywords(work_key, categories, ["降息"], revision)
        self.assertTrue(saved["keyword_info"]["edited_by_owner"])
        with self.assertRaisesRegex(ValueError, "已被更新"):
            self.library.save_keywords(work_key, categories, [], revision)

        self.library.save_interpretation(work_key, "这是已核对的解读。")
        report = self.library.save_stock_mentions(work_key, {
            "total_comments": 999,
            "stock_count": 1,
            "method": "local-security-master",
            "api_used": True,
            "items": [{
                "name": "紫金矿业", "code": "601899", "comment_count": 2,
                "mention_count": 3, "fan_comment_count": 1, "author_comment_count": 1,
                "examples": ["紫金矿业怎么看"], "comment_ids": [1, 2, 999],
            }],
        })
        self.assertFalse(report["api_used"])
        self.assertEqual(report["total_comments"], 2)
        self.assertEqual(report["items"][0]["comment_ids"], [1, 2])

        detail = self.library.work_detail(work_key)
        self.assertTrue(detail["video_text"]["official"])
        self.assertEqual(detail["keywords"], ["黄金", "贵金属", "降息"])
        self.assertEqual(detail["interpretation"]["text"], "这是已核对的解读。")
        self.assertEqual(detail["stock_mentions"]["items"][0]["code"], "601899")

    def test_legacy_owner_database_migrates_without_losing_existing_text(self) -> None:
        _, work_key = self._insert_work(
            "legacy-owner",
            source_work_id="work-legacy-owner",
            revision=1,
        )
        self.library.owner_database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.library.owner_database_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE work_content(
                    work_key TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                    video_text TEXT NOT NULL DEFAULT '', transcript_text TEXT NOT NULL DEFAULT '',
                    transcript_engine TEXT NOT NULL DEFAULT '', transcript_language TEXT NOT NULL DEFAULT '',
                    transcript_created_at TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "INSERT INTO work_content(work_key,title,video_text,updated_at) VALUES(?,?,?,?)",
                (work_key, "旧标题", "旧原文", "2026-09-01T00:00:00Z"),
            )
        self.library.save_interpretation(work_key, "新解读")
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["title"], "旧标题")
        self.assertEqual(detail["video_text"]["text"], "旧原文")
        self.assertEqual(detail["interpretation"]["text"], "新解读")
        with closing(sqlite3.connect(self.library.owner_database_path)) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(work_content)")}
        self.assertIn("keyword_info_json", columns)
        self.assertIn("stock_mentions_json", columns)
        self.assertTrue({"title_source", "title_confidence", "title_updated_at"}.issubset(columns))

    def test_blogger_keyword_processor_is_explicit_deduplicated_and_saves_result(self) -> None:
        _, work_key = self._insert_work(
            "keyword-job",
            source_work_id="work-keyword-job",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        self.library.save_video_text(work_key, "黄金与美联储降息预期。")
        processor = BloggerProcessor(self.library)
        self.assertTrue(processor.status()["enabled"])
        self.assertEqual(processor.status()["arrival_mode"], "push_callback_only")
        revision = self.library.work_detail(work_key)["keyword_revision"]
        first = processor.request_keywords(work_key, revision)
        second = processor.request_keywords(work_key, revision)
        self.assertEqual(first["job_id"], second["job_id"])
        categories = {name: [] for name in KEYWORD_CATEGORIES}
        categories["宏观、政策与事件"] = ["美联储", "降息"]
        result = {
            "categories": categories,
            "keywords": ["美联储", "降息"],
            "model": "doubao:test",
            "schema_version": model_mr_keywords.SCHEMA_VERSION,
            "source_hash": model_mr_keywords.source_hash("黄金与美联储降息预期。"),
            "edited_by_owner": False,
        }
        with patch("instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=True), patch(
            "instant_ai.blogger_processing.model_mr_keywords.extract_keywords", return_value=result
        ) as extract:
            self.assertTrue(processor.process_one())
        extract.assert_called_once()
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["keywords"], ["美联储", "降息"])
        self.assertFalse(detail["keyword_info"]["edited_by_owner"])
        self.assertEqual(processor.status()["items"][0]["state"], "done")

    def test_missing_source_title_uses_early_frames_then_ai_original_in_same_request(self) -> None:
        _, work_key = self._insert_work(
            "title-fallback",
            source_work_id="7788990011223344556",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            title="抖音作品_7788990011223344556",
        )
        original = "双重政策信号正在改变黄金和利率市场的定价。"
        self.library.save_video_text(work_key, original)
        processor = BloggerProcessor(self.library)
        revision = self.library.work_detail(work_key)["keyword_revision"]
        categories = {name: [] for name in KEYWORD_CATEGORIES}
        categories["宏观、政策与事件"] = ["政策信号"]
        result = {
            "categories": categories,
            "keywords": ["政策信号", "黄金"],
            "model": "doubao:test",
            "schema_version": model_mr_keywords.SCHEMA_VERSION,
            "source_hash": model_mr_keywords.source_hash(original),
            "edited_by_owner": False,
            "title": "双重政策信号如何影响黄金定价",
            "title_source": "ai_video_original",
            "title_confidence": 0.91,
        }
        with patch(
            "instant_ai.blogger_processing.model_mr_keywords.is_configured",
            return_value=True,
        ), patch(
            "instant_ai.blogger_processing.model_mr_titles.extract_cover_frame_data_urls",
            return_value=["data:image/jpeg;base64,AAAA"],
        ) as frames, patch(
            "instant_ai.blogger_processing.model_mr_keywords.extract_keywords",
            return_value=result,
        ) as extract:
            processor.request_keywords(work_key, revision)
            self.assertTrue(processor.process_one())
        frames.assert_called_once()
        extract.assert_called_once_with(
            original,
            need_title=True,
            cover_images=["data:image/jpeg;base64,AAAA"],
        )
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["title"], "双重政策信号如何影响黄金定价")
        self.assertEqual(detail["title_source"], "ai_video_original")
        self.assertEqual(detail["keywords"], ["政策信号", "黄金"])

    def test_later_meaningful_source_title_replaces_ai_fallback_but_not_manual_title(self) -> None:
        first_transfer, work_key = self._insert_work(
            "title-source-first",
            source_work_id="7788990011223344557",
            revision=1,
            title="抖音作品_7788990011223344557",
        )
        self.library.save_generated_title(
            work_key,
            "AI 临时标题",
            source="ai_video_original",
            confidence=0.9,
            expected_title="抖音作品_7788990011223344557",
        )
        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            connection.execute(
                "UPDATE transfers SET is_current=0 WHERE transfer_id=?",
                (first_transfer,),
            )
        self._insert_work(
            "title-source-second",
            source_work_id="7788990011223344557",
            revision=2,
            title="北京后续推送的真实原标题",
        )
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["title"], "北京后续推送的真实原标题")
        self.assertEqual(detail["title_source"], "source")

        self.library.save_title(work_key, "主人确认标题")
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["title"], "主人确认标题")
        self.assertEqual(detail["title_source"], "manual")

    def test_blogger_manual_keyword_click_resumes_pre_call_configuration_after_recovery(self) -> None:
        _, work_key = self._insert_work(
            "keyword-configuration-recovery",
            source_work_id="work-keyword-configuration-recovery",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        original = "黄金与美联储降息预期。"
        self.library.save_video_text(work_key, original)
        processor = BloggerProcessor(self.library)
        revision = self.library.work_detail(work_key)["keyword_revision"]
        with patch("instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=False):
            processor.request_keywords(work_key, revision)
            self.assertTrue(processor.process_one())
            stale = processor.request_keywords(work_key, revision)
        self.assertEqual(stale["state"], "configuration")

        categories = {name: [] for name in KEYWORD_CATEGORIES}
        categories["宏观、政策与事件"] = ["美联储", "降息"]
        result = {
            "categories": categories,
            "keywords": ["美联储", "降息"],
            "model": "doubao:test",
            "schema_version": model_mr_keywords.SCHEMA_VERSION,
            "source_hash": model_mr_keywords.source_hash(original),
            "edited_by_owner": False,
        }
        with patch("instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=True), patch(
            "instant_ai.blogger_processing.model_mr_keywords.extract_keywords", return_value=result
        ) as extract:
            resumed = processor.request_keywords(work_key, revision)
            self.assertEqual(resumed["state"], "queued")
            self.assertTrue(processor.process_one())
        extract.assert_called_once_with(original)
        self.assertEqual(processor.status()["items"][0]["state"], "done")

    def test_blogger_manual_keyword_click_never_resumes_ambiguous_review_job(self) -> None:
        _, work_key = self._insert_work(
            "keyword-review-boundary",
            source_work_id="work-keyword-review-boundary",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        self.library.save_video_text(work_key, "黄金与就业数据。")
        processor = BloggerProcessor(self.library)
        revision = self.library.work_detail(work_key)["keyword_revision"]
        with patch("instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=True), patch(
            "instant_ai.blogger_processing.model_mr_keywords.extract_keywords",
            side_effect=RuntimeError("ambiguous paid request"),
        ) as extract:
            processor.request_keywords(work_key, revision)
            self.assertTrue(processor.process_one())
            repeated = processor.request_keywords(work_key, revision)
            self.assertEqual(repeated["state"], "review")
            self.assertFalse(processor.process_one())
        extract.assert_called_once_with("黄金与就业数据。")

    def test_blogger_automatic_queue_records_only_explicit_completed_callbacks(self) -> None:
        transfer_id, work_key = self._insert_work(
            "automatic-arrival",
            source_work_id="work-automatic-arrival",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        processor = BloggerProcessor(self.library)
        processor.enqueue_transfer(transfer_id)
        processor.enqueue_transfer(transfer_id)
        status = processor.status()
        self.assertTrue(status["enabled"])
        self.assertEqual(status["arrival_mode"], "push_callback_only")
        self.assertEqual(len(status["items"]), 1)
        self.assertEqual(status["items"][0]["work_key"], work_key)
        processor.set_enabled(False)
        self.assertFalse(processor.process_one())

    def test_owner_approved_creator_processing_respects_the_shared_pause_for_other_creators(self) -> None:
        transfer_id, work_key = self._insert_work(
            "approved-creator-arrival", source_work_id="approved-creator-work", revision=1,
            transport_status="transport_completed", media_state="verified",
        )
        other_transfer, other_key = self._insert_work(
            "unapproved-arrival", source_work_id="unapproved-work", revision=1,
            transport_status="transport_completed", media_state="verified",
        )
        approval = _digest(f"blogger-arrival-handoff/v1\n{CREATOR_ID}\n{work_key}")
        original_arrival = self.library.processing_arrival

        def arrival_for(source_transfer: str):
            item = original_arrival(source_transfer)
            if item is not None and source_transfer == other_transfer:
                item["creator_id"] = "21111111-2222-4333-8444-555555555555"
            return item

        processor = BloggerProcessor(self.library)
        processor.set_enabled(False)
        with patch.object(self.library, "processing_arrival", side_effect=arrival_for), patch(
            "instant_ai.blogger_processing.APPROVED_CREATOR_HANDOFF", approval
        ), patch("instant_ai.blogger_processing.APPROVED_CREATOR_HANDOFF_EXPIRES", 99_999_999_999):
            processor.enqueue_transfer(other_transfer)
            self.assertEqual(processor.work_status(other_key)["state"], "not_requested")
            processor.enqueue_transfer(transfer_id)
            processor.enqueue_transfer(transfer_id)
            processor.enqueue_transfer(other_transfer)
            status = processor.status()
            self.assertFalse(status["enabled"])
            self.assertTrue(status["creator_automation"][CREATOR_ID])
            self.assertEqual([item["work_key"] for item in status["items"]], [work_key])
            job_id = status["items"][0]["id"]
            self.assertIsNone(processor._reserve_or_wait(job_id, "asr"))
            processor.set_enabled(False, CREATOR_ID)
            processor.enqueue_transfer(transfer_id)
            self.assertFalse(processor.status()["creator_automation"][CREATOR_ID])
            self.assertFalse(processor.process_one())
            self.assertEqual(processor._reserve_or_wait(job_id, "asr"), "queued")
            processor.set_enabled(True, CREATOR_ID)
            with patch.object(processor, "_run") as execute:
                self.assertTrue(processor.process_one())
            self.assertEqual(execute.call_args.args[0]["id"], job_id)

    def test_blogger_worker_never_scans_ingest_ledger_for_arrivals(self) -> None:
        processor = BloggerProcessor(self.library)
        old_transfer, old_work_key = self._insert_work(
            "before-automatic-activation",
            source_work_id="work-before-automatic-activation",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            received_at=999,
        )
        new_transfer, new_work_key = self._insert_work(
            "after-automatic-activation",
            source_work_id="work-after-automatic-activation",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            received_at=1_001,
        )

        self.assertFalse(hasattr(processor, "reconcile_new_arrivals"))
        self.assertFalse(hasattr(self.library, "processing_arrivals_since"))
        processor.enqueue_transfer(new_transfer)
        status = processor.status()
        self.assertEqual(len(status["items"]), 1)
        self.assertEqual(status["items"][0]["work_key"], new_work_key)
        self.assertNotEqual(status["items"][0]["work_key"], old_work_key)
        self.assertEqual(status["items"][0]["title"], "作品 after-automatic-activation")
        self.assertEqual(status["items"][0]["creator_name"], "测试博主")
        self.assertEqual(status["items"][0]["steps"]["asr"]["state"], "queued")
        self.assertEqual(status["items"][0]["steps"]["keywords"]["state"], "waiting")
        self.assertEqual(status["summary"]["queued"], 1)
        self.assertEqual(status["arrival_mode"], "push_callback_only")
        self.assertNotEqual(old_transfer, new_transfer)

    def test_blogger_status_does_not_create_a_polling_watermark(self) -> None:
        processor = BloggerProcessor(self.library)
        status = processor.status()
        self.assertEqual(status["arrival_mode"], "push_callback_only")
        self.assertFalse(processor.path.exists())

    def test_manual_pipeline_repairs_one_old_work_while_global_switch_is_off(self) -> None:
        _, work_key = self._insert_work(
            "manual-pipeline",
            source_work_id="work-manual-pipeline",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        processor = BloggerProcessor(self.library)
        processor.set_enabled(False)
        queued = processor.request_pipeline(work_key)
        self.assertEqual(queued["state"], "queued")
        original = "贵金属与就业数据影响市场。"
        categories = {name: [] for name in KEYWORD_CATEGORIES}
        categories["宏观、政策与事件"] = ["就业数据"]
        result = {
            "categories": categories,
            "keywords": ["就业数据"],
            "model": "doubao:test",
            "schema_version": model_mr_keywords.SCHEMA_VERSION,
            "source_hash": model_mr_keywords.source_hash(original),
            "edited_by_owner": False,
        }
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch(
            "instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=True
        ), patch(
            "instant_ai.blogger_processing.blogger_recording_asr.recognize",
            return_value={"text": original, "engine": "doubao:test"},
        ) as transcribe, patch(
            "instant_ai.blogger_processing.model_mr_keywords.extract_keywords", return_value=result
        ) as extract:
            self.assertTrue(processor.process_one())
        transcribe.assert_called_once()
        extract.assert_called_once_with(original)
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["video_text"]["text"], original)
        self.assertEqual(detail["video_text"]["source"], "doubao-auto-unreviewed")
        self.assertEqual(detail["keywords"], ["就业数据"])
        status = processor.status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["items"][0]["mode"], "手动补做")
        self.assertEqual(status["items"][0]["phase"], "complete")
        self.assertEqual(status["items"][0]["steps"]["asr"]["state"], "done")
        self.assertEqual(status["items"][0]["steps"]["keywords"]["state"], "done")

    def test_manual_pipeline_promotes_a_pre_call_automatic_stop_without_duplicate_job(self) -> None:
        transfer_id, work_key = self._insert_work(
            "promote-automatic-stop",
            source_work_id="work-promote-automatic-stop",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        processor = BloggerProcessor(self.library)
        processor.set_enabled(True)
        processor.enqueue_transfer(transfer_id)
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=False):
            self.assertTrue(processor.process_one())
        self.assertEqual(processor.status()["items"][0]["state"], "configuration")
        processor.set_enabled(False)

        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch(
            "instant_ai.blogger_processing.model_mr_keywords.is_configured", return_value=True
        ):
            resumed = processor.request_pipeline(work_key)
        self.assertEqual(resumed["state"], "queued")
        status = processor.status()
        self.assertEqual(len(status["items"]), 1)
        self.assertFalse(status["items"][0]["automatic"])
        self.assertEqual(status["items"][0]["mode"], "手动补做")

    def test_blogger_processing_settings_migrate_without_resetting_existing_switch(self) -> None:
        processor = BloggerProcessor(self.library)
        processor.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(processor.path)) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE settings(
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    failures INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO settings(id,enabled,failures) VALUES(1,1,2);
                CREATE TABLE jobs(
                    id INTEGER PRIMARY KEY, dedupe TEXT UNIQUE NOT NULL,
                    work_key TEXT NOT NULL, kind TEXT NOT NULL,
                    automatic INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                    phase TEXT NOT NULL DEFAULT 'asr', revision TEXT NOT NULL DEFAULT '',
                    result TEXT NOT NULL DEFAULT '{}', updated INTEGER NOT NULL
                );
                CREATE TABLE calls(id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL, phase TEXT NOT NULL, day TEXT NOT NULL);
                """
            )
        processor.set_enabled(True)
        with closing(sqlite3.connect(processor.path)) as connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(settings)")}
            setting = connection.execute(
                "SELECT enabled,failures,enabled_since,last_reconciled FROM settings WHERE id=1"
            ).fetchone()
        self.assertTrue({"enabled_since", "last_reconciled", "policy_version"}.issubset(columns))
        self.assertEqual(setting[0], 1)
        self.assertEqual(setting[1], 0)
        self.assertGreater(setting[2], 0)

    def test_manual_blogger_asr_cannot_run_beside_an_automatic_provider_call(self) -> None:
        _, work_key = self._insert_work(
            "manual-shared-lock",
            source_work_id="work-manual-shared-lock",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        self.assertTrue(PROVIDER_LOCK.acquire(blocking=False))
        try:
            with patch(
                "instant_ai.blogger_library.doubao_asr.transcribe_video",
                side_effect=AssertionError("paid provider called"),
            ) as transcribe, self.assertRaisesRegex(BloggerLibraryUnavailable, "其他识别正在进行"):
                self.library.transcribe(work_key, "doubao")
            transcribe.assert_not_called()
        finally:
            PROVIDER_LOCK.release()

    def test_blogger_processing_routes_require_owner_csrf_and_billing_confirmation(self) -> None:
        _, work_key = self._insert_work(
            "processing-routes",
            source_work_id="work-processing-routes",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        self.library.save_video_text(work_key, "黄金与就业数据。")
        processor = BloggerProcessor(self.library)
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        server.blogger_transfer = None
        thread = threading.Thread(target=server.serve_forever, daemon=True)

        def request(method: str, path: str, payload: dict | None = None, *, owner: bool = True, csrf: bool = True):
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            headers = {}
            if owner:
                headers["Cookie"] = "owner=yes"
            if csrf:
                headers["X-Instant-AI"] = "1"
            if body is not None:
                headers.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result

        with patch("instant_ai.server.AUTH", FakeOwnerAuth()), patch(
            "instant_ai.server.BLOGGER_LIBRARY", self.library
        ), patch("instant_ai.server.BLOGGER_PROCESSOR", processor):
            thread.start()
            try:
                route = "/api/blogger-library/processing"
                self.assertEqual(request("GET", route, owner=False)[0], 401)
                self.assertEqual(request("GET", route)[0], 200)
                self.assertFalse(processor.path.exists())
                self.assertEqual(request("POST", route, {"enabled": True}, csrf=False)[0], 403)
                self.assertEqual(request("POST", route, {"enabled": True})[0], 400)
                status, value = request("POST", route, {"enabled": True, "confirm_billing": True})
                self.assertEqual(status, 200)
                self.assertTrue(value["enabled"])

                extract = f"/api/blogger-library/works/{work_key}/extract-keywords"
                revision = self.library.work_detail(work_key)["keyword_revision"]
                self.assertEqual(request("POST", extract, {"expected_revision": revision})[0], 400)
                status, value = request(
                    "POST",
                    extract,
                    {"expected_revision": revision, "confirm_billing": True},
                )
                self.assertEqual(status, 200)
                self.assertEqual(value["state"], "queued")

                process = f"/api/blogger-library/works/{work_key}/process"
                self.assertEqual(request("POST", process, {})[0], 400)
                status, value = request("POST", process, {"confirm_billing": True})
                self.assertEqual(status, 200)
                self.assertEqual(value["state"], "queued")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_reserved_model_mr_transport_identity_is_hidden_from_blogger_views_and_mcp(self) -> None:
        transfer_id, _ = self._insert_work(
            "reserved-model-mr",
            source_work_id="778899",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
        )
        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            row = connection.execute(
                "SELECT manifest_json FROM transfers WHERE transfer_id=?",
                (transfer_id,),
            ).fetchone()
            manifest = json.loads(row[0])
            manifest["creator"]["creator_id"] = MODEL_MR_TRANSFER_CREATOR_ID
            manifest["creator"]["display_name"] = "模型先生"
            connection.execute(
                """
                UPDATE transfers
                SET creator_id=?, creator_display_name=?, manifest_json=?
                WHERE transfer_id=?
                """,
                (
                    MODEL_MR_TRANSFER_CREATOR_ID,
                    "模型先生",
                    json.dumps(manifest, ensure_ascii=False),
                    transfer_id,
                ),
            )

        self.assertEqual(self.library.status()["counts"]["works"], 0)
        self.assertEqual(self.library.creators(), {"items": [], "count": 0})
        self.assertIsNone(self.library.creator_works(MODEL_MR_TRANSFER_CREATOR_ID))
        self.assertEqual(self.library.search_for_mcp("模型先生最新作品")["count"], 0)

    def test_mcp_projection_searches_latest_official_text_and_exposes_only_whitelisted_fields(self) -> None:
        _, work_key = self._insert_work(
            "mcp-official",
            source_work_id="work-mcp-official",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="ready",
        )
        self.library.save_title(work_key, "全球债市与华尔街交易员")
        self.library.save_video_text(work_key, "债市再掀抛售，加息预期升温，华尔街交易员保持冷静。")
        keyword_categories = {name: [] for name in KEYWORD_CATEGORIES}
        keyword_categories["市场、指数与资金"] = ["期限溢价"]
        self.library.save_keywords(
            work_key,
            keyword_categories,
            ["期限溢价"],
            self.library.work_detail(work_key)["keyword_revision"],
        )

        result = self.library.search_for_mcp("测试博主最新的视频文字", limit=3)
        self.assertEqual(result["query_mode"], "latest")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["record_id"], f"cloud-video:{work_key}")
        self.assertEqual(result["items"][0]["original_status"], "official")
        keyword_result = self.library.search_for_mcp("期限溢价", limit=3)
        self.assertEqual(keyword_result["count"], 1)
        self.assertIn("keywords", keyword_result["items"][0]["matched_in"])
        all_result = self.library.search_for_mcp("列出全部作品", limit=3)
        self.assertEqual(all_result["query_mode"], "all")
        self.assertEqual(all_result["count"], 1)

        complete = self.library.get_for_mcp(f"cloud-video:{work_key}")
        self.assertTrue(complete["found"])
        self.assertTrue(complete["video_original"]["verified"])
        self.assertIn("债市再掀抛售", complete["video_original"]["text"])
        encoded = json.dumps(complete, ensure_ascii=False)
        for forbidden in (
            "manifest", "collector_node_id", "collector_key_id",
            "stored_relative_path", "source_filename", str(self.root), "C:\\Users",
        ):
            self.assertNotIn(forbidden, encoded)
        self.assertEqual(complete["comment_summary"]["total"], 2)
        comments = self.library.get_comments_for_mcp(
            f"cloud-video:{work_key}", limit=1, offset=0, view="all"
        )
        self.assertEqual(comments["count"], 1)
        self.assertTrue(comments["has_more"])
        self.assertNotIn("thread_key", json.dumps(comments, ensure_ascii=False))
        replies = self.library.get_author_replies_for_mcp(f"cloud-video:{work_key}")
        self.assertEqual(replies["total"], 1)
        self.assertEqual(replies["items"][0]["creator_reply"]["text"], "谢谢关注。")

    def test_mcp_creator_search_accepts_li_ailin_name_variant_without_rene_suffix(self) -> None:
        transfer_id, work_key = self._insert_work(
            "li-ailin",
            source_work_id="7680678242151337279",
            revision=1,
            processing_status="ready",
        )
        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            row = connection.execute(
                "SELECT manifest_json FROM transfers WHERE transfer_id=?", (transfer_id,)
            ).fetchone()
            manifest = json.loads(row[0])
            manifest["creator"]["display_name"] = "李爱琳rene"
            connection.execute(
                "UPDATE transfers SET creator_display_name=?, manifest_json=? WHERE transfer_id=?",
                ("李爱琳rene", json.dumps(manifest, ensure_ascii=False), transfer_id),
            )
        self.library.save_video_text(work_key, "全球债市再掀抛售，华尔街交易员并不慌张。")

        result = self.library.search_for_mcp("尤其是我们最近抓取的这个李艾琳的这条视频文字", limit=1)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["source_work_id"], "7680678242151337279")
        self.assertEqual(result["items"][0]["original_status"], "official")

    def test_mcp_http_requires_dedicated_bearer_token_not_owner_cookie(self) -> None:
        _, work_key = self._insert_work(
            "mcp-route",
            source_work_id="work-mcp-route",
            revision=1,
            processing_status="ready",
        )
        self.library.save_video_text(work_key, "这是云端正式视频原文。")
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        server.blogger_transfer = None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        token = "a" * 64
        with patch.dict(os.environ, {"INSTANT_AI_BLOGGER_MCP_TOKEN": token}, clear=False), patch(
            "instant_ai.server.AUTH", FakeOwnerAuth()
        ), patch("instant_ai.server.BLOGGER_LIBRARY", self.library), patch(
            "instant_ai.server.queue_analysis", Mock(side_effect=AssertionError("AI called"))
        ):
            thread.start()
            try:
                body = json.dumps({"question": "测试博主最新视频", "limit": 1}).encode("utf-8")
                for authorization, expected in (("", 401), ("Bearer wrong", 401), (f"Bearer {token}", 200)):
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    connection.request(
                        "POST",
                        "/api/mcp/blogger/search",
                        body=body,
                        headers={
                            "Authorization": authorization,
                            "Content-Length": str(len(body)),
                            "Content-Type": "application/json",
                            "Cookie": "owner=yes",
                        },
                    )
                    response = connection.getresponse()
                    payload = json.loads(response.read())
                    self.assertEqual(response.status, expected)
                    if expected == 200:
                        self.assertEqual(payload["items"][0]["record_id"], f"cloud-video:{work_key}")
                    connection.close()

                body = json.dumps({"record_id": f"cloud-video:{work_key}"}).encode("utf-8")
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                connection.request(
                    "POST",
                    "/api/mcp/blogger/get",
                    body=body,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Length": str(len(body)),
                        "Content-Type": "application/json",
                    },
                )
                response = connection.getresponse()
                payload = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(payload["video_original"]["text"], "这是云端正式视频原文。")
                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_whitelist_never_exposes_paths_manifest_or_machine_identity(self) -> None:
        _, work_key = self._insert_work(
            "private",
            source_work_id="work-private",
            revision=1,
            source_url=r"C:\Users\owner\source.json",
        )
        payload = self.library.work_detail(work_key)
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["source_url"], "")
        encoded = json.dumps(payload, ensure_ascii=False)
        for forbidden in (
            str(self.root),
            "C:\\Users",
            "manifest_json",
            "collector_node_id",
            "collector_key_id",
            "private-key-id",
            "beijing-private-node",
            "stored_relative_path",
            "source_filename",
            "snapshot-private-id",
            "private-platform-user",
            "nonce",
        ):
            self.assertNotIn(forbidden, encoded)

    def test_awaiting_asr_approval_is_read_only_from_processing_queue(self) -> None:
        transfer_id, work_key = self._insert_work(
            "complete-without-job",
            source_work_id="work-no-job",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
        )
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["processing_status"], "awaiting_transfer")

        with closing(sqlite3.connect(self.store.database_path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO processing_queue(
                    transfer_id, opaque_work_key, processing_status, created_at, updated_at
                ) VALUES(?, ?, 'awaiting_asr_approval', 1, 1)
                """,
                (transfer_id, work_key),
            )
        detail = self.library.work_detail(work_key)
        self.assertEqual(detail["processing_status"], "awaiting_asr_approval")

    def test_owner_get_routes_require_cookie_and_status_has_no_write_variant(self) -> None:
        _, work_key = self._insert_work(
            "route",
            source_work_id="work-route",
            revision=1,
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        server.blogger_transfer = None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        owner_auth = FakeOwnerAuth()
        routes = (
            "/api/blogger-library/status",
            "/api/blogger-library/processing",
            "/api/blogger-library/creators",
            f"/api/blogger-library/creators/{CREATOR_ID}/works",
            f"/api/blogger-library/works/{work_key}",
        )
        with patch("instant_ai.server.AUTH", owner_auth), patch(
            "instant_ai.server.BLOGGER_LIBRARY", self.library
        ), patch(
            "instant_ai.server.BLOGGER_PROCESSOR", BloggerProcessor(self.library)
        ), patch("instant_ai.server.queue_analysis", Mock(side_effect=AssertionError("AI called"))):
            thread.start()
            try:
                for route in routes:
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    connection.request("GET", route)
                    response = connection.getresponse()
                    response.read()
                    self.assertEqual(response.status, 401, route)
                    connection.close()

                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    connection.request(
                        "GET",
                        route,
                        headers={"X-Blogger-Node-Id": "beijing-private-node"},
                    )
                    response = connection.getresponse()
                    response.read()
                    self.assertEqual(response.status, 401, route)
                    connection.close()

                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    connection.request("GET", route, headers={"Cookie": "owner=yes"})
                    response = connection.getresponse()
                    json.loads(response.read())
                    self.assertEqual(response.status, 200, route)
                    connection.close()

                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                connection.request(
                    "POST",
                    "/api/blogger-library/status",
                    body=b"{}",
                    headers={
                        "Cookie": "owner=yes",
                        "Content-Length": "2",
                        "Content-Type": "application/json",
                        "X-Instant-AI": "1",
                    },
                )
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 404)
                connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_owner_media_range_and_content_writes_require_owner_cookie(self) -> None:
        _, work_key = self._insert_work(
            "owner-routes",
            source_work_id="work-owner-routes",
            revision=1,
            transport_status="transport_completed",
            media_state="verified",
            comments_state="verified",
            processing_status="awaiting_asr_approval",
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        server.blogger_transfer = None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        with patch("instant_ai.server.AUTH", FakeOwnerAuth()), patch(
            "instant_ai.server.BLOGGER_LIBRARY", self.library
        ), patch("instant_ai.server.queue_analysis", Mock(side_effect=AssertionError("AI called"))):
            thread.start()
            try:
                media_path = f"/media/blogger/works/{work_key}/video"
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                connection.request("HEAD", media_path)
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 401)
                connection.close()

                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                connection.request("HEAD", media_path, headers={"Cookie": "owner=yes"})
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Accept-Ranges"), "bytes")
                self.assertEqual(response.getheader("Content-Type"), "video/mp4")
                connection.close()

                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                connection.request(
                    "GET",
                    media_path,
                    headers={"Cookie": "owner=yes", "Range": "bytes=0-3"},
                )
                response = connection.getresponse()
                body = response.read()
                self.assertEqual(response.status, 206)
                self.assertEqual(body, b"\x00\x00\x00\x18")
                connection.close()

                categories = {name: [] for name in KEYWORD_CATEGORIES}
                categories["行业与板块"] = ["黄金"]
                for action, payload in (
                    ("title", {"title": "手机修改标题"}),
                    ("video-text", {"text": "手机保存原文"}),
                    ("interpretation", {"text": "手机保存解读"}),
                    ("keywords", {
                        "categories": categories,
                        "keywords": [],
                        "expected_revision": self.library.work_detail(work_key)["keyword_revision"],
                    }),
                ):
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    connection.request(
                        "POST",
                        f"/api/blogger-library/works/{work_key}/{action}",
                        body=body,
                        headers={
                            "Cookie": "owner=yes",
                            "Content-Length": str(len(body)),
                            "Content-Type": "application/json",
                            "X-Instant-AI": "1",
                        },
                    )
                    response = connection.getresponse()
                    result = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                    self.assertTrue(result["saved"])
                    connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
