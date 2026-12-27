from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instant_ai import robot_channels, robot_gpt, robot_gpt_mcp, robot_monitor


NOW = datetime(2026, 12, 26, 1, tzinfo=timezone.utc)
TARGET = date(2026, 12, 25)


def report(day=TARGET, state="partial", relevant=True):
    start = datetime.combine(day, time(), robot_monitor.ZONE)
    end = start + timedelta(days=1)
    return {
        "schema_version": 1, "day": day.isoformat(), "window": {"start": start.isoformat(), "end": end.isoformat()},
        "generated_at": end.isoformat(),
        "scope": {"state": state, "sample": "测试固定样本", "method": "枚举该渠道日刊",
                  "regions": ["亚洲"], "languages": ["中文"], "confidence": "测试",
                  },
        "sources": [{"id": "release", "url": f"https://source.example.org/news/{day}",
                     "title": "Robot example release", "kind": "primary", "published_at": day.isoformat()}],
        "articles": [{"source_id": "release", "cohort": "fixed" if state == "complete" else "discovery", "relevant": relevant, "tone": "positive" if relevant else "unknown",
                      "categories": ["人形机器人"] if relevant else [], "companies": []}],
        "events": ([{"id": "event", "title": "机器人执行器验证", "kind": "technology",
                     "status": "confirmed", "summary": "单纯测试回传数据契约", "source_ids": ["release"]}] if relevant else []),
        "external_stats": [{"metric": "第三方数据", "value": None, "unit": "条",
                            "source_id": None, "scope": "无法获取完整数据", "reason": "来源不可用"}],
        "gaps": [] if state == "complete" else ["未获得全量统计"],
    }


class RobotGptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        root = patch.object(robot_monitor, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)

    def claim(self, day=TARGET, now=NOW):
        return robot_gpt.dispatch({"action": "claim", "day": day.isoformat()}, worker=True, now=now)

    def submit(self, proposal, lease=None, base=0, now=NOW):
        payload = {"action": "submit", "report": proposal, "base_revision": base}
        if lease:
            payload.update(run_id=lease["run_id"], base_revision=lease["base_revision"])
        return robot_gpt.dispatch(payload, worker=bool(lease), now=now)

    def test_daily_channel_state_is_readonly_and_reports_partial_samples(self):
        def channel():
            return robot_channels._gpt(self.root / "gpt-monitor.db", int(NOW.timestamp()))

        self.assertEqual(channel()["state"], "waiting")
        self.assertFalse((self.root / "gpt-monitor.db").exists())
        lease = self.claim()
        self.assertEqual(channel()["state"], "running")
        self.submit(report(), lease)
        self.assertEqual(channel()["state"], "partial")
        self.assertNotIn("source.example.org", str(channel()))

    def test_fail_closed_and_private_token(self):
        path = self.root / "token"
        header = "Bearer " + "x" * 43
        self.assertFalse(robot_gpt.authorized(header))
        with patch.dict("os.environ", {"INSTANT_AI_ROBOT_GPT_TOKEN_FILE": str(path)}):
            path.write_text("x" * 43)
            path.chmod(0o644)
            self.assertFalse(robot_gpt.authorized(header))
            path.chmod(0o600)
            self.assertTrue(robot_gpt.authorized(header))
            self.assertFalse(robot_gpt.authorized("Bearer " + "y" * 43))
            self.assertFalse(robot_gpt.authorized(None))

    def test_validation_rejects_wrong_day_duplicate_unsupported_evidence_and_secret_links(self):
        p = report()
        p["sources"][0]["published_at"] = "2026-12-25T16:00:00Z"
        with self.assertRaisesRegex(robot_gpt.IntakeError, "发布时间"):
            self.submit(p)
        p = report()
        p["sources"].append({**p["sources"][0], "id": "duplicate",
                             "url": p["sources"][0]["url"] + "?utm_source=some#part"})
        with self.assertRaisesRegex(robot_gpt.IntakeError, "重复"):
            self.submit(p)
        p = report()
        p["sources"][0]["kind"] = "media"
        with self.assertRaisesRegex(robot_gpt.IntakeError, "第一方"):
            self.submit(p)
        for url in ("https://127.0.0.1/x", "https://app.private.local/x",
                    "https://source.example.org/x?api_key=sample", "javascript:alert(1)"):
            p = report()
            p["sources"][0]["url"] = url
            with self.assertRaises(robot_gpt.IntakeError):
                self.submit(p)
        with robot_gpt.connect() as db:
            self.assertIsNone(db)

    def test_authenticated_run_deduplicates_and_versions_corrected_report(self):
        p = report()
        lease = self.claim()
        self.assertEqual(self.claim()["state"], "busy")
        stale_lease = dict(lease, run_id="untied")
        with self.assertRaises(robot_gpt.IntakeError) as raised:
            self.submit(p, stale_lease)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.submit(p, lease)["revision"], 1)
        rerun = deepcopy(p)
        rerun["generated_at"] = NOW.isoformat()
        self.assertTrue(self.submit(rerun, lease)["duplicate"])
        robot_gpt.dispatch({"action": "queue", "day": TARGET.isoformat()}, now=NOW)
        second = self.claim()
        self.assertEqual(second["base_revision"], 1)
        amended = deepcopy(p)
        amended["scope"]["confidence"] = "额外核实出处"
        self.assertEqual(self.submit(amended, second)["revision"], 2)
        late_retry = self.submit(p, lease)
        self.assertTrue(late_retry["superseded"])
        self.assertEqual(late_retry["revision"], 1)
        current = robot_gpt.view(now=NOW)
        self.assertEqual(current["schedule"], {"state": "managed_in_chatgpt", "next": None})
        self.assertEqual(current["revision"], 2)
        self.assertEqual(current["metrics"]["news_count"], 1)
        self.assertIsNone(current["metrics"]["share"])
        self.assertIsNone(current["metrics"]["heat"]["value"])
        self.assertEqual(robot_gpt.view(focus=TARGET.isoformat(), revision=1, now=NOW)["revision"], 1)

    def test_mcp_preserves_delivery_receipt_and_last_report_on_failure(self):
        def call(name, arguments):
            message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}
            response = robot_gpt_mcp.handle_message(message, version="test", authenticated=True)
            self.assertFalse(response["result"]["isError"])
            return response["result"]["structuredContent"]

        dispatch = robot_gpt.dispatch
        with patch.object(robot_gpt, "dispatch", side_effect=lambda payload, worker: dispatch(payload, worker, NOW)):
            day = TARGET.isoformat()
            claim = call("claim_robot_report", {"day": day})
            arguments = {"run_id": claim["run_id"], "base_revision": claim["base_revision"], "report": report()}
            first = call("submit_robot_report", arguments)
            duplicate = call("submit_robot_report", arguments)
            self.assertEqual(duplicate, {**first, "duplicate": True})
            self.assertEqual(first["revision"], 1)
            missed_day = (TARGET - timedelta(days=1)).isoformat()
            missed = call("claim_robot_report", {"day": missed_day})
            failure = call("fail_robot_report", {"day": missed_day, "run_id": missed["run_id"],
                                                "reason": "search_unavailable"})
            self.assertEqual(failure["state"], "failed")
        self.assertEqual(robot_gpt.view(now=NOW)["latest"]["day"], day)

    def test_default_due_and_manual_priority(self):
        old_day = TARGET - timedelta(days=2)
        early = NOW - timedelta(minutes=90)
        self.assertEqual(robot_gpt.dispatch({"action": "claim"}, worker=True, now=early)["state"], "not_due")
        robot_gpt.dispatch({"action": "queue", "day": old_day.isoformat()}, now=early)
        self.assertEqual(robot_gpt.dispatch({"action": "claim"}, worker=True, now=early)["day"], old_day.isoformat())
        self.assertEqual(robot_gpt.dispatch({"action": "claim"}, worker=True, now=early + timedelta(minutes=31))["day"], TARGET.isoformat())

    def test_preserves_last_good_and_reports_unavailable_without_zero(self):
        self.submit(report())
        robot_gpt.dispatch({"action": "queue", "day": TARGET.isoformat()}, now=NOW)
        lease = self.claim()
        p = report(state="unavailable")
        p.update(articles=[], events=[])
        self.assertEqual(self.submit(p, lease)["revision"], 2)
        self.assertTrue(self.submit(p, lease)["duplicate"])
        data = robot_gpt.view(now=NOW)
        self.assertEqual(data["selected"]["scope"]["state"], "partial")
        self.assertEqual(data["status"]["state"], "failed")
        self.assertEqual(data["revision"], 1)
        self.assertEqual(data["current_revision"], 2)
        rejected = robot_gpt.view(focus=TARGET.isoformat(), revision=2, now=NOW)
        self.assertIsNone(rejected["metrics"]["news_count"])
        self.assertEqual(self.claim()["state"], "retry_later")
        self.assertEqual(self.claim(now=NOW + timedelta(minutes=15))["state"], "claimed")

    def test_worker_failure_bounded_and_expired_lease_invalid(self):
        for attempt in range(3):
            now = NOW + timedelta(hours=attempt)
            lease = self.claim(now=now)
            self.assertEqual(lease["state"], "claimed")
            self.assertEqual(robot_gpt.dispatch({"action": "fail", "day": TARGET.isoformat(),
                "run_id": lease["run_id"], "reason": "search_unavailable"}, worker=True, now=now)["state"], "failed")
        self.assertEqual(self.claim(now=NOW + timedelta(hours=3))["state"], "attempts_exhausted")
        self.assertEqual(robot_gpt.view(now=NOW + timedelta(hours=3))["status"]["attempts"], 3)
        old = TARGET - timedelta(days=1)
        lease = self.claim(old)
        timeout = NOW + timedelta(hours=1)
        self.assertEqual(robot_gpt.view(focus=old.isoformat(), now=timeout)["status"]["state"], "failed")
        with self.assertRaises(robot_gpt.IntakeError):
            self.submit(report(old), lease, now=timeout)

    def test_baseline_and_null_for_noncomparable_ranges(self):
        for delta in range(29):
            day = TARGET - timedelta(days=delta)
            self.submit(report(day, state="complete"))
        extra = report(state="complete")
        extra["sources"].append({**extra["sources"][0], "id": "discovery",
                                 "url": "https://more.example.org/robot"})
        extra["articles"].append({**extra["articles"][0], "source_id": "discovery", "cohort": "discovery"})
        self.submit(extra, base=1)
        metrics = robot_gpt.view(now=NOW)["metrics"]
        self.assertEqual(metrics["news_count"], 2)
        self.assertEqual(metrics["sample_count"], 1)
        self.assertEqual(metrics["heat"]["value"], 100)
        self.assertEqual(metrics["day_change"]["value"], 0)
        self.assertEqual(metrics["week_change"]["value"], 0)
        older = report(TARGET - timedelta(days=7), state="complete")
        older["scope"]["sample"] = "变化的样本"
        self.submit(older, base=1)
        metrics = robot_gpt.view(now=NOW)["metrics"]
        self.assertIsNone(metrics["heat"]["value"])
        self.assertIsNone(metrics["week_change"]["value"])
        self.assertEqual(metrics["day_change"]["value"], 0)

    def test_canonical_overlap_and_backup_with_no_combined_aggregate(self):
        p = report()
        self.submit(p)

        @contextmanager
        def dummy_db():
            yield object()

        with patch.object(robot_monitor, "connect", dummy_db), patch.object(robot_monitor, "evidence", return_value={
            "total": 3,
            "items": [
                {"url": p["sources"][0]["url"] + "?utm_campaign=a", "title": "Robot example release"},
                {"url": p["sources"][0]["url"] + "#quote", "title": "Robot example release"},
                {"url": "https://other.example.org/robots", "title": "Other robot news"},
            ],
        }):
            cross = robot_gpt.view(now=NOW)["cross"]
        self.assertEqual(cross["shared_urls"], 1)
        self.assertEqual(cross["gpt_only_urls"], 0)
        self.assertEqual(cross["own_only_urls"], 1)
        self.assertEqual(cross["events_with_shared_source"], ["event"])
        with patch.object(robot_monitor, "connect", side_effect=sqlite3.OperationalError("unavailable")):
            independent = robot_gpt.view(now=NOW)
        self.assertTrue(independent["cross_unavailable"])
        self.assertEqual(independent["metrics"]["news_count"], 1)
        self.assertIsNone(robot_gpt.view(focus="0001-01-01", now=NOW)["selected"])
        robot_gpt.backup(NOW)
        with sqlite3.connect((self.root / "gpt-backups" / "2026-12-26.db")) as db:
            day, body = db.execute("SELECT day, body FROM gpt_reports").fetchone()
            self.assertEqual(day, p["day"])
            self.assertEqual(json.loads(body)["events"], p["events"])
        self.assertFalse((self.root / "monitor.db").exists())

    def test_roll_back_interrupted_write_without_touching_existing_data(self):
        self.submit(report())
        with self.assertRaises(RuntimeError):
            with robot_gpt.connect(write=True) as db:
                db.execute("DELETE FROM gpt_reports")
                raise RuntimeError("simulated interruption")
        self.assertEqual(robot_gpt.view(now=NOW)["revision"], 1)
