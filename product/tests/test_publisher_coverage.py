from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from html import escape
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlsplit

from instant_ai.collectors import FetchResult, Source, collect_source, parse_bing_news_feed, parse_feed
from instant_ai.database import DEFAULT_SOURCES, connect, initialize, seed_sources, transaction
from instant_ai.publishers import publisher_from_url, resolve_publisher_identity
from instant_ai.service import (
    _select_due_source_rows, _source_from_row, _source_schedule, _upsert_entry,
    query_items, run_collection,
)


KEYS = (
    "bloomberg-markets-public", "reuters-public-discovery", "caixin-public-discovery",
    "afp-public-discovery", "zaobao-public-discovery",
)
NOW = datetime.now(UTC).replace(microsecond=0)


def source_for(key: str, source_id: int = 1) -> Source:
    spec = next(row for row in DEFAULT_SOURCES if row["key"] == key)
    return Source(source_id, **spec)


def feed(*records: tuple[str, str, str, str | None]) -> bytes:
    items = []
    for title, url, publisher, date in records:
        items.append(
            f"<item><title>{escape(title)}</title><link>{escape(url)}</link>"
            f"<description>Preview is not licensed article text.</description>"
            f"<source>{escape(publisher)}</source>"
            f"{('<pubDate>' + escape(date) + '</pubDate>') if date else ''}</item>"
        )
    return ("<rss version='2.0'><channel>" + "".join(items) + "</channel></rss>").encode()


def indexed(url: str) -> str:
    return "https://www.bing.com/news/apiclick.aspx?ref=FexRss&url=" + quote(url, safe="")


