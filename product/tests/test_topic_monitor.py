"""Isolated owner contract, synthetic coverage cases and restart checks."""
from datetime import UTC, datetime
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from instant_ai import topic_news as news, topic_douyin as dy, topic_platforms as platforms
from instant_ai.topic_monitor import Monitor
from instant_ai.blogger_library import BloggerLibrary
from instant_ai.collectors import Entry, FetchResult


class Topics(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"database"/"finance.db"
        self.m = Monitor(self.path, BloggerLibrary(Path(directory.name) / "blogger-agent"))
        self.now = int(time.time())//60*60
        self.authors = [dict(id=str(i),name="同名") for i in range(56)]

    def run_job(self, count=1, **kwargs):
        return self.m.dispatch(dict(dict(action="query",q="项目",mode="dy",authors=self.authors[:count],
                                         end=news.iso(self.now)),**kwargs))

    def work(self, i, t, text="我支持项目", **kwargs):
        return dict(dict(work_id=str(i),url="https://www.douyin.com/video/"+str(i),title="项目",
                         published_at=news.iso(self.now-t),collected_at=news.iso(self.now),text_status="official",text=text),**kwargs)

    def send(self,j,aid,works,status="complete",**kwargs):
        claim=self.m.worker({"action":"claim"})["job"]
        self.assertEqual(str(aid),claim["author_id"])
        p=dict(action="submit",job_id=j["id"],lease=claim["lease"],author_id=str(aid),status=status,
               checked_from=claim["window_start"],checked_until=claim["window_end"],works=works)
        p.update(kwargs)
        return self.m.worker(p),p

    def test_acceptance_56_people_76_works_first_speech_and_replay(self):
        j=self.run_job(56)
        total=0
        for i in range(50):
            n = 10 if i==0 else 3 if 1<=i<=4 else 2 if i<32 else 0
            # 10 + 4*3 + 27*2 = 76
            word = "我支持项目" if i<15 else "我反对项目" if i<22 else "我对项目中立" if i<28 else "据报道我支持项目？"
            works=[self.work(i*100+t,60+i*1200+t,word) for t in range(n)]
            total+=n
            result,p=self.send(j,i,works)
            self.assertTrue(all(a["ok"] for a in result["items"]))
            if i==0:
                self.assertTrue(all(a["result"]=="duplicate" for a in self.m.worker(p)["items"]))
        d=self.m.view(j["id"])["dy"]
        self.assertEqual(total,76)
        self.assertEqual((d["confirmed"],d["complete"],d["silent"],d["missing"],d["total"]),(32,50,18,6,76))
        self.assertEqual(sum(p["value"] or 0 for p in d["curve"]),32)
        self.assertEqual(d["votes"],dict(支持=15,反对=7,中立=6,未明=4))
        self.assertIsNone(d["delta"])
        self.assertTrue(any(p["value"] is None for p in d["curve"]))

    def test_work_revisions_withdrawal_snapshots_and_rollback(self):
        j=self.run_job()
        snaps=[dict(observed_at=news.iso(t),comments=c) for t,c in [(j["start"],50),(j["end"],80)]]
        good=self.work(1,86400,snapshots=snaps)
        bad=self.work(2,60,snapshots=[dict(observed_at="bad")])
        result,p=self.send(j,0,[good,bad])
        self.assertEqual([r["ok"] for r in result["items"]],[True,False])
        self.assertEqual(result["status"],"partial")
        self.assertEqual(self.m.view(j["id"])["dy"]["total"],1)
        p["works"]=[good]
        for _ in range(2):
            self.m.worker(p)
            self.assertEqual(self.m.view(j["id"])["dy"]["delta"],30)
        good["snapshots"][1]["comments"]=30
        self.m.worker(p)
        self.assertIsNone(self.m.view(j["id"])["dy"]["delta"])
        p["works"]=[dict(work_id="1",version=2,withdrawn=True)]
        self.m.worker(p)
        self.assertEqual(self.m.view(j["id"])["dy"]["total"],0)
        self.assertFalse(self.m.worker(dict(p,works=[self.work(1,60,url="https://invalid.example/")]))["items"][0]["ok"])

    def test_author_vs_audience_and_turn(self):
        j=self.run_job(replies=True, event=news.iso(self.now-120))
        comments=[dict(text="我反对项目",is_author=True,author_id=key,published_at=news.iso(self.now-5)) for key in ("fan","0")]
        self.send(j,0,[self.work(1,60,comments=comments)])
        d=self.m.view(j["id"])["dy"]
        self.assertEqual(d["authors"][0]["vote"],"反对")
        self.assertEqual([v["vote"] for v in d["authors"][0]["history"]],["支持","反对"])
        self.assertEqual(d["audience"],{"反对":1})
        self.assertEqual(d["median"],60)
        self.m.dispatch(dict(action="correct",id=j["id"],work="1",vote="中立"))
        self.assertEqual(self.m.view(j["id"])["dy"]["votes"]["中立"],1)

    def test_coverage_resume_reuse_and_partial(self):
        j=self.run_job()
        other=self.run_job(q="完全无关")
        _,p=self.send(j,0,[self.work(1,30)],checked_from=news.iso(j["start"]+1),next_cursor="page2")
        self.assertEqual(self.m.view(j["id"])["dy"]["complete"],0)
        with self.m.open(True) as db:
            db.execute("UPDATE dy.scans SET expires=0")
        lease=self.m.worker({"action":"claim"})["job"]
        self.assertEqual(lease["cursor"],"page2")
        with self.assertRaises(ValueError):self.m.worker(p)
        self.m.worker(dict(p,lease=lease["lease"],checked_from=news.iso(j["start"])))
        alt=self.m.view(other["id"])["dy"]
        self.assertEqual((alt["total"],alt["complete"],alt["silent"]),(0,1,1))
        self.assertIsNone(self.m.worker({"action":"claim"})["job"])

    def test_watch_status_is_saved_schedule_not_query_or_local_completion(self):
        status = lambda: self.m.dispatch(dict(action="watch_status"))["watches"]
        self.run_job(q="单次")
        self.assertEqual(status(), [])
        j = self.run_job(2, action="watch", q="黄金", price=True, minutes=15)
        self.assertEqual(status()[0]["state"], "pending")
        with self.m.open(True) as db:
            db.execute("UPDATE jobs SET state='done'")
        w, = status()
        self.assertEqual((w["job"], w["minutes"], w["mode"], w["price"]), (j["id"], 15, "dy", True))
        self.assertEqual((w["dy"]["online"], w["dy"]["complete"], w["dy"]["total"]), (False, 0, 2))
        self.assertNotIn("news", w)
        self.assertNotIn("同名", json.dumps(w, ensure_ascii=False))
        self.send(j, 0, [])
        self.assertEqual(status()[0]["dy"]["complete"], 1)
        self.assertTrue(status()[0]["dy"]["online"])
        self.m.dispatch(dict(action="toggle", id=j["watch"], active=False))
        self.assertIsNone(status()[0]["due"])
        self.m.dispatch(dict(action="toggle", id=j["watch"], active=True))
        self.assertIsNotNone(status()[0]["due"])
        self.assertEqual(len(self.m.catalog()["history"]), 2)
        # Paused jobs can age out of history without deleting the schedule.
        self.m.cleanup(int(time.time()) + 31*86400)
        self.assertIsNone(status()[0]["job"])

    def test_watch_status_latest_run_per_schedule_and_cached_sources(self):
        first = self.run_job(action="watch", q="旧主题")
        w = self.run_job(action="watch", q="机器人", replace=first["watch"], mode="both",
                         platforms={"douyin_hot":""}, scope="all")
        self.run_job(q="一次性")
        with self.m.open(True) as db:
            db.execute("UPDATE results SET state='cached' WHERE job=?", (w["id"],))
            db.execute("UPDATE results SET state='ok' WHERE job=? AND key IN ('archive','google')", (w["id"],))
            db.execute("INSERT INTO platform_results VALUES(?, 'douyin_hot','failed','',?)",(w["id"],self.now))
            db.execute("INSERT INTO aggregates VALUES(?,?,0)", (w["id"], json.dumps({"total":0})))
            db.execute("UPDATE jobs SET created=?, state='done'", (self.now,))
        item, = Monitor(self.path).watch_status(self.now)["watches"]
        self.assertEqual((item["q"], item["job"], item["dy"]["total"]), ("机器人", w["id"], 1))
        counts = item["news"]
        self.assertEqual((counts["ok"], counts["hits"], counts["total"]-counts["cached"]), (1, 0, 2))

    def test_sentiment_price_synonyms_require_clear_author_stance(self):
        cfg = dict(price=True, target="黄金", horizon="")
        for text, expected in [("我看多黄金", "看涨"), ("我个人看空黄金", "看跌"),
                               ("我不看空黄金", "未明"), ("我看多还是看空黄金？", "未明"),
                               ("据报道我看空黄金", "未明"), ("我看多铜", "未明")]:
            self.assertEqual(dy.opinion(text, cfg), expected)
        self.assertEqual(dy.opinion("我看多黄金", dict(cfg, price=False)), "未明")

    def test_subscription_group_and_history(self):
        group=self.m.dispatch(dict(action="group",name="测试",authors=self.authors[:2]))
        w=self.run_job(2,action="watch",group=group["id"])
        self.m.dispatch(dict(action="toggle",id=w["watch"],active=False))
        self.run_job(q="临时")
        self.assertEqual(len(self.m.catalog()["watches"]),1)
        self.assertFalse(self.m.catalog()["watches"][0]["active"])
        self.m.dispatch(dict(action="toggle",id=w["watch"],active=True))
        self.assertTrue(self.m.run_one())
        self.assertEqual(len(self.m.catalog()["history"]),3)
        self.run_job(action="watch",q="新主题",replace=w["watch"])
        self.assertEqual(self.m.catalog()["watches"][0]["cfg"]["q"],"新主题")
        self.assertEqual(self.m.view(w["id"])["cfg"]["q"],"项目")
        self.m.dispatch(dict(action="remove_group",id=group["id"]))
        self.assertFalse(self.m.catalog()["groups"])
        self.assertEqual(len(self.m.view(w["id"])["cfg"]["authors"]),2)

    def test_query_terms_and_filters(self):
        cfg=news.plan({"q":"英伟达 芯片 +出口 -传言"})
        self.assertTrue(news.match("NVIDIA 芯片出口",cfg))
        self.assertFalse(news.match("英伟达选择出口",cfg))
        self.assertFalse(news.match("英伟达芯片出口传言",cfg))
        with self.assertRaises(ValueError):self.run_job(end=news.iso(self.now+600))
        with self.assertRaises(ValueError):self.run_job(platforms=dict(weibo="http://localhost"))

    def test_news_isolation_dedup_gaps_and_source_backoff(self):
        def fetch(k,url,etag,modified):
            if k=="bing":raise TimeoutError()
            items=[Entry("1","项目 A","https://www.theguardian.com/test?utm_source=xx","",news.iso(self.now-20)),
                   Entry("2","项目 A","https://www.theguardian.com/second","",news.iso(self.now-100)),
                   Entry("3","其他","https://www.theguardian.com/foo","",news.iso(self.now-100000))]
            return FetchResult(200,"",b"","v1",""),items if k=="guard" else []
        with patch.object(news,"fetch",side_effect=fetch):
            j=self.run_job(mode="news")
            self.assertIsNone(j["news"]["total"])
            self.m.run_one()
            got=self.m.view(j["id"])
            self.assertEqual((got["news"]["raw"],got["news"]["total"]),(2,1))
            self.assertEqual(len(got["news"]["reports"][0]["refs"]),2)
            self.assertIsNone(got["news"]["denominator"])
            self.assertEqual(next(r["state"] for r in got["sources"] if r["key"]=="bing"),"failed")
            other=self.run_job(mode="news",q="无关")
            self.m.run_one()
            self.assertFalse(self.m.view(other["id"])["news"]["reports"])
            self.m.cleanup(self.now+4*news.DAY)
            self.assertFalse(self.m.view(j["id"])["news"]["reports"])

    def test_boards_do_not_enter_news(self):
        job=self.run_job(mode="news",platforms={"weibo_hot":"","douyin_hot":""})
        value=dict(schema_version=1,boards=[dict(platform="weibo",ok=True,fetched_at=news.iso(self.now-100),
                            items=[dict(title="项目",rank=1,url="https://s.weibo.com/weibo?q=test")])])
        response=FetchResult(200,"application/json",json.dumps(value).encode(),None,None)
        with patch.object(platforms.collectors,"fetch",return_value=response):
            platforms.boards(self.m,job,job["cfg"]["platforms"])
        data=self.m.view(job["id"])
        self.assertEqual([s["state"] for s in data["platforms"]],["failed","ok"])
        self.assertFalse(data["news"]["reports"])

    def test_separate_platform_cache_and_failed_source(self):
        job=self.run_job(mode="news",platforms=dict(youtube="UC"+"a"*22,facebook=""))
        def response(*args):
            return [("项目","https://www.youtube.com/watch?v=demo",news.iso(self.now-100))],None,None
        with patch.dict(platforms.DRIVERS,{"youtube":response}):
            for k,v in job["cfg"]["platforms"].items():
                platforms.collect(self.m,job,k,v)
            data=self.m.view(job["id"])["platforms"]
            self.assertEqual(len(next(s for s in data if s["key"]=="youtube")["items"]),1)
            self.assertEqual(next(s for s in data if s["key"]=="facebook")["state"],"failed")
            another=self.run_job(q="新题",mode="news",platforms=dict(youtube="UC"+"a"*22))
            platforms.collect(self.m,another,"youtube","UC"+"a"*22)
            self.assertEqual(self.m.view(another["id"])["platforms"][0]["items"],[])

    def test_offline_owner_import_cannot_certify_live(self):
        j=self.run_job()
        result=self.m.dispatch(dict(action="import",job_id=j["id"],author_id="0",works=[self.work(1,10)],status="complete"))
        self.assertEqual(result["status"],"unchecked")
        self.assertFalse(self.m.view(j["id"])["online"])
        self.assertEqual(self.m.view(j["id"])["dy"]["complete"],0)


    def test_same_interval_comparison_and_metadata_only_retention(self):
        def fetch(key,*args):
            host="theguardian.com" if key=="guard" else "bbc.com"
            return FetchResult(200,"",b"",None,None),[
                Entry(str(day),"项目发布"+str(day),f"https://{host}/{day}","",news.iso(self.now-day*86400-120))
                for day in (0,1,2)]
        with patch.object(news,"fetch",side_effect=fetch):
            first=self.run_job(mode="news",scope="fixed",end=news.iso(self.now-86400))
            self.m.run_one()
            with self.m.open(True) as db:db.execute("DELETE FROM limits")
            second=self.run_job(mode="news",scope="fixed")
            self.m.run_one()
            self.assertEqual(self.m.view(second["id"])["news"]["previous"],1)
            self.m.cleanup(self.now+5*news.DAY)
            old=self.m.view(first["id"])["news"]
            self.assertTrue(old["expired"])
            self.assertEqual(old["total"],1)
            self.assertFalse(old["reports"])

    def test_cluster_project_and_action_with_time_limit(self):
        rows=[]
        for i,title in enumerate(("滨海大桥正式开通","滨海大桥今天通车","新海大桥开通","滨海大桥恢复通车")):
            rows.append(dict(source="bbc",url=f"https://bbc.com/{i}",publisher="BBC",title=title,seen=self.now,
                             published=self.now-60-i*100-(2*news.DAY if i==3 else 0)))
        job=self.run_job(mode="news",days=7,q="大桥")
        result=news.summarize(job,rows,[])
        self.assertEqual(result["events"],3)
        self.assertEqual(result["ranks"][0]["count"],2)

    def test_signed_worker_owner_isolation_and_replay(self):
        import threading, secrets
        from http.server import ThreadingHTTPServer
        from http.client import HTTPConnection
        from instant_ai.blogger_http import BloggerTransferHTTP
        from instant_ai.blogger_ingest import sign_manifest
        from instant_ai.server import InstantAIHandler
        secret=secrets.token_bytes(32)
        service=ThreadingHTTPServer(("127.0.0.1",0),InstantAIHandler)
        service.topic_monitor=self.m
        service.blogger_transfer=BloggerTransferHTTP(root=self.path.parent.parent/"isolated",secrets={("test","topic"):secret})
        self.addCleanup(service.server_close)
        threading.Thread(target=service.serve_forever,daemon=True).start()
        self.addCleanup(service.shutdown)
        body=b'{"action":"claim"}'
        path="/api/topics/worker"
        def post(url,headers):
            conn=HTTPConnection(*service.server_address,timeout=5)
            try:
                conn.request("POST",url,body,{"Content-Type":"application/json",**headers})
                response=conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()
        auth=sign_manifest(secret,body,node_id="test",key_id="topic",timestamp=int(time.time()),
                           nonce=secrets.token_hex(16),path=path).as_headers()
        self.assertEqual(post(path,{}),401)
        self.assertEqual(post(path,auth),200)
        self.assertEqual(post(path,auth),401)
        self.assertEqual(post("/api/topics",auth),403)
        with patch("instant_ai.server.AUTH") as owner:
            owner.required=True
            owner.setup_required=False
            owner.session.return_value=None
            self.assertEqual(post("/api/topics",{"X-Instant-AI":"1"}),401)


    def test_only_selected_platform_does_not_query_search_engines(self):
        job=self.run_job(mode="news",scope="platform",platforms={"kuaishou":""})
        with patch.object(news,"fetch") as getter:
            self.m.run_one()
            getter.assert_not_called()
        result=self.m.view(job["id"])
        self.assertFalse(result["sources"])
        self.assertEqual(result["platforms"][0]["state"],"failed")
        self.assertIsNone(result["news"]["total"])
