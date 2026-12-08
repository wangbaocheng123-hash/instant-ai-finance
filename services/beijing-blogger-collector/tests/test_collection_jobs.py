from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mx_agent.collection_errors import failure_code
from mx_agent.collection_jobs import CollectionJobs
from mx_agent.single_video import VideoLinkError, normalize_video_links
from mx_agent import creator_sync
from mx_agent.creator_sync import CreatorSyncService
from mx_agent.creators import CreatorSyncManager
from mx_agent.downloader_engine.profile_monitor import ProfileVideo
from mx_agent.downloader_engine.douyin_core import ParseError
from mx_agent.storage import Storage
import test_creator_sync

URL = "https://www.douyin.com/video/7678988051075051365"
URL2 = "https://www.douyin.com/video/7678988051075051366"
OPTIONS = {"comment_collect_minutes": 5, "comment_limit": 5000, "comments_enabled": True,
           "videos_only": False, "force_comments": False, "redownload": False}


class CollectionJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []
        self.queue = CollectionJobs(self.root / "jobs.sqlite3", self.execute)

    def tearDown(self):
        self.queue.stop()
        self.queue.join(2)
        self.temp.cleanup()

    def execute(self, job):
        self.calls.append(job)
        return {"source_work_id": job["video_url"].rsplit("/",1)[-1], "local_video_id": 12}

    def test_batch_accepts_share_text_preserves_order_and_deduplicates(self):
        links = normalize_video_links(f"第一条 {URL}?from=share\n第二条 {URL2}\n重复 {URL}")
        self.assertEqual(links, [URL, URL2])
        result = self.queue.enqueue("one", links, OPTIONS)
        self.assertEqual(result["added"], 2)
        self.assertEqual(self.calls, [])
        self.queue.run_one(); self.queue.run_one()
        self.assertEqual([job["video_url"] for job in self.calls], [URL, URL2])

    def test_invalid_or_oversized_batch_enqueues_nothing(self):
        for text in (f"{URL}\nhttp://127.0.0.1/private", "\n".join([URL] * 21), "没有链接", "x"*16001):
            with self.assertRaises(VideoLinkError):
                self.queue.enqueue("one", normalize_video_links(text), OPTIONS)
        self.assertEqual(self.queue.snapshot()["jobs"], [])

    def test_active_duplicate_is_same_job_and_different_creators_stay_separate(self):
        first = self.queue.enqueue("one", [URL], OPTIONS)
        second = self.queue.enqueue("one", [URL], OPTIONS)
        self.assertEqual(second["added"], 0)
        self.assertEqual(first["job_ids"], second["job_ids"])
        self.assertEqual(self.queue.enqueue("other", [URL], OPTIONS)["added"], 1)

    def test_lost_submission_receipt_replays_even_after_completion_and_restart(self):
        request_id = "1" * 32
        first = self.queue.enqueue("one", [URL, URL2], OPTIONS, request_id=request_id)
        self.assertTrue(self.queue.run_one())
        self.assertTrue(self.queue.run_one())
        reopened = CollectionJobs(self.queue.path, self.execute)
        self.assertEqual(reopened.enqueue("one", [URL, URL2], OPTIONS, request_id=request_id), first)
        self.assertEqual(reopened.snapshot()["counts"], {"succeeded": 2})
        with self.assertRaises(VideoLinkError):
            reopened.enqueue("one", [URL], OPTIONS, request_id=request_id)
        self.assertEqual(reopened.enqueue("one", [URL], OPTIONS, request_id="2" * 32)["added"], 1)

    def test_failed_job_does_not_block_next_and_errors_are_redacted(self):
        self.queue.enqueue("one", [URL, URL2], OPTIONS)
        def execute(job):
            if job["video_url"] == URL:
                raise RuntimeError("secret=hidden /private/path https://signed.invalid/token")
            return {"local_video_id": 7}
        self.queue.execute = execute
        self.queue.run_one(); self.queue.run_one()
        snapshot = self.queue.snapshot()
        self.assertEqual(snapshot["counts"], {"failed": 1, "succeeded": 1})
        for text in ("secret", "/private", "signed.invalid", "hidden"):
            self.assertNotIn(text, json.dumps(snapshot))

    def test_partial_retry_keeps_original_budget_reuses_media_and_joins_tail(self):
        job_id = self.queue.enqueue("one", [URL], {**OPTIONS, "redownload": True})["job_ids"][0]
        self.queue.execute = lambda job: {"local_video_id": 4, "failure_code": "comments_failed"}
        self.queue.run_one()
        self.assertEqual(self.queue.snapshot()["jobs"][0]["state"], "partial")
        self.queue.enqueue("other", [URL2], {**OPTIONS, "comment_collect_minutes": 0, "videos_only": True})
        self.queue.action(job_id, "retry")
        self.queue.execute = self.execute
        self.queue.run_one(); self.queue.run_one()
        self.assertEqual([job["creator_id"] for job in self.calls], ["other", "one"])
        options = self.calls[-1]["options"]
        self.assertEqual(options["comment_collect_minutes"], 5)
        self.assertFalse(options["redownload"])
        self.assertEqual(self.queue.snapshot()["jobs"][0]["attempts"], 2)

    def test_cancel_only_waiting_and_retries_cannot_duplicate_active_job(self):
        job_id = self.queue.enqueue("one", [URL], OPTIONS)["job_ids"][0]
        self.queue.action(job_id, "cancel")
        self.assertFalse(self.queue.run_one())
        self.queue.enqueue("one", [URL], OPTIONS)
        with self.assertRaises(VideoLinkError):
            self.queue.action(job_id, "retry")
        self.queue.run_one()
        with self.assertRaises(VideoLinkError):
            self.queue.action(self.queue.snapshot()["jobs"][0]["id"], "cancel")

    def test_waiting_jobs_survive_reopen_running_becomes_manual_retry(self):
        interrupted = self.queue.enqueue("one", [URL], OPTIONS)["job_ids"][0]
        waiting = self.queue.enqueue("other", [URL2], OPTIONS)["job_ids"][0]
        with self.queue.connect() as db:
            db.execute("UPDATE collection_jobs SET state='running' WHERE id=?", (interrupted,))
        done = threading.Event()
        def execute(job):
            self.calls.append(job); done.set(); return {}
        reopened = CollectionJobs(self.queue.path, execute)
        reopened.start()
        try:
            self.assertTrue(done.wait(2))
        finally:
            reopened.stop(); reopened.join(2)
        rows = {job["id"]: job for job in reopened.snapshot()["jobs"]}
        self.assertEqual(rows[interrupted]["failure_code"], "task_interrupted")
        self.assertEqual([job["id"] for job in self.calls], [waiting])

    def test_can_enqueue_while_worker_is_busy(self):
        started, release, second_done = threading.Event(), threading.Event(), threading.Event()
        def execute(job):
            self.calls.append(job)
            if job["video_url"] == URL:
                started.set(); release.wait(3)
            else:
                second_done.set()
            return {}
        self.queue.execute = execute
        self.queue.enqueue("one", [URL], OPTIONS)
        self.queue.start()
        self.assertTrue(started.wait(2))
        self.queue.enqueue("one", [URL2], OPTIONS)
        self.assertEqual(self.queue.snapshot()["counts"], {"queued": 1, "running": 1})
        release.set()
        self.assertTrue(second_done.wait(2))
        self.assertEqual([job["video_url"] for job in self.calls], [URL, URL2])

    def test_queue_limit_rolls_back_entire_batch(self):
        urls = [f"https://www.douyin.com/video/{7000000000000000000+i}" for i in range(99)]
        self.queue.enqueue("one", urls, OPTIONS)
        with self.assertRaises(VideoLinkError):
            self.queue.enqueue("one", [URL, URL2], OPTIONS)
        self.assertEqual(self.queue.snapshot()["counts"], {"queued": 99})

    def test_manager_executes_under_existing_browser_lock(self):
        manager = CreatorSyncManager(object(), object(), automatic_rotation=False)
        def execute(**kwargs):
            self.assertTrue(manager._execution_lock.locked())
            self.assertEqual(kwargs["job_options"], OPTIONS)
        service = SimpleNamespace(_stop_event=threading.Event(), _perform_cycle_unlocked=execute, status=lambda: {"last_attempt": {"local_video_id": 8}})
        with patch.object(manager, "ensure", return_value=service):
            outcome = manager.execute_video_job({"creator_id": "one", "video_url": URL, "options": OPTIONS})
        self.assertEqual(outcome, {"local_video_id": 8})


class CollectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage = Storage(self.root / "library.sqlite3")
        settings = test_creator_sync.CreatorSyncTests().make_settings()
        self.patches = [patch.object(creator_sync, "RUNTIME_DIR", self.root / "runtime"),
            patch.object(creator_sync, "PROFILE_DIR", self.root / "profile"),
            patch.object(creator_sync, "STATE_PATH", self.root / "state.json")]
        for item in self.patches: item.start()
        self.service = CreatorSyncService(settings, self.storage, content_root=self.root / "media")
        self.video = ProfileVideo(video_id=URL.rsplit("/", 1)[-1], url=URL, title="测试视频", created_at=creator_sync.video_created_at(URL.rsplit("/",1)[-1]))

    def tearDown(self):
        for item in reversed(self.patches): item.stop()
        self.temp.cleanup()

    def seed(self):
        output = self.service.video_dir / f"old_{self.video.video_id}.mp4"
        output.write_bytes(b"old-video" * 300)
        local_id = self.service._register_video(self.video, output=output, creator="新博主", title="已保存标题")
        self.service._state["videos"][self.video.video_id] = {"file_path":str(output), "local_video_id":local_id}
        self.storage.upsert_comment({"video_id":local_id, "source_comment_id":"existing", "text":"保留评论"})
        return output, local_id

    def test_redownload_validates_separate_file_preserves_work_asset_comments_and_original(self):
        old, local_id = self.seed()
        asset_id = self.storage.list_assets(local_id)[0]["id"]
        result = SimpleNamespace(video_id=self.video.video_id, title="新视频标题")
        def download(_result, destination, **kwargs):
            self.assertTrue(old.is_file())
            output = destination / f"{kwargs['custom_filename']}.mp4"
            self.assertNotEqual(output, old)
            output.write_bytes(b"new-video" * 400)
            return output
        with patch.object(creator_sync, "DouyinResolver") as resolver, \
             patch.object(creator_sync, "download_video", side_effect=download), \
             patch.object(creator_sync, "inspect_mp4", return_value={"has_mdat":True,"has_video":True}):
            resolver.return_value.resolve.return_value = result
            new_id, changed = self.service._ensure_video(self.video, creator="新博主", force_redownload=True)
        self.assertTrue(changed)
        self.assertEqual(new_id, local_id)
        self.assertEqual(self.storage.count_comments(local_id), 1)
        assets = self.storage.list_assets(local_id)
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["id"], asset_id)
        self.assertEqual(Path(assets[0]["local_path"]).read_bytes(), b"new-video"*400)
        self.assertEqual(old.read_bytes(), b"old-video"*300)
        self.assertEqual(self.service._existing_video_file(self.video.video_id), Path(assets[0]["local_path"]))
        with patch.object(creator_sync, "DouyinResolver") as resolver:
            self.service._ensure_video(self.video, creator="新博主")
            resolver.assert_not_called()

    def test_failed_refresh_keeps_original_asset_and_saved_file(self):
        old, local_id = self.seed()
        before = self.storage.list_assets(local_id)
        with patch.object(creator_sync, "DouyinResolver") as resolver:
            resolver.return_value.resolve.side_effect = ParseError("解析超时：没有捕获到可下载的作品 MP4。")
            with self.assertRaises(ParseError):
                self.service._ensure_video(self.video, creator="新博主", force_redownload=True)
        self.assertEqual(self.storage.list_assets(local_id), before)
        self.assertEqual(self.service._existing_video_file(self.video.video_id), old)

    def test_empty_comment_exception_is_classified_and_persisted_with_retry_link(self):
        self.seed()
        with patch.object(self.service, "_collect_and_merge_comments", side_effect=TimeoutError()):
            self.service._perform_cycle_unlocked(manual=True, force_comments=False, video_url=URL, job_options=OPTIONS)
        attempt = self.service.status()["last_attempt"]
        self.assertEqual(attempt["failure_code"], "comments_failed")
        self.assertEqual(attempt["video_url"], URL)
        self.assertGreater(attempt["local_video_id"], 0)
        saved = json.loads(self.service.state_path.read_text())
        self.assertEqual(saved["last_attempt"]["failure_code"], "comments_failed")

    def test_zero_and_five_minute_job_options_override_later_setting_changes(self):
        self.seed()
        self.service.settings.creator_comment_collect_minutes = 0
        with patch.object(self.service, "_collect_and_merge_comments", return_value={"seen":0,"created":0,"updated":0}) as collect:
            self.service._perform_cycle_unlocked(manual=True, force_comments=False, video_url=URL, job_options=OPTIONS)
            self.assertEqual(collect.call_args.kwargs["minutes"], 5)
            collect.reset_mock()
            self.service.settings.creator_comment_collect_minutes = 5
            self.service._perform_cycle_unlocked(manual=True, force_comments=True, video_url=URL,
                job_options={**OPTIONS,"comment_collect_minutes":0,"videos_only":True})
            collect.assert_not_called()

    def test_legacy_failed_entry_retains_safe_retry_target_after_restart(self):
        self.service._state["videos"][self.video.video_id] = {"last_error":"解析超时：没有捕获到可下载的作品 MP4。", "last_error_at":"2026-12-08T12:00:00Z"}
        status = self.service.status()
        self.assertEqual(status["last_attempt"]["video_url"], URL)
        self.assertEqual(status["last_error_code"], "video_parse_timeout")
        self.assertEqual(failure_code(TimeoutError(), "comments"), "comments_failed")