class PublisherFeedTests(unittest.TestCase):
    def collect(self, source: Source, body: bytes):
        result = FetchResult(200, "application/xml", body, "etag", None)
        with patch("instant_ai.collectors.fetch", return_value=result) as fetcher, patch(
            "instant_ai.collectors.store_raw", return_value=("digest", "/tmp/synthetic-feed.xml")
        ):
            entries = collect_source(source)[1]
        fetcher.assert_called_once_with(source)  # No article/body fetches.
        return entries

    def test_five_routes_are_metadata_only_and_never_official_disclosures(self):
        for key in KEYS:
            source = source_for(key)
            with self.subTest(key=key):
                self.assertEqual(source.trust_level, 3)
                self.assertEqual(source.config["rights_scope"], "title_date_link_only")
                self.assertTrue(source.config["title_link_only"])
                self.assertTrue(source.config["discovery_only"])
                self.assertTrue(source.config["require_published_at"])
                self.assertTrue(source.config["allowed_domains"])
                self.assertNotIn("notification_min_score", source.config)
                self.assertIn("reported", source.config["publication_time_basis"])

    def test_indexed_headlines_unwrap_to_real_publisher_and_drop_previews(self):
        cases = [
            (KEYS[1], "https://www.reuters.com/business/synthetic/", "Reuters", "路透社"),
            (KEYS[2], "https://finance.caixin.com/2026-12-02/synthetic.html", "财新网", "财新"),
            (KEYS[3], "https://www.afp.com/en/synthetic-market-report", "Agence France-Presse", "法新社"),
            (KEYS[4], "https://www.zaobao.com.sg/finance/story20261202-123", "Lianhe Zaobao", "联合早报"),
            (KEYS[4], "https://www.zaobao.com/finance/story20261202-123", "联合早报网", "联合早报"),
        ]
        for key, url, publisher, label in cases:
            with self.subTest(url=url):
                entries = self.collect(source_for(key), feed(("Synthetic market headline", indexed(url), publisher, format_datetime(NOW))))
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0].url, url)
                self.assertEqual(entries[0].publisher, label)
                self.assertEqual(entries[0].published_at, NOW.isoformat())
                self.assertEqual(entries[0].summary, "")

    def test_bloomberg_direct_feed_is_scoped_and_does_not_retain_article_preview(self):
        good = "https://www.bloomberg.com/news/articles/2026-12-02/synthetic-gold"
        body = feed(
            ("Synthetic gold news", good, "Bloomberg", format_datetime(NOW)),
            ("Wrong publisher", "https://bloomberg.com.evil.invalid/news/", "Bloomberg", format_datetime(NOW)),
            ("Undated headline", good + "-undated", "Bloomberg", None),
        )
        entries = self.collect(source_for(KEYS[0]), body)
        self.assertEqual([entry.url for entry in entries], [good])
        self.assertEqual(entries[0].summary, "")
        self.assertEqual(entries[0].publisher, "彭博社")

    def test_verified_caixin_hosts_share_one_publisher_despite_index_section_names(self):
        source = source_for(KEYS[2])
        body = feed(*[
            ("Synthetic headline", indexed(f"https://{host}/2026-12-02/synthetic.html"), label, format_datetime(NOW))
            for host, label in [("photos.caixin.com", "财新网图片频道"), ("m.caixin.com", "手机财新网"),
                                ("wenews.caixin.com", "wenews.caixin"), ("companies.caixin.com", "财新网公司频道")]
        ])
        entries = self.collect(source, body)
        self.assertEqual(len(entries), 4)
        self.assertEqual({entry.publisher for entry in entries}, {"财新"})
        self.assertEqual({entry.publisher_url for entry in entries}, {"https://www.caixin.com/"})

    def test_index_domain_guard_rejects_suffix_spoofs_credentials_ports_and_http(self):
        good = "https://www.reuters.com/business/synthetic/"
        bad = ["https://reuters.com.evil.invalid/story", "https://evilreuters.com/story",
               "https://www.reuters.com@evil.invalid/story", "https://x@www.reuters.com/story",
               "https://www.reuters.com:8443/story", "http://www.reuters.com/story",
               "https://www.reuters.com:bad/story", "https://example.com/story"]
        body = feed(*[("Synthetic headline", indexed(url), "Reuters", format_datetime(NOW)) for url in [*bad, good]])
        entries = parse_bing_news_feed(source_for(KEYS[1]), body)
        self.assertEqual([entry.url for entry in entries], [good])

    def test_afp_corporate_distributions_and_other_domains_are_not_afp_reporting(self):
        good = "https://www.afp.com/en/synthetic-stocks-rise"
        bad = ["https://www.afp.com/en/external-communications/synthetic-company",
               "https://www.afp.com/en/infos/synthetic-press-release", "https://www.afp.com/en/infos",
               "https://www.afp.com/en/agency/inside-afp", "https://www.afp.com/en/our-offer/text",
               "https://www.afp.com/en/homepage", "https://www.afp.com/en/contact-us",
               "https://factcheck.afp.com/en/synthetic-news",
               "https://www.afp.com/en/%69nfos/synthetic-press-release"]
        body = feed(*[("Synthetic headline", indexed(url), "AFP", format_datetime(NOW)) for url in [*bad, good]])
        entries = self.collect(source_for(KEYS[3]), body)
        self.assertEqual([entry.url for entry in entries], [good])

    def test_no_eligible_index_results_differs_from_wrong_publisher_or_error_page(self):
        source = source_for(KEYS[3])
        self.assertEqual(parse_bing_news_feed(source, feed()), [])
        self.assertEqual(parse_bing_news_feed(source, feed(("Press release", indexed("https://www.afp.com/en/infos/release"), "AFP", format_datetime(NOW)))), [])
        with self.assertRaisesRegex(ValueError, "configured publisher"):
            parse_bing_news_feed(source, feed(("Wrong host", indexed("https://example.com/story"), "AFP", format_datetime(NOW))))
        for parser in (lambda body: parse_bing_news_feed(source, body), parse_feed):
            with self.assertRaisesRegex(ValueError, "HTML/error"):
                parser(b"<html><body>Temporarily unavailable</body></html>")
        with self.assertRaisesRegex(ValueError, "configured publisher"):
            self.collect(source_for(KEYS[0]), feed(("Wrong publisher", "https://example.com/story", "Bloomberg", format_datetime(NOW))))

    def test_publisher_names_from_existing_channels_are_also_normalized(self):
        for url, name in [("https://www.afp.com/en/story", "法新社"),
                          ("https://m.zaobao.com.sg/news/story", "联合早报"),
                          ("https://www.zaobao.com/news/story", "联合早报"),
                          ("https://finance.caixin.com/story", "财新")]:
            self.assertEqual(publisher_from_url(url), name)
        identity = resolve_publisher_identity(explicit_name="Agence France-Presse", article_url="https://www.afp.com/en/story")
        self.assertEqual(identity.name, "法新社")


class PublisherIngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "news.db"
        self.patches = [
            patch("instant_ai.database.ensure_layout"),
            patch("instant_ai.database.DATABASE_PATH", self.path),
            patch("instant_ai.collectors.RAW_ROOT", self.root / "raw"),
            patch("instant_ai.service.EVIDENCE_ROOT", self.root / "evidence"),
            patch("instant_ai.service.run_retention_cleanup", return_value={}),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        initialize(self.path)
        seed_sources(self.path)

    def test_seed_preserves_owner_pause_and_existing_retry_state(self):
        with transaction(self.path) as db:
            db.execute("UPDATE sources SET enabled=0,etag='kept',last_error='429',failure_count=2,next_fetch_at=? WHERE key=?", (NOW.isoformat(), KEYS[2]))
        seed_sources(self.path)
        with connect(self.path) as db:
            row = db.execute("SELECT enabled,etag,last_error,failure_count,next_fetch_at FROM sources WHERE key=?", (KEYS[2],)).fetchone()
        self.assertEqual(tuple(row), (0, "kept", "429", 2, NOW.isoformat()))

    def test_shared_index_rotates_without_a_google_burst_or_policy_delay(self):
        with connect(self.path) as db:
            rows = db.execute("SELECT * FROM sources WHERE enabled=1").fetchall()
        selected, deferred = _select_due_source_rows(rows, NOW)
        bing = [row for row in selected if row["kind"] == "bing_news_rss"]
        google = [row for row in selected if urlsplit(row["url"]).hostname == "news.google.com"]
        self.assertEqual(len(bing), 2)
        self.assertEqual(len(google), 1)
        self.assertGreater(deferred, 0)
        self.assertEqual(selected[0]["key"], "federal-reserve-press")
        self.assertEqual(_source_schedule(source_for(KEYS[0]))[1], 600)
        for key in KEYS[1:]:
            self.assertEqual(_source_schedule(source_for(key))[:2], ("bing-news", 900))

    def test_all_six_index_routes_get_a_turn_in_three_scheduler_runs(self):
        seen = []
        for minutes in (0, 5, 10):
            now = NOW + timedelta(minutes=minutes)
            with transaction(self.path) as db:
                rows = db.execute("SELECT * FROM sources WHERE kind='bing_news_rss'").fetchall()
                selected, _ = _select_due_source_rows(rows, now)
                self.assertEqual(len(selected), 2)
                for row in selected:
                    seen.append(row["key"])
                    db.execute("UPDATE sources SET next_fetch_at=? WHERE id=?", ((now + timedelta(minutes=15)).isoformat(), row["id"]))
        self.assertEqual(len(set(seen)), 6)
        self.assertTrue(set(KEYS[1:]).issubset(seen))
        self.assertIn("hankyung-korea-finance", seen)
        self.assertIn("seoul-economic-daily-korea", seen)

    def test_collect_store_search_and_replay_use_the_existing_short_cycle_pipeline(self):
        with transaction(self.path) as db:
            db.execute("UPDATE sources SET enabled=0")
            db.executemany("UPDATE sources SET enabled=1 WHERE key=?", [(key,) for key in KEYS])
        urls = {
            KEYS[0]: "https://www.bloomberg.com/news/articles/synthetic",
            KEYS[1]: "https://www.reuters.com/business/synthetic/",
            KEYS[2]: "https://finance.caixin.com/synthetic.html",
            KEYS[3]: "https://www.afp.com/en/synthetic-market-story",
            KEYS[4]: "https://www.zaobao.com.sg/finance/synthetic",
        }
        calls = []

        def fetched(source):
            calls.append(source.key)
            link = urls[source.key]
            direct = lambda url: indexed(url) if source.kind == "bing_news_rss" else url
            body = feed(
                ("合成市场测试 " + source.key, direct(link), source.config["publisher"], format_datetime(NOW)),
                ("过期测试", direct(link + "-stale"), source.config["publisher"], format_datetime(NOW - timedelta(days=8))),
            )
            return FetchResult(200, "application/xml", body, None, None)

        with patch("instant_ai.collectors.fetch", side_effect=fetched):
            first, second, third = run_collection(), run_collection(), run_collection()
            self.assertEqual((first["new_count"], second["new_count"], third["attempted_source_count"]), (3, 2, 0))
            self.assertEqual(first["error_count"] + second["error_count"], 0)
            with transaction(self.path) as db:
                db.execute("UPDATE sources SET next_fetch_at=NULL WHERE enabled=1")
            self.assertEqual(run_collection()["new_count"], 0)
            self.assertEqual(run_collection()["new_count"], 0)
        self.assertEqual(len(calls), 10)
        results = query_items(query="合成市场测试")
        self.assertEqual(len(results), 5)
        self.assertEqual({item["sources"][0] for item in results}, {"彭博社", "路透社", "财新", "法新社", "联合早报"})
        self.assertTrue(all(item["summary"] == "" for item in results))
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM items").fetchone()[0], 5)
            evidence = db.execute("SELECT metadata_json FROM evidence").fetchall()
            self.assertTrue(all(json.loads(row[0])["rights_scope"] == "title_date_link_only" for row in evidence))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notification_outbox").fetchone()[0], 0)

    def test_reuters_policy_uses_existing_candidate_notification_once(self):
        with connect(self.path) as db:
            source = _source_from_row(db.execute("SELECT * FROM sources WHERE key=?", (KEYS[1],)).fetchone())
        url = "https://www.reuters.com/business/synthetic-policy/"
        body = feed(("Fed's Waller discusses a conditional rate hike", indexed(url), "Reuters", format_datetime(NOW)))
        result = FetchResult(200, "application/xml", body, None, None)
        with patch("instant_ai.collectors.fetch", return_value=result):
            _, entries, digest, raw_path = collect_source(source)
        with transaction(self.path) as db:
            for entry in entries * 2:
                _upsert_entry(db, source, entry, digest, raw_path, result.content_type, 200, observed_at=NOW.isoformat())
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM items").fetchone()[0], 1)
            signal = db.execute("SELECT payload_json FROM monetary_policy_signals").fetchone()
            self.assertIsNotNone(signal)
            self.assertEqual(json.loads(signal[0])["sources"][0]["sourceRole"], "publisher-report")
            notices = db.execute("SELECT reason_json FROM notification_outbox").fetchall()
            self.assertEqual(len(notices), 1)
            self.assertEqual(json.loads(notices[0][0])["fact_status"], "policy-candidate-requires-verification")


if __name__ == "__main__":
    unittest.main()
