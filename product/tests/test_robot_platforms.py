from datetime import UTC, datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instant_ai import robot_monitor as monitor, robot_platforms, robot_youtube
from instant_ai.robot_sources import FEEDS

NOW = datetime(2026, 12, 27, 2, tzinfo=UTC)


class PublicPlatformTests(unittest.TestCase):
    def test_toutiao_and_v2ex_only_keep_platform_links(self):
        rows = [{"ClusterIdStr": str(n), "Title": f"机器人主题 {n}",
                 "Url": f"https://www.toutiao.com/trending/{n}/?tracked=true"} for n in range(1, 51)]
        rank = robot_platforms.read_toutiao(json.dumps({"status": "success", "data": rows}).encode())
        self.assertEqual(rank[0], (1, "1", "机器人主题 1", "https://www.toutiao.com/trending/1/"))
        rows[2]["Url"] = "https://www.toutiao.com/article/87654321?tracking=yes"
        result = robot_platforms.read_toutiao(json.dumps({"status": "success", "data": rows}).encode())
        self.assertEqual(result[2], (3, "3", "机器人主题 3", "https://www.toutiao.com/article/87654321/"))
        for wrong in ("https://www.toutiao.com/article/wrong", "https://www.toutiao.com/trending/4/",
                      "https://www.toutiao.com.example.org/article/1234/"):
            rows[2]["Url"] = wrong
            with self.assertRaises(ValueError):
                robot_platforms.read_toutiao(json.dumps({"status": "success", "data": rows}).encode())
        rows[2]["Url"] = "https://www.toutiao.com/trending/3/"
        rows[1]["Url"] = "https://example.org/unknown"
        with self.assertRaises(ValueError):
            robot_platforms.read_toutiao(json.dumps({"status": "success", "data": rows}).encode())
        result = robot_platforms.read_v2ex(b'[{"id":"7","title":"Robotics forum topic","url":"https://www.v2ex.com/t/7#reply2","content":"ignored"}]')
        self.assertEqual(result, [(0, "7", "Robotics forum topic", "https://www.v2ex.com/t/7")])

    def test_trending_queries_and_repositories_are_unranked(self):
        cards = "".join(f'<article class="Box-row"><h2><a href="/company/repo{j}">x</a></h2><p>Open robotics</p></article>'
                        for j in range(5))
        repos = robot_platforms.read_github_trending(cards.encode())
        self.assertEqual(repos[0], (0, "company/repo0", "company/repo0 Open robotics", "https://github.com/company/repo0"))
        feed = b"<rss><channel><item><title>Robotics</title><pubDate>Fri, 25 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"
        rows = robot_platforms.read_google_trends(feed, "US")
        self.assertEqual(rows, [(0, "robotics", "Robotics", "https://trends.google.com/trends/explore?geo=US&q=Robotics")])
        with self.assertRaises(ValueError):
            robot_platforms.read_google_trends(b"<!DOCTYPE rss><rss/>", "US")

    def test_unranked_snapshots_never_enter_rank_score_and_repeat_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "monitor.db"
            monitor.initialize(path, now=NOW)
            sources = [item for item in FEEDS if item.key in {"toutiao-top", "gtrends-us", "v2ex-hot"}]
            for source in sources:
                self.assertTrue(source.scope)

            def getter(host, url, **conditional):
                if url.endswith("/robots.txt"):
                    return {"status": 200, "body": b"User-agent: *\nAllow: /\n"}
                if host == "www.toutiao.com":
                    rows = [{"ClusterIdStr": str(n), "Title": f"机器人主题 {n}" if n == 1 else f"地方新闻 {n}",
                             "Url": f"https://www.toutiao.com/trending/{n}/"} for n in range(1, 51)]
                    return {"status": 200, "body": json.dumps({"status": "success", "data": rows}).encode()}
                if host == "www.v2ex.com":
                    return {"status": 200, "body": b'[{"id":7,"title":"Robotics sample","url":"https://www.v2ex.com/t/7"}]'}
                return {"status": 200, "body": b"<rss><channel><item><title>robotics</title><pubDate>today</pubDate></item></channel></rss>"}

            with patch.object(monitor, "FEEDS", sources):
                monitor._ingest_feeds(path, NOW, getter)
                with monitor.connect(path, write=True) as db:
                    db.execute("UPDATE sources SET next_at=NULL")
                monitor._ingest_feeds(path, NOW, getter)
                snapshot = monitor.view(7, path=path, now=NOW)
            observed = {row["src"]: row for row in snapshot["hot_platforms"]}
            self.assertEqual((observed["toutiao-top"]["slots"], observed["toutiao-top"]["observations"]), (50, 1))
            self.assertEqual((observed["gtrends-us"]["kind"], observed["gtrends-us"]["topics"]), ("trending-search", 1))
            self.assertIsNone(observed["gtrends-us"]["best_rank"])
            self.assertIsNone(observed["v2ex-hot"]["score"])
            self.assertEqual(snapshot["hotlist"][0]["platforms"], 1)
            evidence = monitor.opinion_evidence(monitor.day_of(NOW), path=path, now=NOW)["ranked"]
            self.assertEqual(len(evidence), 3)
            self.assertEqual(next(row for row in evidence if row["kind"] == "trending-search")["best_rank"], None)


