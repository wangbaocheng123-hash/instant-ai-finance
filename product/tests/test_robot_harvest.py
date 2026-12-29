from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from instant_ai import robot_monitor as monitor, robot_opinion as opinion, robot_sources as sources

NOW = datetime(2026, 12, 27, 8, tzinfo=UTC)
TODAY = NOW.astimezone(monitor.ZONE).date()
ALLOW = {"status": 200, "body": b"User-agent: *\nAllow: /\n"}
FEEDS = {f.key: f for f in sources.INDUSTRY_FEEDS}


def rss(*items):
    return ("<rss><channel>" + "".join(
        f"<item><title>{title}</title><pubDate>{stamp}</pubDate>"
        f"<link>https://example.com/news/{i}</link><description>机器人</description></item>"
        for i, (stamp, title) in enumerate(items)) + "</channel></rss>").encode()


def post(key, number, **kwargs):
    return dict({"id": key, "post_number": number, "post_type": 1, "topic_id": 13,
                 "topic_title": "ROS 2 path planning", "created_at": NOW.isoformat(),
                 "username": "not-for-storage", "cooked": "not-for-storage"}, **kwargs)


class IndustryHarvestTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "monitor.db"
        monitor.initialize(self.path, now=NOW)

    def test_specialist_sources_are_unique_and_outside_the_fixed_sample(self):
        self.assertEqual(len(sources.FEEDS), len({f.key for f in sources.FEEDS}))
        self.assertEqual(len(sources.FEEDS), len({f.url for f in sources.FEEDS}))
        self.assertTrue(sources.INDUSTRY_KEYS.isdisjoint(sources.FIXED_KEYS))
        self.assertTrue(all(f.cohort == "expanded" and f.minutes >= 30 for f in FEEDS.values()))

    def test_cn_news_deduplicates_cards_and_requires_valid_dated_links(self):
        link = "https://www.robot-china.com/news/202612/24/111.html"
        card = f'<a href="{link}" title="工业机器人"></a>'
        data = (card * 2 + card.replace("/24/", "/32/") + card.replace("www.", "other.")).encode()
        entries = sources.parse_entries(FEEDS["robot-china"], data)
        self.assertEqual([(e.url, e.published_at) for e in entries], [(link, "2026-12-24")])
        with self.assertRaises(ValueError):
            sources.parse_entries(FEEDS["robot-china"], b"<html>blocked</html>")

    def test_ofweek_matches_dates_within_card_and_year_from_url(self):
        card = ('<div class="deep_read_cont_info_noimg"><div><a href="https://robot.ofweek.com/'
                '2025-12/ART-1-20-123.html">机器人制造</a></div><span class="deep_read_title">12-24</span></div>')
        html = card + card.replace("12-24", "01-24").replace("123", "234")
        html += card.replace("_noimg", "").replace("123", "345")
        entries = sources.parse_entries(FEEDS["ofweek-robot"], html.encode("gb18030"))
        self.assertEqual([e.published_at for e in entries], ["2025-12-24"] * 2)

    def test_ofweek_sections_match_local_timestamps_to_each_article(self):
        feed = FEEDS["ofweek-components"]
        link = "https://robot.ofweek.com/2026-12/ART-8321201-12003-30719007.html"
        card = (f'<div class="list_model"><div class="model_right"><h3><a href="{link}">灵巧手</a></h3>'
                '<p>2026-12-26 08:30</p><div class="tag"><span class="date">'
                '<a href="/CAT-8321201-JQRPJ.html">零部件</a> | 2026-12-27 00:05</span></div></div></div>')
        invalid = [card.replace("12-27", "11-27"), card.replace("00:05", "24:15"),
                   card.replace("12-27", "12-32"), card.replace("robot.ofweek", "other.ofweek"),
                   card.replace('class="date"', 'class="detail"'), card.replace("list_model", "ad")]
        with self.assertRaises(ValueError):
            sources.parse_entries(feed, "".join(invalid).encode("gb18030"))
        entries = sources.parse_entries(feed, (card * 2).encode("gb18030"))
        self.assertEqual([(e.url, e.title, e.published_at) for e in entries],
                         [(link, "灵巧手", "2026-12-26T16:05:00+00:00")])

    def test_ofweek_duplicate_cross_listing_counts_once_for_day_and_publisher(self):
        link = "https://robot.ofweek.com/2026-12/ART-8321201-12003-30719007.html"
        home = (f'<div class="deep_read_cont_info"><a href="{link}">工业机器人</a>'
                '<span class="deep_read_title">12-27</span></div>')
        section = (f'<div class="list_model"><h3><a href="{link}">工业机器人</a></h3>'
                   '<span class="date">2026-12-27 00:05</span></div>')
        feeds = [FEEDS["ofweek-robot"], FEEDS["ofweek-industrial"]]

        def get(host, url, **kwargs):
            if url.endswith("/robots.txt"):
                return ALLOW
            data = home if url == feeds[0].url else section
            return {"status": 200, "body": data.encode("gb18030")}

        with patch.object(monitor, "FEEDS", feeds):
            monitor._ingest_feeds(self.path, NOW, get)
            monitor._ingest_feeds(self.path, NOW + timedelta(hours=3), get)
        with monitor.connect(self.path, write=True) as db:
            monitor.rebuild_days(db, NOW + timedelta(hours=3))
            row = db.execute("SELECT payload FROM days WHERE day=? AND cohort='expanded'", (TODAY.isoformat(),)).fetchone()
            counts = json.loads(row["payload"])
            self.assertEqual((counts["raw"], counts["effective"], counts["spread"]), (2, 1, 1))

    def test_korean_local_time_and_explicit_time_zones(self):
        rows = sources.parse_entries(FEEDS["robot-news-kr"], rss(
            ("2026-12-27 00:10:00", "로봇"), ("2026-12-26T15:10:00Z", "휴머노이드")))
        self.assertEqual([r.published_at for r in rows], ["2026-12-26T15:10:00+00:00"] * 2)
        self.assertEqual(monitor.day_of(datetime.fromisoformat(rows[0].published_at)), "2026-12-26")
        with self.assertRaises(ValueError):
            sources.parse_entries(FEEDS["robot-news-kr"], rss(("", "로봇")))

    def test_technology_feeds_have_bounded_headline_only_input(self):
        item = ("2026-12-26T10:10:00Z", "智能手机")
        data = rss(*([item] * 150), (item[0], "AI 聊天机器人"), (item[0], "发布《宇宙机器人》"))
        entries = sources.parse_entries(FEEDS["cnbeta-tech"], data)
        self.assertEqual(len(entries), 150)
        self.assertTrue(all(not row.summary for row in entries))
        with self.assertRaises(ValueError):
            sources.parse_entries(FEEDS["heise-tech"], rss(*([item] * 201)))
        with self.assertRaises(ValueError):
            sources.parse_entries(FEEDS["robohub"], data)

    def test_real_ingest_path_preserves_historical_evidence_and_dedup(self):
        items = rss(("2026-12-03T15:00:00Z", "Humanoid robots team starts work"),
                    ("2026-11-20T15:00:00Z", "Robot outside time range"),
                    ("2026-12-29T15:00:00Z", "Robot in the future"), ("", "Robot without date"))
        tags = []

        def get(host, url, **kwargs):
            if url.endswith("/robots.txt"):
                return ALLOW
            tags.append(kwargs["etag"])
            return {"status": 200, "headers": {"ETag": "test-tag"}, "body": items}

        with patch.object(monitor, "FEEDS", [FEEDS["robot-start"], FEEDS["techxplore-robot"]]):
            for minute in (0, 1, 61):
                when = NOW + timedelta(minutes=minute)
                monitor._ingest_feeds(self.path, when, get)
                with monitor.connect(self.path, write=True) as db:
                    monitor.rebuild_days(db, when)
        self.assertEqual(tags, ["", "", "test-tag", "test-tag"])
        rows = monitor.evidence("2026-12-03", path=self.path, now=NOW)
        self.assertEqual(rows["total"], 2)
        self.assertTrue(all(r["seen"] == NOW.isoformat() for r in rows["items"]))
        with monitor.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM days WHERE cohort='fixed'").fetchone()[0], 0)
            payload = json.loads(db.execute("SELECT payload FROM days WHERE day='2026-12-03'").fetchone()[0])
            self.assertEqual((payload["effective"], payload["raw"], payload["state"]), (1, 2, "partial"))

    def _forum(self, rows, elapsed=0):
        calls = []

        def get(host, url):
            if url.endswith("/robots.txt"):
                return ALLOW
            calls.append(url)
            if isinstance(rows, Exception):
                raise rows
            return {"status": 200, "body": json.dumps({"latest_posts": rows}).encode()}

        with monitor.connect(self.path, write=True) as db:
            opinion.initialize(db)
        opinion._update_forum(monitor.connect, self.path, NOW + timedelta(minutes=elapsed), get, TODAY)
        return calls

    def test_community_incremental_pages_merge_and_filter_private_fields(self):
        day = TODAY.isoformat()
        self._forum([post(30, 3), post(28, 2), post(28, 2), post(27, 1, hidden=True), post(26, 1, post_type=2)])
        self.assertFalse(self._forum([], 1))
        self.assertIn("?before=26", self._forum([post(25, 1), post(24, 2, deleted_at="gone")], 15)[0])
        self._forum([post(30, 3), post(28, 2)], 60)
        with monitor.connect(self.path) as db:
            output = opinion.sources_for_day(db, day)[0]
            self.assertEqual((output["posts"], output["replies"], output["state"]), (1, 2, "partial"))
            self.assertNotIn("not-for-storage", json.dumps(output))
            self.assertEqual(len(output["examples"]), 3)
            self.assertIn(opinion.FORUM.key, {p["key"] for p in opinion.snapshot(db, day)["platforms"]})

    def test_community_backfill_stops_and_closes_an_intervening_gap(self):
        self._forum([post(100, 1), post(99, 2, created_at=(NOW - timedelta(days=32)).isoformat())])
        self.assertFalse(self._forum([], 20))
        self._forum([post(130, 31), post(120, 21)], 60)
        self.assertIn("?before=120", self._forum([post(119, 20), post(100, 1)], 75)[0])
        self.assertFalse(self._forum([], 90))
        with monitor.connect(self.path) as db:
            row = opinion.sources_for_day(db, TODAY.isoformat())[0]
            self.assertEqual((row["posts"], row["replies"]), (1, 3))

    def test_community_fails_closed_without_losing_prior_sample(self):
        self._forum([post(11, 1)])
        self._forum(HTTPError("https://example.org/", 429, "too many requests", {}, BytesIO()), 20)
        self.assertFalse(self._forum([], 120))
        with monitor.connect(self.path) as db:
            row = opinion.sources_for_day(db, TODAY.isoformat())[0]
            self.assertEqual((row["posts"], row["replies"], row["issue"]), (1, None, "HTTP 429"))

    def test_community_repeated_cursor_cannot_advance_or_fabricate_counts(self):
        self._forum([post(10, 1)])
        self._forum([post(10, 3)], 15)
        self.assertIn("?before=10", self._forum([post(9, 2)], 45)[0])
        with monitor.connect(self.path) as db:
            row = opinion.sources_for_day(db, TODAY.isoformat())[0]
            self.assertEqual((row["posts"], row["replies"]), (1, 1))
