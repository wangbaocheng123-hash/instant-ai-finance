"""Integration of real adapters against temporary owner stores and deterministic public examples."""
import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from instant_ai import robot_monitor as monitor, robot_sources, topic_monitor

NOW = datetime(2026, 12, 26, 16, 20, tzinfo=UTC)
DAY = "2026-12-27"
STAMP = int(NOW.timestamp())


class DashboardTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.file = Path(root.name) / "robot.db"
        monitor.initialize(self.file, now=NOW - timedelta(days=5))
        self.topics = topic_monitor.Monitor(self.file.parent / "database" / "news.db")

    def view(self):
        return monitor.view(30, path=self.file, now=NOW)

    def project(self):
        with monitor.connect(self.file, write=True) as db:
            monitor.project_topics(db, NOW, self.topics.path)
            monitor.rebuild_days(db, NOW)

    def test_news_projects_once_without_owner_search_or_fixed_sample_contamination(self):
        with self.topics.open(True) as db:
            for i, title in enumerate(["Robot actuators", "Copper prices"]):
                db.execute("INSERT INTO headlines VALUES(?,?,?,?,?,?,?,?)",
                           (str(i), "private-cursor", "bing", title, f"https://example.com/{i}",
                            "publisher", STAMP-40, STAMP))
        self.topics.on_news_ready = lambda p: monitor.refresh_topic_results(p, path=self.file, now=NOW)
        self.topics._notify_news()
        self.assertEqual(self.view()["today_points"]["expanded"]["effective"], 1)
        self.project()
        page = monitor.evidence(DAY, path=self.file, now=NOW)
        self.assertEqual(page["total"], 1)
        self.assertNotIn("private-cursor", json.dumps(page))
        self.assertEqual(page["items"][0]["cohort"], "expanded")
        data = self.view()
        self.assertEqual(data["today_points"]["expanded"]["effective"], 1)
        self.assertIsNone(data["activity"][-1]["value"])

    def board(self, seen, *, duplicate=False):
        entry = dict(title="人形机器人首次交付", url="https://www.douyin.com/video/1", rank=1)
        items = [entry, dict(entry, rank=2)] if duplicate else [entry]
        board = dict(platform="douyin", ok=True, fetched_at=seen.isoformat(), items=items)
        with self.topics.open(True) as db:
            db.execute("REPLACE INTO social_cache VALUES('hot_snapshot',?,?)",
                       (STAMP, json.dumps(dict(boards=[board]))))

    def test_shared_board_uses_original_hour_and_preserves_missing_platforms(self):
        self.board(NOW-timedelta(minutes=30))
        self.project()
        self.project()
        data = self.view()
        self.assertEqual(len(data["hotlist"]), 1)
        point = data["hotlist"][0]
        self.assertEqual((point["day"], point["hours"], point["topics"]), ("2026-12-26", 1, 1))
        self.assertTrue(point["partial"])
        self.assertIsNone(data["activity"][-1]["platform_share"])
        self.assertFalse(next(s for s in data["platform_sources"] if s["key"] == "douyin_hot")["composite"])
        evidence = monitor.opinion_evidence(point["day"], path=self.file, now=NOW)
        self.assertEqual(evidence["ranked"][0]["best_rank"], 1)

    def test_stale_or_duplicate_positions_never_create_false_zero(self):
        self.board(NOW-timedelta(hours=3))
        self.project()
        self.board(NOW, duplicate=True)
        self.project()
        self.assertEqual(self.view()["hotlist"], [])

    def test_author_only_no_unverified_text_or_cross_day_reply(self):
        body = dict(title="观点", text="机器人", url="https://www.douyin.com/video/1", verified=False,
                    comments=[dict(own=own, text="机器人订单", at=stamp)
                              for own, stamp in [(False, STAMP), (True, STAMP-86400), (True, STAMP)]])
        with self.topics.open(True) as db:
            db.execute("INSERT INTO dy.works VALUES('1','A1',?,1,?)", (STAMP-60, json.dumps(body)))
        page = monitor.opinion_evidence(DAY, path=self.file, now=NOW, topics=self.topics)["bloggers"]
        self.assertEqual(page["total"], 1)
        self.assertFalse(page["online"])
        self.assertEqual(page["items"][0]["kind"], "本人回复")
        self.assertEqual(monitor.evidence(DAY, path=self.file, now=NOW)["total"], 0)

    def test_cache_upgrade_keeps_old_rows_and_accepts_previous_schema(self):
        with self.topics.open(True) as db:
            db.execute("DROP INDEX by_seen")
            db.execute("INSERT INTO headlines VALUES('id','cursor','bing','Robot','https://example.com','source',1,1)")
        upgraded = topic_monitor.Monitor(self.topics.finance)
        with upgraded.open() as db:
            self.assertIn("by_seen", {r[1] for r in db.execute("PRAGMA index_list(headlines)")})
        with sqlite3.connect(self.topics.path) as db:
            db.executescript(topic_monitor.SCHEMA.replace("CREATE INDEX IF NOT EXISTS by_seen ON headlines(seen);", ""))
            self.assertEqual(db.execute("SELECT title FROM headlines").fetchone()[0], "Robot")

    def test_archive_contention_does_not_interrupt_topic_jobs(self):
        def busy(_):
            raise sqlite3.OperationalError("busy")

        self.topics.on_news_ready = busy
        with self.assertLogs("instant_ai.topic_monitor", level="WARNING"):
            self.topics._notify_news()

    def test_background_search_reuses_manual_query_cursor(self):
        cfg = topic_monitor.configuration(dict(q="机器人", scope="search"))
        urls = topic_monitor.news.sources(cfg)
        with self.topics.open(True) as db:
            db.execute("INSERT INTO cursors VALUES(?,NULL,NULL,?,?)",
                       (topic_monitor.digest(urls["bing"]), STAMP-30, STAMP-60))
        with patch.object(self.topics, "_fetch") as fetch:
            self.topics.refresh_robot_news(STAMP)
            self.assertEqual([call.args[1] for call in fetch.call_args_list], ["google"])

    def test_official_nav_is_separate_and_retained_on_bad_response(self):
        row = dict(navDate="2026-12-25", netValue="1.2345", growthRate="-1.23", shortName="易方达国证机器人产业ETF")
        rows = [row]

        def getter(host, url, **kwargs):
            self.assertEqual(host, "api.efunds.com.cn")
            if url.endswith("robots.txt"):
                return dict(status=200, body=b"User-agent: *\nAllow: /")
            self.assertEqual(json.loads(kwargs["query_body"])["fundCode"], "159530")
            return dict(status=200, body=json.dumps(dict(status=1, data=dict(data=rows, total=len(rows)))).encode())

        fund = next(feed for feed in robot_sources.FEEDS if feed.adapter == "efunds")
        with patch.object(monitor, "FEEDS", (fund,)):
            monitor._ingest_feeds(self.file, NOW, getter)
            rows.append(row)
            monitor._ingest_feeds(self.file, NOW+timedelta(hours=7), getter)
        view = self.view()
        self.assertTrue(next(s for s in view["sources"] if s["key"] == fund.key)["error"])
        self.assertEqual(view["fund"], [dict(day="2026-12-25", nav=1.2345, nav_change=-1.23)])
        self.assertEqual(view["external"], [])
        for wrong in (dict(shortName="其他ETF"), dict(netValue="NaN"), dict(navDate="2027-01-01")):
            rows[:] = [dict(row, **wrong)]
            with self.assertRaises(ValueError):
                robot_sources.fund_history(NOW, getter)
