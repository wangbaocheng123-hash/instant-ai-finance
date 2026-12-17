"""Synthetic BoJ schedule, bilingual releases and existing notification paths."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instant_ai.boj import parse_meetings, parse_releases
from instant_ai.calendar_notices import calendar_snapshot
from instant_ai.database import connect, initialize, seed_sources, transaction
from instant_ai.future_events import _sources, supply_future_events
from instant_ai.monetary_policy import classify_policy, policy_snapshot
from instant_ai.service import dispatch_web_push_notifications, _select_due_source_rows
from tests.test_fed_calendar import FakePush

NOW = datetime(2026, 12, 17, 10, tzinfo=UTC)
CONFIG = [s for s in _sources(NOW) if s["key"].startswith("boj-")]
URL, JA, EN = [s["url"] for s in CONFIG]


def table(year=2026, days="Dec. 17 (Thurs.), 18 (Fri.)"):
    return f"""<table><caption>Table : {year}</caption><thead><tr><th>Date of MPM</th>
    <th>Release Schedule</th></tr></thead><tbody><tr><td>{days}</td>
    <td>-</td><td>Dec. 28 (Mon.)</td><td>Jan. 27 (Wed.), 2027</td></tr></tbody></table>""".encode()


def feed(title="当面の金融政策運営について", link="/mopo/mpmdeci/mpr_2026/k261218a.pdf",
         published="Fri, 18 Dec 2026 12:03:00 +0900", host="www.boj.or.jp"):
    return f"""<rss><channel><item><title>{title}</title><link>http://{host}{link}</link>
        <pubDate>{published}</pubDate></item></channel></rss>""".encode()


class BankOfJapanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        initialize(self.path)
        seed_sources(self.path)
        with transaction(self.path) as db:
            db.execute("UPDATE sources SET created_at=? WHERE key LIKE 'boj-%'", (NOW.isoformat(),))
            db.execute("""INSERT INTO web_push_subscriptions(id,endpoint,p256dh,auth_secret,created_at,updated_at)
                VALUES('fake-device','https://web.push.apple.com/synthetic','key','auth',?,?)""", (NOW.isoformat(), NOW.isoformat()))
        self.push = FakePush()
        self.bodies = {URL: table(), JA: feed(), EN: feed("Statement on Monetary Policy", "/en/mopo/mpmdeci/mpr_2026/k261218a.pdf")}
        self.sent = []

    def collect(self, now=NOW, *, ready=True, bad=False):
        def send(url, body):
            if url.endswith("/status"):
                return {"ok": True}
            event = body["event"]
            self.sent.append((body["scope"], event))
            return {"ok": True, "eventId": "wrong" if bad else body["scope"] + ":" + event["key"],
                    "version": event["version"]}
        assignment = {"calendarIngestion": {"contractVersion": 1, "tokens": dict(home="h", zijin="z", status="s")}}
        with patch("instant_ai.future_events._sources", return_value=CONFIG):
            return supply_future_events(path=self.path, now=now, fetcher=lambda url: {"status": 200, "body": self.bodies[url]},
                                        assignment_fetcher=lambda _: assignment if ready else {}, sender=send)

    def notify(self, now):
        with patch("instant_ai.service.utc_now", return_value=now.isoformat()):
            return dispatch_web_push_notifications(self.path, sender=self.push)

    def test_date_only_last_day_and_year_boundary_not_minutes(self):
        body = (table(2026, '<a>Oct. 29 (Thurs.), 30 (Fri.) [PDF 172KB]</a>') + table()
                + table(2027, "Jan. 21 (Thurs.),\n 22 (Fri.)"))
        events = parse_meetings(body, URL, NOW)
        self.assertEqual([e["date"] for e in events], ["2026-12-18", "2027-01-22"])
        for e in events:
            self.assertEqual((e["originalTimeZone"], e["time"], e["originalScheduledAt"]), ("Asia/Tokyo", "", ""))
            self.assertFalse(e["source"]["publishedAt"])
            self.assertIn("黄金", e["note"])
            self.assertIn("紫金矿业", e["note"])
        with self.assertRaises(ValueError):
            parse_meetings(table(days="Dec. 18 (Mon.)"), URL, NOW)
        with self.assertRaises(ValueError):
            parse_meetings(b"<html>no meeting table</html>", URL, NOW)

    def test_day_only_delivered_twice_but_alerted_once_and_recovered(self):
        report = self.collect(ready=False)
        self.assertEqual(report["queued"], 2)
        self.assertEqual(report["localNotices"]["date_pending"], 1)
        self.assertEqual(self.notify(NOW)["delivered"], 1)
        self.assertIn("日本央行", self.push.sent[0]["body"])
        diagnostic = calendar_snapshot(path=self.path, now=NOW)["bojDiagnostics"]
        self.assertEqual(diagnostic["webPush24h"], {"delivered": 1})
        self.assertEqual(len(diagnostic["feeds"]), 2)
        self.assertEqual(self.collect(NOW + timedelta(minutes=1), bad=True)["failed"], 2)
        self.assertEqual(self.collect(NOW + timedelta(minutes=5))["delivered"], 2)
        self.assertEqual({scope for scope, event in self.sent}, {"home", "zijin"})
        self.assertEqual(self.collect(NOW + timedelta(minutes=10))["delivered"], 0)
        self.assertFalse(policy_snapshot(path=self.path, now=NOW)["signals"])
        self.assertEqual(len(calendar_snapshot(path=self.path, now=NOW)["events"]), 1)
        self.assertEqual(self.notify(NOW + timedelta(minutes=10))["attempted"], 0)

    def test_bilingual_release_is_one_signal_and_replaces_pending_notice(self):
        self.collect()
        live = datetime(2026, 12, 18, 3, 5, tzinfo=UTC)
        self.collect(live)
        self.collect(live + timedelta(minutes=5))
        signals = policy_snapshot(path=self.path, now=live)["signals"]
        self.assertEqual(len(signals), 1)
        s = signals[0]
        self.assertEqual((s["kind"], s["bank"], s["status"]), ("decision", "boj", "pending"))
        self.assertEqual(s["sourceRole"], "official-original")
        self.assertEqual(s["publishedAt"], "2026-12-18T03:03:00+00:00")
        self.assertEqual(s["firstObservedSource"]["url"], "https://www.boj.or.jp/mopo/mpmdeci/mpr_2026/k261218a.pdf")
        self.assertNotIn("加息", s["title"])
        self.assertEqual(self.notify(live)["delivered"], 1)
        self.assertIn("决议声明", self.push.sent[0]["body"])
        self.assertNotIn("日期预告", self.push.sent[0]["body"])

    def test_boj_same_month_change_reuses_versions_and_first_connection_ignores_old_release(self):
        self.collect()
        self.bodies[URL] = table(days="Dec. 16 (Wed.), 17 (Thurs.)")
        self.bodies[JA] = feed(published="Mon, 14 Dec 2026 12:03:00 +0900")
        report = self.collect(NOW + timedelta(minutes=5))
        self.assertEqual(report["localNotices"]["changed"], 1)
        self.assertEqual([event["version"] for _, event in self.sent], [1, 1, 2, 2])
        self.assertFalse(policy_snapshot(path=self.path, now=NOW)["signals"])

    def test_source_isolation_retries_and_malformed_calendar(self):
        with transaction(self.path) as db:
            db.execute("UPDATE sources SET enabled=0 WHERE key IN ('federal-reserve-calendar','boj-policy-ja')")
            selected, _ = _select_due_source_rows(db.execute("SELECT * FROM sources WHERE enabled=1").fetchall(), NOW)
            self.assertFalse([r for r in selected if r["key"].startswith("boj-")])
        self.assertEqual(self.collect()["localNotices"]["date_pending"], 1)
        self.assertEqual(self.collect(NOW + timedelta(minutes=4))["sources"], 0)
        self.bodies[URL] = b"empty"
        report = self.collect(NOW + timedelta(minutes=5))
        self.assertEqual(report["state"], "partial")
        self.assertEqual(report["delivered"], 0)
        self.assertEqual(len(calendar_snapshot(path=self.path, now=NOW)["events"]), 1)
        self.bodies[EN] = feed("Change in the Guideline for Money Market Operations", "/en/mopo/mpmdeci/mpr_2026/k261218a.pdf")
        live = datetime(2026, 12, 18, 3, 5, tzinfo=UTC)
        self.collect(live)
        self.assertIn("/en/", policy_snapshot(path=self.path, now=live)["signals"][0]["firstObservedSource"]["url"])

    def test_official_filter_and_policy_classification(self):
        now = NOW + timedelta(days=1)
        for bad in (feed(host="www.boj.or.jp.invalid"), feed("Quarterly Schedule of Outright Purchases"),
                    feed("(Reference) Change in the Guideline for Money Market Operations"),
                    feed(published="Thu, 08 Oct 2026 11:00:00 +0900"), feed(link="/mopo/mpmsche_minu/index.htm")):
            self.assertEqual(parse_releases(bad, now), [])
        for title in ("金融市場調節方針の変更について", "Statement on Monetary Policy", "当面の金融政策運営について"):
            self.assertEqual(classify_policy(title, "", URL)["kind"], "decision")
        self.assertEqual(classify_policy("调查预计日本央行会加息", "", "https://www.reuters.com/markets/test")["kind"], "forecast")
        self.assertEqual(classify_policy("植田和男谈利率路径", "", "https://www.cnbc.com/test")["kind"], "official_comment")
        for name, doc, kind in [("Minutes", "minu_2026/g261030", "minutes"),
                                ("Summary of Opinions", "opinion_2026/opi261030", "policy_report")]:
            e = parse_releases(feed(name, "/en/mopo/mpmsche_minu/" + doc + ".pdf"), now)[0]
            self.assertEqual(classify_policy(e.title, e.summary, e.url)["kind"], kind)