class YouTubeMetadataTests(unittest.TestCase):
    def setUp(self):
        robot_youtube.CACHED = None
        self.addCleanup(setattr, robot_youtube, "CACHED", None)

    def test_without_private_key_no_network(self):
        with patch.dict(os.environ, {"INSTANT_AI_ROBOT_YOUTUBE_KEY_FILE": ""}):
            result = robot_youtube.view(requester=lambda *a: self.fail("uncertified lookup"))
        self.assertEqual(result["state"], "needs_key")
        self.assertEqual(len(result["channels"]), 2)

    def test_official_fields_and_only_configured_channel_results(self):
        identities = list(robot_youtube.CHANNELS)
        queried = []
        one = "vid123abcde"
        bad = "vid999abcde"

        def fake(resource, params, secret):
            self.assertEqual(secret, "fixture-test-credential")
            self.assertNotIn("key", params)
            queried.append(resource)
            if resource == "channels":
                return {"items": [{"id": channel, "contentDetails": {"relatedPlaylists": {"uploads": "UU" + channel[2:]}}}
                                   for channel in identities]}
            if resource == "playlistItems":
                return {"items": [{"contentDetails": {"videoId": one if params["playlistId"].endswith(identities[0][2:]) else bad}}]}
            return {"items": [
                {"id": one, "snippet": {"channelId": identities[0], "title": "Atlas update",
                                        "publishedAt": "2026-12-26T10:00:00Z"},
                 "statistics": {"viewCount": "89000", "commentCount": "22", "ignored": 999}},
                {"id": bad, "snippet": {"channelId": "unrelated", "title": "Unrelated", "publishedAt": "2026-12-26T00:00:00Z"}},
            ]}

        with patch.object(robot_youtube, "_key", return_value="fixture-test-credential"):
            data = robot_youtube.view(requester=fake)
            reused = robot_youtube.view(requester=lambda *a: self.fail("fresh cache should be reused"))
        self.assertEqual(data, reused)
        self.assertEqual(data["state"], "ok")
        self.assertEqual(queried.count("playlistItems"), 2)
        self.assertEqual(data["channels"][0]["videos"][0]["viewCount"], "89000")
        self.assertIsNone(data["channels"][0]["videos"][0]["likeCount"])
        self.assertEqual(data["channels"][1]["videos"], [])
        self.assertNotIn("fixture-test-credential", json.dumps(data))

    def test_shared_service_ignores_world_readable_credential(self):
        with tempfile.TemporaryDirectory() as folder:
            token = Path(folder) / "key"
            token.write_text("x" * 35, encoding="ascii")
            with patch.dict(os.environ, {"INSTANT_AI_ROBOT_YOUTUBE_KEY_FILE": str(token)}):
                token.chmod(0o644)
                self.assertFalse(robot_youtube.configured())
                token.chmod(0o600)
                self.assertTrue(robot_youtube.configured())
