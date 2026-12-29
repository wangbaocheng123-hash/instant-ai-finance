"""Integration of real adapters against temporary owner stores and deterministic public examples."""
import json
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from instant_ai import robot_monitor as monitor, robot_sources, topic_monitor, topic_channels, topic_platforms
from instant_ai.collectors import FetchResult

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
        self.assertTrue(next(s for s in data["platform_sources"] if s["key"] == "douyin_hot")["composite"])
        self.assertEqual([s["key"] for s in data["platform_sources"][:3]], ["baidu-top", "toutiao-top", "douyin_hot"])
        evidence = monitor.opinion_evidence(point["day"], path=self.file, now=NOW)
        self.assertEqual(evidence["ranked"][0]["best_rank"], 1)

    def test_stale_or_duplicate_positions_never_create_false_zero(self):
        self.board(NOW-timedelta(hours=3))
        self.project()
        self.board(NOW, duplicate=True)
        self.project()
        self.assertEqual(self.view()["hotlist"], [])

    def test_douyin_editions_keep_short_hits_without_inflating_hours_or_platform_weight(self):
        entry = dict(url="https://www.douyin.com/search/robot", rank=1, title="机器人发布", hot=246)
        other = dict(url="https://www.douyin.com/hot/3", rank=2, title="黄金走势", hot=789)
        def push(offset, items):
            board = dict(platform="douyin", ok=True, fetched_at=(NOW-timedelta(minutes=offset)).isoformat(), items=items)
            with self.topics.open(True) as db:
                db.execute("REPLACE INTO social_cache VALUES('hot_snapshot',?,?)",
                           (STAMP, json.dumps(dict(boards=[board]))))
            self.project()
        push(19, [dict(other,rank=1)])
        before = self.view()["activity"][-1]
        self.assertEqual((before["platform_count"],before["platform_share"]), (1,0))
        push(12, [entry,other])
        push(1, [dict(entry,hot=350),other])
        self.project()
        data = self.view()
        row = next(row for row in data["hot_platforms"] if row["src"]=="douyin_hot")
        self.assertEqual((row["samples"],row["hours"],row["slots"],row["topics"],row["observations"]), (3,1,5,1,2))
        self.assertEqual((row["score"],row["last_sample"]), (0.6667,DAY+"T00:19:00"))
        self.assertEqual(data["activity"][-1]["platform_share"],40)
        r, = monitor.opinion_evidence(DAY,path=self.file,now=NOW)["ranked"]
        self.assertEqual((r["best_rank"],r["hours"],r["peak_heat"]), (1,1,350))

    def test_douyin_version_does_not_restate_closed_days_or_count_offline_as_zero(self):
        first = "2026-12-26"
        fixed = {d:dict(share=10, effective=1, denominator=10,state="complete") for d in (first,DAY)}
        shots = [dict(src=key,day=d,observations=n,slots=10,hours=20)
                 for key,n in (("baidu-top",1),("douyin_hot",5),("weibo_hot",9)) for d in fixed]
        points = monitor._activity_series(fixed,shots,{"baidu-top","douyin_hot"},DAY,douyin_from=DAY)
        self.assertEqual([(r["value"],r["platform_total"],r["cohort"]) for r in points],[(10,1,"v1"),(20,2,"v2")])
        self.assertEqual(points[0]["state"],"complete")
        empty = self.view()
        self.assertIsNone(empty["activity"][-1]["platform_share"])
        self.assertEqual(empty["platform_sources"][2]["key"],"douyin_hot")

    def test_previous_database_upgrade_keeps_original_hour_and_start(self):
        with monitor.connect(self.file,write=True) as db:
            db.execute("DELETE FROM meta WHERE key='douyin_heat_from'")
            db.execute("DROP TABLE hotlist_values")
            db.execute("INSERT INTO hotlist_snapshots VALUES('douyin_hot',?,?,20)",(DAY+'T00',DAY))
        monitor.initialize(self.file,now=NOW)
        self.board(NOW)
        self.project()
        monitor.initialize(self.file,now=NOW+timedelta(days=1))
        page = self.view()
        self.assertEqual(page["platform_sources"][2]["composite_from"],DAY)
        item = next(r for r in page["hot_platforms"] if r["src"]=="douyin_hot")
        self.assertEqual((item["samples"],item["slots"]),(1,20))

    def test_scheduled_probe_projects_and_preserves_earlier_evidence_on_outage(self):
        value = dict(schema_version=1,boards=[dict(platform="douyin",ok=True,fetched_at=NOW.isoformat(),
                     items=[dict(url="https://www.douyin.com/hot/123",rank=1,title="人形机器人比赛")])])
        for platform in ("weibo","xiaohongshu"):
            value["boards"].append(dict(platform=platform,ok=True,fetched_at=NOW.isoformat(),
                items=[dict(url=f"https://www.{platform}.com/hot/123",rank=1,title="音乐比赛")]))
        res = FetchResult(200,"",json.dumps(value).encode(),None,None)
        self.topics.on_news_ready = lambda p: monitor.refresh_topic_results(p, path=self.file, now=NOW)
        with patch("time.time",return_value=STAMP), patch.object(topic_platforms.collectors,"fetch",return_value=res) as fetch:
            self.assertTrue(topic_channels.probe(self.topics))
            self.assertFalse(topic_channels.probe(self.topics))
            self.assertEqual(fetch.call_count,1)
        self.assertEqual(self.view()["hotlist"][0]["topics"],1)
        with patch("time.time",return_value=STAMP+601), patch.object(topic_platforms.collectors,"fetch",side_effect=TimeoutError):
            self.assertTrue(topic_channels.probe(self.topics))
        data = self.view()
        for item in data["platform_sources"]:
            if item["key"] in topic_platforms.BOARDS:
                self.assertEqual(item["state"], "error")
                self.assertTrue(item["last_ok"])
                self.assertIn("获取失败", item["error"])
        self.assertEqual(data["hotlist"][0]["observations"],1)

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

    def test_background_search_rotates_only_in_idle_slots_and_respects_cache(self):
        urls = topic_monitor.news.sources(topic_monitor.configuration(dict(q="机器人", scope="search")))
        searches = topic_monitor.news.ROBOT_SEARCH_URLS
        observed = []
        for index in range(len(searches)):
            slot = STAMP + 1800 * index
            with self.topics.open(True) as db:
                for url in urls.values():
                    db.execute("REPLACE INTO cursors VALUES(?,NULL,NULL,?,?)",
                               (topic_monitor.digest(url), slot, slot))
            with patch.object(self.topics, "_fetch") as fetch:
                self.topics.refresh_robot_news(slot + 900)
                fetch.assert_called_once()
                job, channel, url = fetch.call_args.args
                self.assertEqual((channel, job["id"], job["robot"]), ("bing", "", True))
                observed.append(url)
            with self.topics.open(True) as db:
                db.execute("REPLACE INTO cursors VALUES(?,NULL,NULL,?,?)",
                           (topic_monitor.digest(url), slot + 900, slot))
            with patch.object(self.topics, "_fetch") as fetch:
                self.topics.refresh_robot_news(slot + 900)
                fetch.assert_not_called()
        self.assertCountEqual(observed, searches)

    def test_filter_sources_before_paging_and_keep_all_as_default(self):
        with monitor.connect(self.file, write=True) as db:
            for scope, size in (("professional", 90), ("expanded", 81), ("search", 2), ("fixed", 1)):
                monitor._source(db, scope, scope, "", "public", scope, "en", "", monitor.now_text(NOW))
                for idx in range(size):
                    monitor._observe(db, source=scope, cohort=scope, identity=str(idx),
                        title=f"Robotics {scope} {idx}", url=f"https://example.com/{scope}/{idx}",
                        summary="", publisher=scope, published=NOW.isoformat(), observed=NOW)
        def page(scope, offset=0):
            return monitor.evidence(DAY, path=self.file, now=NOW, cohort=scope, offset=offset)

        combined = monitor.evidence(DAY, path=self.file, now=NOW)
        self.assertEqual(combined["total"], 174)
        self.assertEqual(combined["counts"], dict(fixed=1, expanded=82, search=2, professional=90))
        for scope, count in combined["counts"].items():
            pages = [page(scope, start) for start in range(0, count, 80)]
            self.assertTrue(all(p["total"] == count and p["counts"] == combined["counts"] for p in pages))
            sources = [item for p in pages for item in p["items"]]
            self.assertEqual(len({item["url"] for item in sources}), count)
            self.assertEqual({item["cohort"] for item in sources},
                             {"fixed", "expanded"} if scope == "expanded" else {scope})
        with self.assertRaises(ValueError):
            page("unknown")

    def test_retired_etf_is_not_requested_or_shown_and_history_survives(self):
        key = "efunds-159530"
        self.assertNotIn(key, [feed.key for feed in robot_sources.FEEDS])
        with monitor.connect(self.file, write=True) as db:
            monitor._source(db, key, "旧净值", "https://example.org/", "fund", "external", "zh", "中国", STAMP)
            db.execute("INSERT INTO series VALUES(?,?,?,?,?,?)", (key, DAY, "nav", 1.2, STAMP, "https://example.org/"))
        view = self.view()
        self.assertNotIn("fund", view)
        self.assertNotIn(key, json.dumps(view))
        with monitor.connect(self.file) as db:
            self.assertEqual(db.execute("SELECT value FROM series WHERE src=?", (key,)).fetchone()[0], 1.2)
