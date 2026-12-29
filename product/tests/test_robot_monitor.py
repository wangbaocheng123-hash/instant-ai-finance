from __future__ import annotations

import json
import http.client
import threading
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from instant_ai.auth import OwnerAuth, configure_owner
from instant_ai import server
from urllib.error import HTTPError

from instant_ai import database, robot_monitor as monitor
from instant_ai.robot_sources import FEEDS, parse_entries, parse_series, robots_allowed, read_bluesky, source_url

NOW = datetime(2026, 12, 26, 16, 20, tzinfo=UTC)


class ActivitySeriesTests(unittest.TestCase):
    def test_equal_platform_weights_partial_coverage_and_missing_data(self):
        days = ("2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27")
        fixed = {day: {"share": 10, "effective": 3, "denominator": 30, "state": "complete"} for day in days}
        snapshots = [
            {"day": days[0], "src": "a", "hours": 20, "slots": 100, "observations": 20},
            {"day": days[0], "src": "b", "hours": 22, "slots": 1000, "observations": 0},
            {"day": days[1], "src": "a", "hours": 8, "slots": 50, "observations": 5},
            {"day": days[2], "src": "a", "hours": 0, "slots": None, "observations": None},
            {"day": days[3], "src": "a", "hours": 1, "slots": 50, "observations": 0},
        ]
        points = monitor._activity_series(fixed, snapshots, {"a", "b"}, days[-1])
        self.assertEqual([(p["day"], p["value"], p["state"]) for p in points],
                         [(days[0], 10.0, "complete"), (days[1], 10.0, "partial"),
                          (days[2], None, "missing"), (days[3], 5.0, "live")])
        self.assertEqual((points[0]["platform_count"], points[1]["platform_count"]), (2, 1))
        self.assertIsNone(points[2]["platform_share"])
        self.assertEqual(points[3]["platform_share"], 0.0)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "monitor.db"
        monitor.initialize(self.path, now=NOW - timedelta(days=35))

    def add(self, db, key, title, number, *, url=None, cohort="fixed", age=0):
        return monitor._observe(db, source=key, cohort=cohort, identity=str(number), title=title,
                               url=url or f"https://www.example.com/news/{number}", summary="",
                               publisher=key, published=(NOW - timedelta(hours=age)).isoformat(),
                               observed=NOW)

    def fixed_sources(self, db):
        for key in monitor.FIXED_KEYS:
            monitor._source(db, key, key, "https://www.example.com", "instant-ai", "fixed",
                           "en", "美国", monitor.now_text(NOW))

    def test_extended_discovery_requires_context_and_keeps_fixed_baseline(self):
        rules = {"anchors": [], "categories": {}}
        for title, category in (("新款灵巧手发布", "灵巧手"), ("robotic arm in manufacturing", "工业机器人"),
                                ("具身大模型的训练", "具身智能"), ("協働ロボの応用", "工业机器人")):
            row = monitor.classify(title, "", rules, "ofweek-components", "expanded")
            self.assertIn(category, row["categories"])
            self.assertFalse(monitor.classify(title, "", rules, "sample", "fixed")["relevant"])
        for title in ("扩产行星滚柱丝杠", "六维力传感器落地"):
            self.assertFalse(monitor.classify(title, "", rules, "other", "expanded")["relevant"])
            self.assertTrue(monitor.classify(title, "", rules, "ofweek-components", "expanded")["relevant"])
        for title in ("智元拟发行债券", "拓普集团业绩报告", "普通伺服电机", "robotic process automation"):
            self.assertFalse(monitor.classify(title, "", rules, "topic-bing", "expanded")["relevant"])
        for title, company in (("宇树发布新款机器犬", "宇树科技"), ("智元具身智能产品", "智元机器人"),
                               ("두산로보틱스 협동로봇", "斗山机器人"), ("银河通用人形机器人", "银河通用")):
            self.assertIn(company, monitor.classify(title, "", rules, "topic-bing", "expanded")["companies"])

    def test_multilingual_context_and_unverified_reports(self):
        rules = {"anchors": [], "categories": {}}
        for term in ("紫金矿业铜矿增长", "Auto servo motor sales", "A figure about weather"):
            self.assertFalse(monitor.classify(term,"", rules,"sample","fixed")["relevant"])
        for term in ("机器人用铜材料增长", "Robot rolling technology", "産業用ロボット用センサー", "산업용 로봇 센서", "Servomotor für Industrieroboter"):
            self.assertTrue(monitor.classify(term,"", rules,"sample","fixed")["relevant"], term)
        self.assertIn("上游材料", monitor.classify("机器人用铜","", rules,"sample","fixed")["categories"])
        self.assertEqual(monitor.classify("优必选拟量产机器人","", rules,"x","fixed")["stage"], "expectation")
        self.assertEqual(monitor.classify("优必选机器人已量产","", rules,"x","fixed")["stage"], "commercial_claim")
        self.assertEqual(monitor.classify("New method","", rules,"arxiv-robotics","professional")["stage"], "preprint")

    def test_dedupe_denominator_scope_and_tracking(self):
        a,b,c=sorted(monitor.FIXED_KEYS)
        with monitor.connect(self.path,write=True) as db:
            self.fixed_sources(db)
            monitor._source(db,"social-x","test", "https://www.example.com","public","expanded","","",monitor.now_text(NOW))
            title = "Unitree robotics G1 humanoid launches a new product with revised perception systems"
            self.assertEqual(self.add(db,a,title,1), (1,1))
            self.assertEqual(self.add(db,a,title,1,url="https://example.com/url-changed"), (0,0))
            self.assertEqual(self.add(db,a,title,5,url="https://www.example.com/news/1?utm_source=foo"), (0,0))
            self.assertEqual(self.add(db,b,title+"!",2), (1,1))
            self.assertEqual(self.add(db,b,title+" now",6), (1,1))
            self.assertEqual(self.add(db,c,"A new economic outlook for a different country",3), (1,0))
            self.assertEqual(self.add(db,"social-x","优必选计划明年试产人形机器人",4,cohort="expanded"), (1,1))
            monitor.rebuild_days(db,NOW)
            self.assertEqual(db.execute("SELECT title,url FROM observations WHERE relevant=0").fetchone()[:], ("",""))
        snapshot = monitor.view(30,path=self.path,now=NOW)
        fixed = snapshot["today_points"]["fixed"]
        self.assertEqual((fixed["raw"],fixed["effective"],fixed["denominator"],fixed["events"],fixed["share"]), (3,1,2,1,50))
        self.assertEqual(snapshot["today_points"]["expanded"]["effective"],2)
        self.assertEqual(fixed["state"],"live")
        day = monitor.day_of(NOW)
        self.assertEqual(day,"2026-12-27")
        self.assertEqual(monitor.evidence(day,path=self.path,now=NOW)["total"],4)

    def test_timezone_coverage_and_closed_day_growth(self):
        with monitor.connect(self.path,write=True) as db:
            self.fixed_sources(db)
            yday = NOW.astimezone(monitor.ZONE).date() - timedelta(days=1)
            self.assertFalse(monitor._coverage(db,yday.isoformat(),monitor.now_text(NOW - timedelta(days=35))))
            for key in monitor.FIXED_KEYS:
                for hour in list(range(20)) + [22]:
                    at = datetime(yday.year,yday.month,yday.day,hour,tzinfo=monitor.ZONE)
                    monitor._mark_hour(db,key,at,True)
                    monitor._mark_hour(db,key,at,False)
            self.assertTrue(monitor._coverage(db,yday.isoformat(),monitor.now_text(NOW - timedelta(days=35))))
        points = {}
        for i in range(30):
            day = (yday - timedelta(days=i)).isoformat()
            points[day] = {"day":day,"state":"complete","share":4,"effective":5,"denominator":100,"version":1,"sample":"v1"}
        focal = points[yday.isoformat()]
        focal["share"] = 8
        self.assertEqual(monitor._scope_heat(yday.isoformat(),points),200)
        self.assertEqual(monitor._growth(yday.isoformat(),points,7),0)
        points[(yday-timedelta(days=2)).isoformat()]["version"]=2
        self.assertIsNone(monitor._scope_heat(yday.isoformat(),points))
        self.assertIsNone(monitor._growth(yday.isoformat(),points,7))
        focal["state"] = "live"
        self.assertIsNone(monitor._growth(yday.isoformat(),points,1))

    def test_rule_versions_and_backup_restore(self):
        rule = {"anchors":["LeRobot"],"categories":{"零件测试":["轻量骨架"]},"warning":165}
        item = monitor.save_rules(rule,path=self.path,now=NOW)
        self.assertEqual(item,{"version":2,"effective":"2026-12-28"})
        monitor.save_rules({**rule,"warning":180},path=self.path,now=NOW)
        today = monitor.view(7,path=self.path,now=NOW)
        self.assertEqual(today["rules"]["warning"],150)
        tomorrow = monitor.view(7,path=self.path,now=NOW+timedelta(days=1))
        self.assertEqual(tomorrow["rules"]["warning"],180)
        self.assertEqual(len(tomorrow["rule_history"]),3)
        monitor.backup(self.path,NOW)
        backed = self.path.parent / "backups" / "2026-12-27.db"
        self.assertTrue(backed.exists())
        self.assertEqual(monitor.view(7,path=backed,now=NOW+timedelta(days=1))["rules"]["warning"],180)
        with sqlite3.connect(backed) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
        with self.assertRaises(ValueError):
            monitor.save_rules({**rule,"warning":10}, path=self.path,now=NOW)

    def test_real_news_projection_without_second_poll_or_mutation(self):
        news_path = self.path.parent / "news.db"
        database.initialize(news_path)
        database.seed_sources(news_path)
        with database.connect(news_path) as db:
            at = monitor.now_text(NOW)
            source_id = db.execute("SELECT id FROM sources WHERE key='cnbc-top-news'").fetchone()[0]
            db.execute("""INSERT INTO evidence(id,source_id,source_item_id,url,title,fetched_at,published_at,
              content_hash,raw_path,mime_type,http_status,publisher_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("a",source_id,"article","https://www.cnbc.com/test","Humanoid robots explained",at,at,
                 "x","","text/xml",200,"CNBC"))
        before = news_path.read_bytes()
        with monitor.connect(self.path,write=True) as db:
            monitor.project_news(db,NOW,news_path=news_path)
            monitor.project_news(db,NOW+timedelta(minutes=15),news_path=news_path)
            db.execute("DELETE FROM observations WHERE relevant=0")
            self.assertEqual(db.execute("SELECT cohort,count(*) FROM observations GROUP BY cohort").fetchone()[:], ("fixed",1))
        self.assertEqual(news_path.read_bytes(),before)

    def test_failure_does_not_fill_missing_counts_and_next_check_is_limited(self):
        get_calls = []
        def getter(host,url,**conditional):
            get_calls.append(url)
            if url.endswith("robots.txt"):
                return {"status":200,"body":b"User-agent: *\nDisallow: /\n"}
            raise AssertionError("blocked feed cannot be read")
        monitor.tick(path=self.path,now=NOW,news_path=self.path.parent/"empty",getter=getter)
        snap = monitor.view(30,path=self.path,now=NOW)
        self.assertFalse(snap["today_points"])
        self.assertTrue(all(s["state"]=="error" for s in snap["sources"]))
        first = len(get_calls)
        monitor.tick(path=self.path,now=NOW+timedelta(minutes=15),news_path=self.path.parent/"empty",getter=getter)
        self.assertEqual(first,len(get_calls))
        self.assertEqual(snap["growth"], {"1":None,"7":None,"20":None,"30":None})

    def test_http_owner_gate_private_diagnostics_and_rule_write(self):
        auth_path = self.path.parent / "owner.json"
        configure_owner("synthetic-owner", "synthetic-password-2026", auth_path)
        owner = OwnerAuth(required=True, path=auth_path)
        with patch.object(server, "AUTH", owner), patch.object(monitor, "ROOT", self.path.parent):
            httpd = server.BoundedThreadingHTTPServer(("127.0.0.1", 0), server.InstantAIHandler)
            worker = threading.Thread(target=httpd.serve_forever, daemon=True)
            worker.start()
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=4)

            def request(method, route, payload=None, headers=None):
                conn.request(method, route, json.dumps(payload) if payload else None, headers or {})
                response = conn.getresponse()
                return response.status, response.getheader("Set-Cookie"), json.loads(response.read())

            try:
                self.assertEqual(request("GET", "/api/robots?days=7")[0],401)
                self.assertEqual(request("GET", "/api/robots/evidence?day=2026-12-26")[0],401)
                self.assertEqual(request("GET", "/api/robots/opinion/evidence?day=2026-12-26")[0],401)
                self.assertEqual(request("GET", "/api/robots/youtube")[0],401)
                self.assertEqual(request("GET", "/api/internal/robot-monitor-diagnostics")[0],200)
                self.assertEqual(request("GET", "/api/internal/robot-monitor-diagnostics",
                    headers={"X-Forwarded-Proto":"https"})[0],404)
                method = {"X-Instant-AI":"1","Content-Type":"application/json"}
                result = request("POST","/api/auth/login",{"username":"synthetic-owner","password":"synthetic-password-2026"},method)
                self.assertEqual(result[0],200)
                method["Cookie"] = result[1].split(";",1)[0]
                self.assertEqual(request("GET","/api/robots?days=7", headers=method)[0],200)
                self.assertEqual(request("GET","/api/robots/evidence?day=2026-12-26&cohort=expanded", headers=method)[0],200)
                self.assertEqual(request("GET","/api/robots/evidence?day=2026-12-26&cohort=unknown", headers=method)[0],400)
                self.assertEqual(request("GET","/api/robots?days=-1", headers=method)[0],400)
                self.assertEqual(request("POST","/api/robots/rules",{"anchors":[],"categories":{},"warning":175}, method)[0],200)
            finally:
                conn.close()
                httpd.shutdown()
                httpd.server_close()
                worker.join(4)

    def test_adapters_and_permission(self):
        allowed = lambda host,url: {"status":200,"body":b"User-agent: *\nAllow: /*.json$\nAllow: /*.json?*$\nDisallow: /\n"}
        self.assertTrue(robots_allowed("https://hacker-news.firebaseio.com/v0/topstories.json",allowed))
        self.assertFalse(robots_allowed("https://hacker-news.firebaseio.com/private",allowed))
        def unavailable(host,url):
            raise HTTPError(url,403,"Forbidden",{},None)
        with self.assertRaises(HTTPError):
            robots_allowed("https://www.example.com/rss",unavailable)
        arxiv = next(f for f in FEEDS if f.key=="arxiv-robotics")
        sample = b"<rss><channel><item><title>Robot report 2026-12-22</title><link>https://arxiv.org/abs/123</link></item></channel></rss>"
        self.assertIsNone(parse_entries(arxiv,sample)[0].published_at)
        gdelt = next(f for f in FEEDS if f.key=="gdelt-robotics")
        response = {"timeline":[{"series":"Article Count","data":[{"date":"20261225T000000Z","value":12}]}]}
        self.assertEqual(parse_series(gdelt,json.dumps(response).encode(),NOW),[("2026-12-25","articles",12)])
        response["timeline"][0]["data"].append({"date":"20261226T000000Z","value":4})
        self.assertEqual(parse_series(gdelt,json.dumps(response).encode(),NOW),[("2026-12-25","articles",12)])
        response["timeline"][0]["data"].append({"date":"20261225T040000Z","value":9})
        with self.assertRaises(ValueError):
            parse_series(gdelt,json.dumps(response).encode(),NOW)
        crossref = next(f for f in FEEDS if f.key=="crossref-robotics")
        self.assertIn("rows=15",source_url(crossref,NOW))
        self.assertEqual(read_bluesky(b'{"topics":[{"topic":"robot","link":"/search?q=robot"}]}')[0][2],"robot")


if __name__ == "__main__":
    unittest.main()
