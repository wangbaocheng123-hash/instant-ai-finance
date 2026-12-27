from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from instant_ai import robot_channels, robot_monitor as monitor, robot_social as social, robot_sources as sources

NOW = datetime(2026, 12, 27, 10, tzinfo=UTC)
POST_TIME = "2026-12-26T16:20:00Z"
LINKS = {
    "x": "https://twitter.com/Example/status/1234567890123456789",
    "facebook": "https://www.facebook.com/example/posts/12345678",
    "instagram": "https://www.instagram.com/reel/Example01/",
    "tiktok": "https://www.tiktok.com/@example/video/7123456789012345678",
    "wechat_channels": "https://weixin.qq.com/sph/Example01",
}


def metadata(key):
    return dict(title="Robot arm prototype", url=LINKS[key], published=POST_TIME)


class SocialSamples(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "monitor.db"
        monitor.initialize(self.path, now=NOW)
        (self.root / "authorized").mkdir()

    def test_five_platforms_canonicalize_posts_and_remove_tracking(self):
        for key, url in LINKS.items():
            result = social.canonical(url + "?tracking=discard")
            self.assertEqual(result[0], key)
            self.assertNotIn("?", result[2])
            self.assertEqual(social.canonical(result[2]), result)
        self.assertEqual(social.canonical(LINKS["x"]), social.canonical(LINKS["x"].replace("twitter", "x")))
        self.assertEqual(social.canonical("https://www.tiktok.com/player/v1/7123456789012345678?autoplay=1")[1],
                         social.canonical(LINKS["tiktok"])[1])
        self.assertEqual(len(social.references(LINKS["wechat_channels"] + "，说明")), 1)

    def test_not_profiles_share_buttons_opaque_redirects_or_subscription_accounts(self):
        for url in ("https://www.facebook.com/example/", "https://instagram.com/robotics",
                    "https://mp.weixin.qq.com/s/Example01", "https://x.com/intent/tweet?ref=1",
                    "https://weixin.qq.com.example.org/sph/Example01", "https://www.tiktok.com/@robot",
                    "https://user@weixin.qq.com/sph/Example01", "http://weixin.qq.com/sph/Example01",
                    "https://v.douyin.com/Example01", "https://t.co/abcdef"):
            self.assertIsNone(social.canonical(url))

    def _write(self, key, items):
        p = self.root / "authorized" / (key + ".json")
        p.write_text(json.dumps(dict(platform=key, collected_at=NOW.isoformat(), items=items)))
        p.chmod(0o600)

    def test_channel_receipts_distinguish_citation_zero_match_outage_and_stopped(self):
        def row(hours):
            stamp = int(NOW.timestamp()) + hours*3600
            return next(r for r in robot_channels.rows(self.path, stamp)[0] if r["id"] == "social:x")

        with monitor.connect(self.path, write=True) as db:
            social.save_references(db, [social.canonical(LINKS["x"])], "https://example.org", "source",
                                   "2026-12-27", NOW.isoformat(), "dev")
        self.assertEqual(row(0)["state"], "auth")
        self.assertIn("1 条公开引用", row(0)["note"])
        self._write("x", [metadata("x")])
        social.update_accounts(monitor.connect, self.path, self.root, NOW, lambda text: False)
        self.assertEqual(row(0)["state"], "ok")
        self.assertEqual(row(2)["state"], "stale")
        self._write("x", [metadata("instagram")])
        social.update_accounts(monitor.connect, self.path, self.root, NOW + timedelta(hours=1), lambda text: True)
        self.assertEqual(row(1)["state"], "failed")
        self.assertEqual(row(1)["success"], int(NOW.timestamp()))
        (self.root / "authorized" / "x.json").unlink()
        social.update_accounts(monitor.connect, self.path, self.root, NOW + timedelta(hours=2), lambda text: True)
        self.assertEqual(row(2)["state"], "paused")

    def test_export_and_direct_dedup_are_separate_from_news(self):
        for key in LINKS:
            self._write(key, [metadata(key)] * 2)
        for when in (NOW, NOW + timedelta(hours=1)):
            social.update_accounts(monitor.connect, self.path, self.root, when, monitor._discussion_relevant)
        with monitor.connect(self.path) as db:
            self.assertEqual(social.diagnostics(db)["samples"], dict.fromkeys(LINKS, 1))
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0], 0)
        self.assertEqual(len(monitor.opinion_evidence("2026-12-27", path=self.path, now=NOW)["posts"]), 5)

    def test_failed_or_stale_input_does_not_overwrite_good_data(self):
        self._write("x", [metadata("x")])
        social.update_accounts(monitor.connect, self.path, self.root, NOW, monitor._discussion_relevant)
        self._write("x", [metadata("instagram")])
        self._write("tiktok", [dict(metadata("tiktok"), cookie="forbidden")])
        social.update_accounts(monitor.connect, self.path, self.root, NOW + timedelta(hours=1), monitor._discussion_relevant)
        with monitor.connect(self.path) as db:
            data = social.diagnostics(db)
            self.assertEqual(data["samples"], {"x": 1})
            self.assertIn("异常", data["access"]["x"])
            self.assertIn("异常", data["access"]["tiktok"])
        with self.assertRaises(ValueError):
            social.authorized(self.root, "x", NOW + timedelta(days=4), lambda s: True)

    def test_unconfigured_accounts_make_no_api_request(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(social, "_account_api") as call:
            social.update_accounts(monitor.connect, self.path, self.root, NOW, monitor._discussion_relevant)
            call.assert_not_called()
        with monitor.connect(self.path) as db:
            self.assertEqual(social.diagnostics(db)["access"], {})
            self.assertEqual(len(social.coverage(db)), 5)

    def test_authorized_official_payloads_and_no_tokens_in_urls(self):
        cases = [
            ("instagram", {"data": [dict(caption="Robot", timestamp=POST_TIME, permalink=LINKS["instagram"])]}),
            ("tiktok", {"error": {"code": "ok"}, "data": {"videos": [
                dict(title="Robot", share_url=LINKS["tiktok"], create_time=int(NOW.timestamp()) - 60)]}}),
        ]
        for key, payload in cases:
            with patch.object(social.topic_platforms, "private_key", return_value="private-test"), \
                 patch.object(social, "HTTPSConnection") as connection:
                client = connection.return_value
                response = client.getresponse.return_value
                response.status = 200
                response.read.return_value = json.dumps(payload).encode()
                self.assertEqual(social._account_api(key, NOW)[0]["url"], LINKS[key])
                self.assertNotIn("private-test", client.request.call_args.args[1])
                client.close.assert_called_once()
        with patch.dict(os.environ, {"INSTANT_AI_ROBOT_FACEBOOK_PAGE": "1234567"}), \
             patch.object(social.topic_platforms, "facebook", return_value=([("Robot", LINKS["facebook"], POST_TIME)], None, None)):
            self.assertEqual(social._account_api("facebook", NOW)[0]["url"], LINKS["facebook"])

    def test_reuses_existing_authorized_page_only_once(self):
        src = sqlite3.connect(":memory:")
        self.addCleanup(src.close)
        src.row_factory = sqlite3.Row
        src.executescript(social.topic_platforms.SCHEMA)
        stamp = int(NOW.timestamp()) - 5
        src.execute("INSERT INTO platform_items VALUES(?,?,?,?,?,?,?,?)",
                    ("job", "facebook", "1", "Robot gripper", LINKS["facebook"], stamp, stamp, "match"))
        with monitor.connect(self.path, write=True) as db:
            for _ in range(2):
                social.project_topics(db, src, NOW, monitor._discussion_relevant)
            self.assertEqual(social.diagnostics(db)["samples"], {"facebook": 1})

    def test_real_rss_path_citations_are_not_posts(self):
        feed = next(f for f in sources.FEEDS if f.key == "robohub")
        rss = f"""<rss><channel><item><title>Wearable robotic hand</title>
            <link>https://robohub.org/example/</link><pubDate>{POST_TIME}</pubDate>
            <description><![CDATA[<a href="{LINKS['instagram']}">post</a> {LINKS['x']}]]></description>
            </item></channel></rss>""".encode()

        def get(host, url, **kwargs):
            return {"status": 200, "body": b"User-agent: *\nAllow: /" if url.endswith("robots.txt") else rss}
        with patch.object(monitor, "FEEDS", (feed,)):
            for when in (NOW, NOW + timedelta(hours=3)):
                monitor._ingest_feeds(self.path, when, get)
        out = monitor.opinion_evidence("2026-12-27", now=NOW, path=self.path)
        self.assertFalse(out["posts"])
        self.assertEqual(len(out["references"]), 2)
        self.assertTrue(all(r["citing_url"] == "https://robohub.org/example/" for r in out["references"]))

    def test_private_boosts_and_wrong_tags_excluded(self):
        feed = next(f for f in sources.FEEDS if f.key == "mastodon-robotics")
        row = dict(visibility="public", url="https://example.org/@sample/123",
                   tags=[{"name": "robotics"}], content="Robot project", created_at=POST_TIME)
        data = [row, dict(row, visibility="private"), dict(row, sensitive=True),
                dict(row, reblog={"status": 1}), dict(row, tags=[{"name": "other"}])]
        self.assertEqual(len(social.discussion(feed, json.dumps(data).encode(), NOW)), 1)

    def test_github_issues_exclude_pr_and_release_labels(self):
        feed = next(f for f in sources.FEEDS if f.key == "lerobot-issues")
        row = dict(html_url="https://github.com/huggingface/lerobot/issues/42", title="SDK support", created_at=POST_TIME)
        data = [row, dict(row, pull_request={})]
        self.assertEqual(len(social.discussion(feed, json.dumps(data).encode(), NOW)), 1)
        rule = {"anchors": [], "categories": {}}
        self.assertEqual(monitor.classify("Version 2", "", rule, "mujoco-releases", "professional")["stage"], "verified_release")

    def test_rate_limit_suspends_host_and_respects_reset(self):
        requests = []
        def limited(host, url, **kw):
            requests.append(url)
            raise HTTPError(url, 403, "rate limited", {"X-RateLimit-Reset": str(int(NOW.timestamp()) + 3600)}, BytesIO())
        with patch.object(monitor, "FEEDS", sources.RELEASE_FEEDS):
            for t in (NOW, NOW + timedelta(minutes=30)):
                monitor._ingest_feeds(self.path, t, limited)
        self.assertEqual(len(requests), 1)
        with monitor.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sources WHERE last_ok IS NULL AND error IS NOT NULL").fetchone()[0], 5)
            due = db.execute("SELECT MIN(next_at) FROM sources").fetchone()[0]
            self.assertGreater(datetime.fromisoformat(due), NOW + timedelta(hours=1))

    def test_studies_date_and_preprints_no_assignment_to_today(self):
        data = {"resultList": {"result": [dict(source="PPR", id="PPR123", firstPublicationDate="2026-12-01",
                                             title="Robot motion study")]}}
        def read(host, url, **kw):
            if url.endswith("/robots.txt"):
                return {"status": 200, "body": b"User-agent: *\nAllow: /"}
            self.assertIn("pageSize=500", url)
            return {"status": 200, "body": json.dumps(data).encode()}
        with patch.object(monitor, "FEEDS", [sources.RESEARCH_FEED]):
            monitor._ingest_feeds(self.path, NOW, read)
        with monitor.connect(self.path, write=True) as db:
            monitor.rebuild_days(db, NOW)
            self.assertEqual(tuple(db.execute("SELECT day,stage FROM observations").fetchone()), ("2026-12-01", "preprint"))
            self.assertFalse(db.execute("SELECT 1 FROM days WHERE cohort='fixed'").fetchone())
