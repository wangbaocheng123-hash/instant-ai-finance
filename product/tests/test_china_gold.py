from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from instant_ai import china_gold as gold, server
from instant_ai.official_monitor import validate_official_url

NOW = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)


def document(s):
    return gold.Document(s.encode()).root


def table(year, numbers, *, pad=False):
    def tr(values):
        return "<tr>" + "".join("<td>" + text + "</td>" for text in values) + "</tr>"
    padding = [""] if pad else []
    cells = [f"{x}<span> 万盎司</span>" if x is not None else "" for x in numbers for _ in range(2)]
    return ("<table>" + tr(["官方储备资产"]) +
            tr(["项目 Item"] + [f"{year}.{m:02d}" for m in range(1, 13)] + padding) +
            tr(["4. 黄金 Gold"] + ["123.00"] * 24) +
            tr([""] + cells + padding) + "</table>")


def fake_source(source, years, read, clock):
    points = []
    for year in years:
        for i in range(1, 13):
            month = f"{year}-{i:02d}"
            n = (year - 2000) * 12 + i
            points.append({"period": month, "source": source, "reserve": n, "url": gold.INDEX[source],
                           "observedAt": clock().isoformat(), "tableDate": None})
    return points, []


class ChinaGold(unittest.TestCase):
    def test_original_header_quantity_not_valuation_or_double_count(self):
        raw = table(2028, [9100, None, 9099] + [None] * 9, pad=True)
        result = gold.parse_reserves(document(raw), 2028)
        self.assertEqual(result, {"2028-01": 9100, "2028-03": 9099})
        for bad in [raw.replace("9100", "9101", 1), raw.replace("2028.01", "2028.02"),
                    raw.replace("万盎司", "百万美元"), raw.replace("4. 黄金", "5. 黄金"),
                    raw.replace("官方储备资产", "其他资料"), table(2028, [None] * 12)]:
            with self.assertRaises(ValueError):
                gold.parse_reserves(document(bad), 2028)

    def test_current_year_links_discovered_and_isolated(self):
        pbc = document('<a href="/diaochatongjisi/116219/116319/2030ntjsj/index.html">2030年统计数据</a>'
                       '<a href="/diaochatongjisi/116219/116319/2030ntjsj/hbtjgl/index.html">货币统计概览</a>')
        self.assertIn(2030, gold._index("pbc", pbc))
        path = "/diaochatongjisi/attachDir/2030/12/2030120716124653436.htm"
        index = '<tr><td>官方储备资产 Official reserve assets</td><td><a href="' + path + '">htm</a></td></tr>'
        self.assertEqual(gold._table_link("pbc", document(index)), gold.PBC + path)
        safe = document('<a href="/safe/2020/0207/12345.html">官方储备资产（2028年）</a>')
        self.assertEqual(gold._index("safe", safe)[2028], gold.SAFE + "/safe/2020/0207/12345.html")
        self.assertEqual(gold._table_link("safe", document('<a href="/safe/2030/0206/12345.html">html</a>')),
                         gold.SAFE + "/safe/2030/0206/12345.html")
        for url in ["https://example.org" + path, path + "?other", "/unreviewed.htm", "//127.0.0.1/"]:
            with self.assertRaises(ValueError):
                gold._table_link("pbc", document(index.replace(path, url)))
        with self.assertRaises(ValueError):
            validate_official_url(gold.INDEX["safe"])
        with self.assertRaises(ValueError):
            validate_official_url("https://other.pbc.gov.cn/", exact_hosts=gold.HOSTS)

    def test_monthly_delta_zero_gap_and_reduction(self):
        records = {p: {"reserve": reserve} for p, reserve in (
            ("2025-12", 8000), ("2026-01", 8003), ("2026-02", 8003),
            ("2026-04", 8002), ("2026-05", 8000))}
        data = gold._monthly(records, "2026-05")
        self.assertEqual(len(data), 120)
        self.assertEqual([p["change"] for p in data[-5:]], [3, 0, None, None, -2])
        self.assertEqual(data[-3]["status"], "missing")
        self.assertEqual(data[-2]["status"], "missing_base")
        self.assertEqual(data[-1]["tonnes"], -0.622069536)
        self.assertEqual(data[-5]["tonnes"], 0.933104304)

    def collect(self, source, previous=None, now=NOW):
        with patch.object(gold, "_collect_source", side_effect=source):
            return gold.collect(previous, clock=lambda: now)

    def test_no_future_data_previous_months_and_retained_history(self):
        request = Mock(side_effect=fake_source)
        previous = self.collect(request)
        feed = previous["payload"]
        self.assertEqual(feed["latestPeriod"], "2026-11")
        self.assertEqual(feed["status"], "ok")
        self.assertEqual(feed["points"][0]["period"], "2016-12")
        self.assertTrue(all(p["change"] == 1 for p in feed["points"]))
        request.reset_mock()
        newer = self.collect(request, previous, NOW + timedelta(minutes=5))
        self.assertTrue(all(args[0][1] == [2026] for args in request.call_args_list))
        self.assertEqual(newer["payload"]["points"], feed["points"])
        failed = self.collect(Mock(side_effect=OSError), newer)
        self.assertEqual(failed["payload"]["status"], "stale")
        self.assertEqual(failed["payload"]["points"], feed["points"])

    def test_blank_in_revised_table_marks_held_value_as_unverified(self):
        def incomplete(*args):
            rows, _ = fake_source(*args)
            return [p for p in rows if p["period"] != "2026-04"], []
        prior = self.collect(fake_source)
        current = self.collect(incomplete, prior)
        self.assertEqual(current["payload"]["status"], "partial")
        self.assertEqual(current["payload"]["sources"]["safe"]["failedYears"], [2026])
        self.assertEqual(current["payload"]["points"], prior["payload"]["points"])
        self.assertEqual(self.collect(fake_source, current)["payload"]["status"], "ok")

    def test_revisions_conflicts_and_missing_publishers(self):
        def revision(*args):
            rows, failures = fake_source(*args)
            for row in rows:
                if row["period"] == "2026-10":
                    row["reserve"] += 2
            return rows, failures

        def disagree(*args):
            return (revision if args[0] == "pbc" else fake_source)(*args)

        def delayed(*args):
            if args[0] == "safe":
                raise TimeoutError()
            return revision(*args)

        base = self.collect(fake_source)
        single = self.collect(delayed)
        self.assertEqual(single["payload"]["status"], "partial")
        self.assertEqual(single["payload"]["points"][-1]["change"], -1)
        mismatch = self.collect(disagree, base)
        self.assertEqual(mismatch["payload"]["status"], "conflict")
        self.assertEqual(mismatch["payload"]["points"][-2]["reserve"], base["payload"]["points"][-2]["reserve"])
        self.assertEqual([p["change"] for p in mismatch["payload"]["points"][-2:]], [None, None])
        still = self.collect(delayed, mismatch)
        self.assertEqual(still["payload"]["status"], "conflict")
        final = self.collect(revision, still)
        self.assertEqual(final["payload"]["status"], "ok")
        self.assertEqual([p["change"] for p in final["payload"]["points"][-2:]], [3, -1])

    def test_delayed_first_release_and_weekend(self):
        def last_year(*args):
            rows, _ = fake_source(*args)
            return [p for p in rows if p["period"] < "2027-01"], [2027]
        sunday = datetime(2027, 2, 6, 16, 0, tzinfo=UTC)
        self.assertEqual(gold.poll_seconds(sunday, "waiting"), 300)
        result = self.collect(last_year, now=sunday)
        self.assertEqual(result["payload"]["status"], "waiting")
        self.assertEqual(result["payload"]["latestPeriod"], "2026-12")
        self.assertEqual(result["payload"]["points"][-1]["period"], "2026-12")
        self.assertEqual(self.collect(last_year, result, sunday + timedelta(days=1))["payload"]["status"], "delayed")
        updated = self.collect(fake_source, result, sunday + timedelta(minutes=5))
        self.assertEqual(updated["payload"]["latestPeriod"], "2027-01")
        self.assertEqual(updated["payload"]["points"][-1]["change"], 1)

    def test_monitor_failure_does_not_end_loop_or_lose_last_snapshot(self):
        prior = self.collect(fake_source)
        with tempfile.TemporaryDirectory() as folder, patch.object(gold, "_snapshot", gold.snapshot()):
            path = Path(folder) / "sample.json"
            stop = Mock()
            stop.is_set.side_effect = [False, False, False, True]
            fetch = Mock(side_effect=[prior, TimeoutError(), TimeoutError()])
            gold.run_monitor(stop_event=stop, fetch=fetch, clock=lambda: NOW, path=path)
            self.assertEqual(stop.wait.call_count, 3)
            self.assertIs(fetch.call_args.args[0], prior)
            self.assertEqual(gold.snapshot()["status"], "stale")
            self.assertEqual(gold.snapshot()["latestPeriod"], "2026-11")
            self.assertEqual(gold._load_cache(path, NOW), prior)
            self.assertIsNone(gold._load_cache(path, NOW + timedelta(days=7)))
            path.write_text(json.dumps({**prior, "byMonth": {"2026-04": None}}))
            self.assertIsNone(gold._load_cache(path, NOW))
            path.write_text("{")
            self.assertIsNone(gold._load_cache(path, NOW))

    def test_read_only_internal_bridge(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.InstantAIHandler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            with patch.object(gold, "_snapshot", self.collect(fake_source)["payload"]):
                conn.request("GET", gold.FEED_PATH)
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                body = json.loads(response.read())
                self.assertEqual(len(body["points"]), 120)
                self.assertEqual(body["unit"], "万盎司")
                for name in ["Forwarded", "X-Forwarded-For", "Origin", "Sec-Fetch-Mode", "X-Real-IP", "Via"]:
                    conn.request("GET", gold.FEED_PATH, headers={name: "test"})
                    response = conn.getresponse()
                    response.read()
                    self.assertEqual(response.status, 404)
                conn.request("GET", gold.FEED_PATH + "?url=other")
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 404)
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(2)
