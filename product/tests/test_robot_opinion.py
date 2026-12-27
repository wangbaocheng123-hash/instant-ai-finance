from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from instant_ai import robot_monitor as monitor
from instant_ai import robot_opinion
from instant_ai.robot_sources import read_baidu_hotlist

NOW = datetime(2026, 12, 27, 2, tzinfo=UTC)
DAY = NOW.astimezone(monitor.ZONE).date() - timedelta(days=1)


def body(data):
    return {"status": 200, "body": json.dumps(data, ensure_ascii=False).encode()}


class RobotOpinionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "monitor.db"
        monitor.initialize(self.path, now=NOW - timedelta(days=30))

    def test_closed_day_deduplicates_hn_queries_and_counts_posts_and_replies(self):
        def getter(host, url):
            if url.endswith("robots.txt"):
                return {"status": 200, "body": b"User-agent: *\nDisallow:\n"}
            request = parse_qs(urlsplit(url).query)
            bounds = request["numericFilters"][0]
            start = int(bounds.split(",")[0].split(">=")[1])
            end = int(bounds.split("<")[1])
            hits = [
                {"objectID": "123", "_tags": ["story"], "created_at_i": start,
                 "title": "Humanoid robot motion planning"},
                {"objectID": "456", "_tags": ["comment"], "created_at_i": end - 1,
                 "story_title": "Humanoid robot motion planning", "comment_text": "I ran the test"},
                {"objectID": "789", "_tags": ["story"], "created_at_i": end,
                 "title": "Industrial robots at the new factory"},
                {"objectID": "888", "_tags": ["story"], "created_at_i": end - 1,
                 "title": "Make your robots.txt easier to validate"},
                {"objectID": "889", "_tags": ["story"], "created_at_i": end - 1,
                 "title": "Robots files on websites and AI crawlers"},
            ]
            return body({"nbPages": 1, "nbHits": 5, "page": 0, "hits": hits})

        result, issue, _ = robot_opinion.collect(robot_opinion.PLATFORMS[0], DAY, NOW, getter, monitor._discussion_relevant)
        self.assertIsNone(issue)
        self.assertEqual((result["state"], result["posts"], result["replies"]), ("complete", 1, 1))
        self.assertEqual({row["url"].split("=")[-1] for row in result["evidence"]}, {"123", "456"})
        self.assertNotIn("I ran the test", json.dumps(result))

    def test_stack_readable_zero_and_partial_have_different_semantics(self):
        def getter(host, url):
            if url.endswith("robots.txt"):
                raise HTTPError(url, 400, "Bad Request", {}, BytesIO(b'{"error_id":404,"error_name":"no_method"}'))
            return body({"items": [], "has_more": False, "quota_remaining": 280})

        stack = robot_opinion.PLATFORMS[1]
        result, issue, _ = robot_opinion.collect(stack, DAY, NOW, getter, monitor._discussion_relevant)
        self.assertIsNone(issue)
        self.assertEqual((result["posts"], result["replies"]), (0, 0))

        def sample(host, url):
            if url.endswith("robots.txt"):
                return getter(host, url)
            fromdate = int(parse_qs(urlsplit(url).query)["fromdate"][0])
            return body({"items": [{"post_id": 56, "post_type": "answer", "creation_date": fromdate}],
                         "has_more": True, "quota_remaining": 0})

        partial, issue, rate_limited = robot_opinion.collect(stack, DAY, NOW, sample, monitor._discussion_relevant)
        self.assertEqual((partial["state"], partial["posts"], partial["replies"]), ("partial", None, 1))
        self.assertIsNotNone(issue)
        self.assertTrue(rate_limited)

    def test_failure_preserves_good_day_marks_gap_and_updates_backfill_plan(self):
        hn, stack = robot_opinion.PLATFORMS
        local_today = NOW.astimezone(monitor.ZONE).date()
        with monitor.connect(self.path, write=True) as db:
            robot_opinion.initialize(db)
            self.assertEqual(list(robot_opinion._planned(db, local_today, NOW)), [(hn, DAY), (stack, DAY)])
            good = {"state": "complete", "posts": 4, "replies": 20, "evidence": []}
            robot_opinion._save(db, hn, DAY, NOW, good, None, False, today=local_today)
            robot_opinion._save(db, stack, DAY, NOW, None, "HTTP 429", True, today=local_today)
            self.assertEqual(list(robot_opinion._planned(db, local_today, NOW + timedelta(minutes=15))), [(hn, local_today)])
            robot_opinion._save(db, hn, DAY, NOW + timedelta(hours=1), None, "HTTP 503", False, today=local_today)
            data = robot_opinion.snapshot(db, DAY.isoformat())["days"]
            self.assertEqual((data[0]["posts"], data[0]["replies"], data[0]["issue"]), (4, 20, "HTTP 503"))
            self.assertIsNone(data[1]["posts"])
            self.assertIsNone(data[1]["state"])

    def test_baidu_uses_actual_rank_and_excludes_pinned_entry(self):
        rows = [{"index": 0, "word": "置顶资讯", "isTop": True}]
        rows.extend({"index": index, "word": f"题目 {index}"} for index in range(50))
        content = {"data": {"cards": [{"component": "rankList", "content": rows}]}}
        parse = lambda: read_baidu_hotlist(("<!--s-data:" + json.dumps(content) + "-->").encode())
        ranked = parse()
        self.assertEqual((ranked[0][0], ranked[0][2], ranked[-1][0]), (1, "题目 0", 50))
        self.assertTrue(ranked[0][3].startswith("https://www.baidu.com/s?"))
        rows.pop()
        with self.assertRaises(ValueError):
            parse()

    def test_hotlist_daily_coverage_and_dated_evidence_are_independent(self):
        with monitor.connect(self.path, write=True) as db:
            for key in ("hn-top", "baidu-top", "bluesky-top"):
                monitor._source(db, key, key, "https://www.example.com", "hotlist", "external",
                                "", "", monitor.now_text(NOW))
            monitor._mark_hour(db, "hn-top", NOW, True)
            monitor._mark_hour(db, "baidu-top", NOW, True)
            monitor._mark_hour(db, "bluesky-top", NOW, True)
            day = monitor.day_of(NOW)
            hour = day + "T10"
            db.execute("INSERT INTO hotlist_snapshots VALUES (?,?,?,?)", ("baidu-top", hour, day, 50))
            db.execute("INSERT INTO hotlist_snapshots VALUES (?,?,?,?)", ("hn-top", hour, day, 12))
            db.execute("INSERT INTO hotlist VALUES(?,?,?,?,?,?,?)",
                       ("baidu-top", day + "T10", day, "title", 4, "机器人展会", "https://www.baidu.com/"))
        snap = monitor.view(7, path=self.path, now=NOW)
        rank = {item["src"]: item for item in snap["hot_platforms"]}
        self.assertEqual((rank["baidu-top"]["topics"], rank["baidu-top"]["score"], rank["baidu-top"]["slots"]), (1, 0.25, 50))
        self.assertEqual(rank["hn-top"]["topics"], 0)
        self.assertIsNone(rank["bluesky-top"]["topics"])
        self.assertIsNone(rank["bluesky-top"]["slots"])
        self.assertEqual(monitor.opinion_evidence(day, path=self.path, now=NOW)["ranked"][0]["title"], "机器人展会")
        self.assertEqual(monitor.opinion_evidence(DAY.isoformat(), path=self.path, now=NOW)["ranked"], [])


    def test_rankings_require_actual_hourly_snapshot_even_on_304(self):
        from instant_ai.robot_sources import FEEDS
        feed = next(f for f in FEEDS if f.key == "baidu-top")
        def getter(host, url, **conditional):
            self.assertFalse(conditional)
            return {"status": 304, "body": b""}
        prior = {"robot_day": monitor.day_of(NOW), "robot_state": 1, "etag": "old"}
        with self.assertRaisesRegex(ValueError, "snapshot"):
            monitor._collect_feed(feed, prior, NOW, getter)
