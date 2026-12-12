from __future__ import annotations

import http.client
import hashlib
import json
import shutil
import subprocess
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
from instant_ai import blogger_processing, blogger_recording_asr, doubao_asr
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

    def test_blogger_limit_accepts_exactly_30_minutes_and_rejects_longer_audio(self):
        output = self.root / "recording.wav"
        rate = 16000
        exact = 30 * 60 * rate
        for extra_frames in (0, 1):
            with self.subTest(extra_frames=extra_frames):
                frames = exact + extra_frames

                def extract(_ffmpeg, _video, path):
                    with wave.open(str(path), "wb") as audio:
                        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                        audio.writeframes(b"\0\0" * frames)

                def check_duration():
                    return doubao_asr.extract_recording(
                        self.wave, output, max_duration_seconds=blogger_processing.MAX_VIDEO_SECONDS,
                        allow_aac_padding=True,
                    )

                with patch.object(doubao_asr, "_find_ffmpeg", return_value="ffmpeg"), \
                        patch.object(doubao_asr, "_extract_audio", side_effect=extract):
                    if extra_frames:
                        with self.assertRaises(doubao_asr.DoubaoAsrUnavailable) as rejected:
                            check_duration()
                        self.assertEqual(rejected.exception.code, "duration_limit")
                    else:
                        self.assertEqual(check_duration(), (exact, rate))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe unavailable")
    def test_aac_tail_padding_is_accepted_only_at_declared_time_limit(self):
        for duration in ("2", "2.005"):
            with self.subTest(duration=duration):
                source = self.root / f"aac-{duration}.mp4"
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
                     "-t", duration, "-c:a", "aac", str(source)],
                    check=True, capture_output=True, timeout=15,
                )
                output = self.root / "decoded.wav"
                if duration == "2":
                    frames, rate = doubao_asr.extract_recording(source, output, max_duration_seconds=2, allow_aac_padding=True)
                    self.assertEqual(frames, 2 * rate)
                    with wave.open(str(output), "rb") as audio:
                        self.assertEqual(audio.getnframes(), frames)
                else:
                    with self.assertRaises(doubao_asr.DoubaoAsrUnavailable) as rejected:
                        doubao_asr.extract_recording(source, output, max_duration_seconds=2, allow_aac_padding=True)
                    self.assertEqual(rejected.exception.code, "duration_limit")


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

    @staticmethod
    def _synthetic_recording(seconds):
        def extract(_source, output, *, max_duration_seconds, allow_aac_padding=False):
            if seconds > max_duration_seconds:
                raise AssertionError("unexpected fixture duration")
            with wave.open(str(output), "wb") as audio:
                audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                for second in range(seconds):
                    audio.writeframesraw(second.to_bytes(2, "little") * 16000)
            return seconds * 16000, 16000
        return extract

    def test_asr_only_is_short_deduped_submission_and_does_not_generate_keywords(self):
        job = self.processor.request_transcription(self.key)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(self.processor.request_transcription(self.key)["job_id"], job["job_id"])
        with patch("instant_ai.blogger_processing.doubao_asr.is_configured", return_value=True), patch.object(blogger_recording_asr, "recognize", return_value={"text": "合成原文", "engine": "test"}) as asr, patch("instant_ai.blogger_processing.model_mr_keywords.extract_keywords") as keywords:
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
            with patch("instant_ai.server.AUTH", fixtures.FakeOwnerAuth()), patch("instant_ai.server.BLOGGER_PROCESSOR", self.processor), patch.object(blogger_recording_asr, "recognize") as provider:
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
        with self.processor.db() as db:
            db.execute("INSERT INTO calls(job_id,phase,day) VALUES(?,'asr',?)", (job["job_id"], self.processor._day()))
        self.processor._update(job["job_id"], "queued", result={"asr_task": {"task_id": task, "duration_seconds": 893, "wait_seconds": 1640}})
        error = doubao_asr.DoubaoAsrUnavailable("https://private.invalid/?token=must-not-leak", code="result_timeout", stage="query")
        with patch.object(doubao_asr, "is_configured", return_value=True), patch.object(doubao_asr, "resume_transcription", side_effect=error):
            self.assertTrue(self.processor.process_one())
        diag = self.library.get_for_mcp("cloud-video:" + self.key)["processing"]
        self.assertEqual(diag["state"], "review")
        self.assertEqual(diag["error_code"], "result_timeout")
        self.assertTrue(diag["has_remote_task"])
        self.assertNotIn("private.invalid", json.dumps(diag))
        self.assertNotIn(task, json.dumps(diag))
        self.assertNotIn("must-not-leak", json.dumps(self.processor.status()))
        self.processor.retry(job["job_id"])
        with patch.object(doubao_asr, "is_configured", return_value=True), patch.object(blogger_recording_asr, "recognize") as submit, patch.object(doubao_asr, "resume_transcription", return_value={"text": "已完成原文", "engine": "test"}) as resume:
            self.assertTrue(self.processor.process_one())
        submit.assert_not_called(); resume.assert_called_once_with(task, 893.0, scope="blogger")
        with self.processor.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls WHERE phase='asr'").fetchone()[0], 1)

    def test_known_whole_recording_timeout_retries_in_full_ordered_segments(self):
        job_id = self.processor.request_transcription(self.key)["job_id"]
        old_id = str(uuid.uuid4())
        self.processor._update(job_id, "review", result={
            "asr_task": {"task_id": old_id, "duration_seconds": 893},
            "last_error": {"code": "recognition_rejected", "stage": "query", "provider_code": "55001010"},
        })
        self.assertFalse(self.processor.process_one())
        self.assertIn("豆包识别耗时过长", self.processor.work_status(self.key)["error_message"])
        self.processor.retry(job_id)
        store = AsrAudioStore(self.fixture.root / "segment-leases")
        segment_ids, frame_counts, queries = [], [], []
        actual_audio = hashlib.sha256()

        def provider(url, headers, payload, timeout):
            task_id = headers["X-Api-Request-Id"]
            if url == doubao_asr.ASR_SUBMIT_URL:
                self.assertTrue(self.processor.work_status(self.key)["has_remote_task"])
                self.assertNotEqual(task_id, old_id)
                segment_ids.append(task_id)
                link = urlsplit(payload["audio"]["url"])
                local = store.resolve(link.path.rsplit("/", 1)[-1], parse_qs(link.query)["token"][0])
                with wave.open(str(local), "rb") as audio:
                    frame_counts.append(audio.getnframes())
                    self.assertLessEqual(audio.getnframes(), 5 * 60 * 16000)
                    actual_audio.update(audio.readframes(audio.getnframes()))
                return {"X-Api-Status-Code": "20000000"}, {}
            self.assertEqual(len(segment_ids), 3)
            index = segment_ids.index(task_id)
            first = task_id not in queries
            queries.append(task_id)
            if first and index < 2:
                return {"X-Api-Status-Code": str(20000002 - index)}, {}
            return {"X-Api-Status-Code": "20000000"}, {"result": {"text": f"第{index + 1}段"}}

        with patch.object(doubao_asr, "is_configured", return_value=True), \
                patch.object(doubao_asr, "extract_recording", side_effect=self._synthetic_recording(893)) as extract, \
                patch.object(doubao_asr, "ASR_AUDIO_STORES", {"blogger": store}), \
                patch.object(doubao_asr, "_headers", side_effect=lambda task: {"X-Api-Request-Id": task}), \
                patch.object(doubao_asr, "_post_json", side_effect=provider), \
                patch.object(blogger_recording_asr.time, "sleep"), \
                patch.object(doubao_asr, "resume_transcription") as old_query:
            self.assertTrue(self.processor.process_one())
        extract.assert_called_once()
        old_query.assert_not_called()
        expected_audio = hashlib.sha256()
        for second in range(893):
            expected_audio.update(second.to_bytes(2, "little") * 16000)
        self.assertEqual(sum(frame_counts), 893 * 16000)
        self.assertEqual(actual_audio.digest(), expected_audio.digest())
        self.assertEqual(self.library.saved_transcription(self.key)["text"], "第1段\n第2段\n第3段")
        diagnosis = self.processor.work_status(self.key)
        self.assertEqual(diagnosis["asr_progress"]["complete"], 3)
        self.assertEqual(diagnosis["state"], "done")
        self.assertNotIn(segment_ids[0], json.dumps(diagnosis))
        self.assertFalse(list(store.root.glob("*.wav")))

    def test_segment_retry_preserves_completed_and_ambiguous_requests(self):
        job = self.processor.request_transcription(self.key)
        ids, queried = [], []

        def submit(_path, _work_id, task_id, *, checkpoint, **_):
            checkpoint()
            ids.append(task_id)

        def query(task_id, *, timeout):
            queried.append(task_id)
            if len(ids) == 3:
                if task_id == ids[1]:
                    raise doubao_asr.DoubaoAsrUnavailable("terminal", code="recognition_rejected", stage="query", provider_code="55001010")
                if task_id == ids[2]:
                    raise doubao_asr.DoubaoAsrUnavailable("private response", code="http_403", stage="query")
            return "done", {ids[0]: "一", ids[2]: "三", ids[-1]: "二"}[task_id]

        with patch.object(doubao_asr, "is_configured", return_value=True), \
                patch.object(doubao_asr, "extract_recording", side_effect=self._synthetic_recording(893)), \
                patch.object(doubao_asr, "submit_recording", side_effect=submit), \
                patch.object(doubao_asr, "revoke_recording"), \
                patch.object(doubao_asr, "query_recording", side_effect=query):
            self.assertTrue(self.processor.process_one())
            self.assertEqual(self.processor.work_status(self.key)["asr_progress"]["complete"], 1)
            self.assertIsNone(self.library.saved_transcription(self.key))
            self.assertFalse(self.processor.process_one())
            self.processor.retry(job["job_id"])
            queried.clear()
            self.assertTrue(self.processor.process_one())
        self.assertEqual(len(ids), 4)
        self.assertEqual(queried, [ids[3], ids[2]])
        self.assertEqual(self.library.saved_transcription(self.key)["text"], "一\n二\n三")
        with self.processor.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls WHERE job_id=?", (job["job_id"],)).fetchone()[0], 4)

    def test_owner_approved_audio_recovery_preserves_results_and_shortens_confirmed_timeouts(self):
        media_hash = hashlib.sha256(b"synthetic MP3").hexdigest()
        dedupe = f"audio-asr:{self.key}:{media_hash}"
        job_id = self.processor._enqueue(self.key, dedupe, "audio_asr", False, "")["job_id"]
        old_tasks = [str(uuid.uuid4()) for _ in range(6)]
        rate = 16000
        parts = [{"end": index * 4 * rate, "task_id": task, "state": "recognizing"}
                 for index, task in enumerate(old_tasks, 1)]
        parts[0].update(state="done", text="一段")
        parts[2].update(state="done", text="三段")
        for index in (1, 3):
            parts[index].update(state="failed", terminal_code="55001010")
        self.processor._update(job_id, "review", result={
            "asr_batch": {"media_hash": media_hash, "frames": 24 * rate, "rate": rate, "parts": parts},
            "last_error": {"code": "recognition_rejected", "stage": "query", "provider_code": "55001010"},
        })
        self.assertFalse(self.processor.resume_approved_audio_retry())
        updated = self.processor.work_status(self.key)["updated"]
        fingerprint = hashlib.sha256(f"{job_id}\n{updated}\n{dedupe}".encode()).hexdigest()
        submitted, queries = {}, []
        replacement_text = ["二上", "二下", "四上", "四下", "五上", "五下"]
        sampled_starts = []

        def submit(path, _work_id, task_id, *, checkpoint, **_):
            checkpoint()
            with wave.open(str(path), "rb") as recording:
                self.assertEqual(recording.getnframes(), 2 * rate)
                sampled_starts.append(int.from_bytes(recording.readframes(1), "little"))
            submitted[task_id] = replacement_text[len(submitted)]

        def query(task_id, *, timeout):
            queries.append(task_id)
            if task_id == old_tasks[4]:
                raise doubao_asr.DoubaoAsrUnavailable(
                    "terminal", code="recognition_rejected", stage="query", provider_code="55001010",
                )
            if task_id == old_tasks[5]:
                return "done", "六段"
            return "done", submitted[task_id]

        with patch.object(blogger_processing, "APPROVED_AUDIO_RETRY_DIGEST", fingerprint), \
                patch.object(blogger_processing, "APPROVED_AUDIO_RETRY_EXPIRES", 2**62), \
                patch.object(doubao_asr, "is_configured", return_value=True), \
                patch.object(self.library, "companion_audio_asset", return_value=(self.fixture.root / "audio.mp3", media_hash)), \
                patch.object(doubao_asr, "extract_recording", side_effect=self._synthetic_recording(24)), \
                patch.object(doubao_asr, "submit_recording", side_effect=submit), \
                patch.object(doubao_asr, "revoke_recording"), \
                patch.object(doubao_asr, "query_recording", side_effect=query):
            self.assertTrue(self.processor.resume_approved_audio_retry())
            self.assertFalse(self.processor.resume_approved_audio_retry())
            self.assertTrue(self.processor.process_one())
            self.assertFalse(self.processor.resume_approved_audio_retry())
        self.assertEqual(queries, old_tasks[4:] + list(submitted))
        self.assertEqual(sampled_starts, [4, 6, 12, 14, 16, 18])
        self.assertEqual(self.library.saved_transcription(self.key)["text"],
                         "一段\n二上\n二下\n三段\n四上\n四下\n五上\n五下\n六段")
        self.assertEqual(self.processor.work_status(self.key)["state"], "done")
        self.assertFalse(self.processor.status()["enabled"])

    def test_segment_plan_finishes_paid_parts_before_pausing_for_daily_cap(self):
        job = self.processor.request_transcription(self.key)
        current_day = ["2026-12-08"]
        with self.processor.db() as db:
            db.executemany("INSERT INTO calls(job_id,phase,day) VALUES(?,'asr',?)", [(1, current_day[0])] * 19)
        ids = []

        def submit(_path, _work_id, task_id, *, checkpoint, **_):
            checkpoint()
            ids.append(task_id)

        with patch.object(self.processor, "_day", side_effect=lambda: current_day[0]), \
                patch.object(doubao_asr, "is_configured", return_value=True), \
                patch.object(doubao_asr, "extract_recording", side_effect=self._synthetic_recording(1200)), \
                patch.object(doubao_asr, "submit_recording", side_effect=submit), \
                patch.object(doubao_asr, "revoke_recording"), \
                patch.object(doubao_asr, "query_recording", side_effect=lambda task, **_: ("done", str(ids.index(task) + 1))):
            self.assertTrue(self.processor.process_one())
            paused = self.processor.work_status(self.key)
            self.assertEqual((paused["state"], paused["asr_progress"]["complete"]), ("quota", 1))
            self.assertEqual(self.processor.request_transcription(self.key)["job_id"], job["job_id"])
            self.assertIsNone(self.library.saved_transcription(self.key))
            self.assertFalse(self.processor.process_one())
            current_day[0] = "2026-12-09"
            self.assertTrue(self.processor.process_one())
        self.assertEqual(len(ids), 4)
        self.assertEqual(self.library.saved_transcription(self.key)["text"], "1\n2\n3\n4")

    def test_retry_of_previously_too_long_video_saves_all_five_parts_in_order(self):
        self._check_duration_retry(duration=1284, previous_limit=20 * 60, expected_parts=5)

    def test_retry_of_half_hour_video_saves_all_six_parts_in_order(self):
        self._check_duration_retry(duration=30 * 60, previous_limit=25 * 60, expected_parts=6)

    def _check_duration_retry(self, *, duration, previous_limit, expected_parts):
        job_id = self.processor.request_pipeline(self.key)["job_id"]
        segment_ids, frame_counts = [], []
        make_recording = self._synthetic_recording(duration)

        def extract(_ffmpeg, source, path):
            make_recording(source, path, max_duration_seconds=duration)

        def submit(path, _work_id, task_id, *, checkpoint, **_):
            checkpoint()
            segment_ids.append(task_id)
            with wave.open(str(path), "rb") as audio:
                frame_counts.append(audio.getnframes())

        with patch.object(doubao_asr, "is_configured", return_value=True), \
                patch.object(doubao_asr, "_find_ffmpeg", return_value="ffmpeg"), \
                patch.object(doubao_asr, "_extract_audio", side_effect=extract), \
                patch.object(doubao_asr, "submit_recording", side_effect=submit) as submissions, \
                patch.object(doubao_asr, "revoke_recording"), \
                patch.object(blogger_processing.model_mr_keywords, "is_configured", return_value=False), \
                patch.object(doubao_asr, "query_recording", side_effect=lambda task, **_: ("done", str(segment_ids.index(task) + 1))):
            with patch.object(blogger_processing, "MAX_VIDEO_SECONDS", previous_limit):
                self.assertTrue(self.processor.process_one())
            self.assertFalse(self.processor.process_one())
            submissions.assert_not_called()
            old = self.processor.work_status(self.key)
            self.assertEqual((old["state"], old["error_code"], old["has_remote_task"]), ("review", "duration_limit", False))
            self.assertIn("当前每条最长 30 分钟", old["error_message"])
            self.assertEqual(self.processor.status()["max_video_minutes"], 30)

            self.processor.retry(job_id)
            self.assertTrue(self.processor.process_one())

        self.assertEqual(len(segment_ids), expected_parts)
        self.assertEqual(len(set(segment_ids)), expected_parts)
        self.assertEqual(sum(frame_counts), duration * 16000)
        self.assertLessEqual(max(frame_counts), 5 * 60 * 16000)
        self.assertLessEqual(max(frame_counts) - min(frame_counts), 1)
        expected_text = "\n".join(str(part) for part in range(1, expected_parts + 1))
        self.assertEqual(self.library.processing_detail(self.key)["video_text"]["text"], expected_text)
        self.assertEqual(self.processor.work_status(self.key)["asr_progress"]["complete"], expected_parts)
        with self.processor.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calls WHERE job_id=?", (job_id,)).fetchone()[0], expected_parts)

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
