from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
import uuid
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import test_blogger_library as fixtures
from instant_ai import doubao_asr
from instant_ai.asr_audio import AsrAudioStore
from instant_ai.blogger_processing import BloggerProcessor
from instant_ai.server import InstantAIHandler


class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = AsrAudioStore(self.root / "leases")
        self.wave = self.root / "source.wav"
        with wave.open(str(self.wave), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 16000)

    def test_capability_hash_expiry_permissions_and_path_isolation(self):
        task = uuid.uuid4().hex
        with patch("instant_ai.asr_audio.time.time", return_value=100):
            url = self.store.create(task, self.wave, ttl=300)
        token = parse_qs(urlsplit(url).query)["token"][0]
        metadata = self.store.root / (task + ".json")
        self.assertNotIn(token, metadata.read_text())
        self.assertEqual(metadata.stat().st_mode & 0o777, 0o600)
        with patch("instant_ai.asr_audio.time.time", return_value=200):
            target = self.store.resolve(task, token)
            self.assertEqual(target.read_bytes(), self.wave.read_bytes())
            self.assertIsNone(self.store.resolve(task, "x" * 43))
            self.assertIsNone(self.store.resolve("../source", token))
            target.unlink()
            target.symlink_to(self.wave)
            self.assertIsNone(self.store.resolve(task, token))
            target.unlink()
            target.write_bytes(self.wave.read_bytes())
        with patch("instant_ai.asr_audio.time.time", return_value=401):
            self.assertIsNone(self.store.resolve(task, token))
        self.assertFalse(target.exists())
        self.assertFalse(metadata.exists())

    def test_supplier_fetch_requires_only_its_task_token_and_never_owner_video_access(self):
        task = uuid.uuid4().hex
        url = self.store.create(task, self.wave)
        path = urlsplit(url).path + "?" + urlsplit(url).query
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch("instant_ai.server.ASR_AUDIO_STORES", {"blogger": self.store}), patch("instant_ai.server.AUTH", fixtures.FakeOwnerAuth()):
                def call(target, method="GET", headers=None):
                    c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    c.request(method, target, headers=headers or {})
                    r = c.getresponse(); data = r.read(); code = r.status; h = dict(r.getheaders()); c.close()
                    return code, data, h
                code, data, headers = call(path)
                self.assertEqual((code, data), (200, self.wave.read_bytes()))
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(call(path, "HEAD")[0:2], (200, b""))
                self.assertEqual(call(path, headers={"Range": "bytes=4-9"})[:2], (206, data[4:10]))
                self.assertEqual(call(urlsplit(url).path)[0], 404)
                self.assertEqual(call(path + "x")[0], 404)
                self.assertEqual(call("/media/blogger/works/" + "a" * 64 + "/video")[0], 401)
                self.assertEqual(call("/api/blogger-library/processing")[0], 401)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_2_15_and_20_minute_inputs_submit_small_url_payload_and_keep_whole_audio(self):
        for duration in (120, 900, 1200):
            with self.subTest(duration=duration):
                def extract(_ffmpeg, _video, output):
                    with wave.open(str(output), "wb") as audio:
                        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                        audio.writeframes(b"\0\0" * (16000 * duration))
                seen = []
                def post(url, headers, payload, timeout):
                    seen.append(url)
                    self.assertEqual(url, doubao_asr.ASR_SUBMIT_URL)
                    self.assertIn("url", payload["audio"])
                    self.assertNotIn("data", payload["audio"])
                    self.assertLess(len(json.dumps(payload)), 4096)
                    u = urlsplit(payload["audio"]["url"])
                    p = self.store.resolve(u.path.rsplit("/", 1)[-1], parse_qs(u.query)["token"][0])
                    with wave.open(str(p), "rb") as audio:
                        self.assertEqual(audio.getnframes() / audio.getframerate(), duration)
                    return {"X-Api-Status-Code": "20000000"}, {}
                checkpoints = []
                with patch.object(doubao_asr, "is_configured", return_value=True), patch.object(doubao_asr, "_find_ffmpeg", return_value="ffmpeg"), patch.object(doubao_asr, "_extract_audio", side_effect=extract), patch.object(doubao_asr, "ASR_AUDIO_STORES", {"model-mr": self.store}), patch.object(doubao_asr, "_headers", return_value={}), patch.object(doubao_asr, "_post_json", side_effect=post), patch.object(doubao_asr, "_wait_for_result", return_value={"result": {"text": "合成原文"}}) as wait:
                    result = doubao_asr.transcribe_video(self.wave, 1, max_duration_seconds=1200, checkpoint=checkpoints.append)
                self.assertEqual(result["text"], "合成原文")
                self.assertEqual(len(seen), 1)
                self.assertEqual(checkpoints[0]["duration_seconds"], duration)
                self.assertEqual(wait.call_args.kwargs["timeout_seconds"], doubao_asr.result_wait_seconds(duration))
                self.assertFalse(list(self.store.root.glob("*.wav")))

    def test_query_network_recovery_and_resume_never_submit_again(self):
        responses = [doubao_asr.DoubaoAsrUnavailable("private", code="request_timeout"),
                     ({"X-Api-Status-Code": "20000001"}, {}),
                     ({"X-Api-Status-Code": "20000000"}, {"result": {"text": "合成结果"}})]
        with patch.object(doubao_asr, "_headers", return_value={}), patch.object(doubao_asr, "_post_json", side_effect=responses) as post, patch.object(doubao_asr.time, "sleep"):
            result = doubao_asr.resume_transcription(str(uuid.uuid4()), 900)
        self.assertEqual(result["text"], "合成结果")
        self.assertTrue(all(call.args[0] == doubao_asr.ASR_QUERY_URL for call in post.call_args_list))


class BloggerAsrQueueTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BloggerLibraryTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.library = self.fixture.library
        _, self.key = self.fixture._insert_work("asr-only", source_work_id="synthetic-asr", revision=1,
            transport_status="transport_completed", media_state="verified", comments_state="verified")
        self.processor = BloggerProcessor(self.library)
        self.processor.set_enabled(False)

    def test_asr_only_is_short_deduped_submission_and_does_not_generate_keywords(self):
        job = self.processor.request_transcription(self.key)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(self.processor.request_transcription(self.key)["job_id"], job["job_id"])
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch("instant_ai.blogger_processing.doubao_asr.transcribe_video", return_value={"text": "合成原文", "engine": "test"}) as asr, patch("instant_ai.blogger_processing.model_mr_keywords.extract_keywords") as keywords:
            self.assertTrue(self.processor.process_one())
        asr.assert_called_once(); keywords.assert_not_called()
        detail = self.library.work_detail(self.key)
        self.assertEqual(detail["video_text"]["text"], "")
        self.assertEqual(detail["transcripts"][0]["text"], "合成原文")
        self.assertEqual(self.processor.status()["items"][0]["steps"]["keywords"]["state"], "skipped")
        self.assertEqual(self.processor.request_transcription(self.key)["text"], "合成原文")

    def test_async_route_requires_owner_csrf_and_billing_without_running_provider(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), InstantAIHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def call(headers, body):
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            c.request("POST", "/api/blogger-library/works/" + self.key + "/doubao-transcribe", json.dumps(body),
                      {"Content-Type": "application/json", **headers})
            response = c.getresponse(); status = response.status; data = json.loads(response.read()); c.close()
            return status, data
        try:
            with patch("instant_ai.server.AUTH", fixtures.FakeOwnerAuth()), patch("instant_ai.server.BLOGGER_PROCESSOR", self.processor), patch("instant_ai.doubao_asr.transcribe_video") as provider:
                self.assertEqual(call({"X-Instant-AI": "1"}, {"confirm_billing": True})[0], 401)
                self.assertEqual(call({"Cookie": "owner=yes"}, {"confirm_billing": True})[0], 403)
                headers = {"X-Instant-AI": "1", "Cookie": "owner=yes"}
                self.assertEqual(call(headers, {})[0], 400)
                first = call(headers, {"confirm_billing": True})
                second = call(headers, {"confirm_billing": True})
                self.assertEqual(first[0], 200)
                self.assertEqual(first[1]["job_id"], second[1]["job_id"])
                self.assertEqual(first[1]["state"], "queued")
                provider.assert_not_called()
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_explicit_retry_queries_durable_uuid_without_a_second_charge_or_secret_leak(self):
        job = self.processor.request_transcription(self.key)
        task = str(uuid.uuid4())
        def pending(*args, checkpoint, **kwargs):
            checkpoint({"task_id": task, "duration_seconds": 893, "wait_seconds": 1640})
            raise doubao_asr.DoubaoAsrUnavailable("https://private.invalid/?token=must-not-leak", code="result_timeout", stage="query")
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch("instant_ai.blogger_processing.doubao_asr.transcribe_video", side_effect=pending):
            self.assertTrue(self.processor.process_one())
        diag = self.library.get_for_mcp("cloud-video:" + self.key)["processing"]
        self.assertEqual(diag["state"], "review")
        self.assertEqual(diag["error_code"], "result_timeout")
        self.assertTrue(diag["has_remote_task"])
        self.assertNotIn("private.invalid", json.dumps(diag))
        self.assertNotIn(task, json.dumps(diag))
        self.assertNotIn("must-not-leak", json.dumps(self.processor.status()))
        self.processor.retry(job["job_id"])
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch("instant_ai.blogger_processing.doubao_asr.transcribe_video") as submit, patch("instant_ai.blogger_processing.doubao_asr.resume_transcription", return_value={"text": "已完成原文", "engine": "test"}) as resume:
            self.assertTrue(self.processor.process_one())
        submit.assert_not_called(); resume.assert_called_once_with(task, 893.0, scope="blogger")
        with self.processor.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls WHERE phase='asr'").fetchone()[0], 1)

    def test_old_review_has_no_invented_cause_and_mcp_diagnostics_do_not_create_queue(self):
        from instant_ai.blogger_library import BloggerLibrary
        missing = BloggerProcessor(BloggerLibrary(self.fixture.root / "unused"))
        self.assertEqual(missing.work_status(self.key)["state"], "not_requested")
        self.assertFalse(missing.path.exists())
        before = self.processor.path.stat().st_mtime_ns
        self.assertEqual(self.library.get_for_mcp("cloud-video:" + self.key)["processing"]["state"], "not_requested")
        self.assertEqual(self.processor.path.stat().st_mtime_ns, before)
        job = self.processor.request_transcription(self.key)
        self.processor._update(job["job_id"], "review")
        d = self.processor.work_status(self.key)
        self.assertEqual(d["error_code"], "")
        self.assertIn("未保留具体失败原因", d["note"])


if __name__ == "__main__":
    unittest.main()
