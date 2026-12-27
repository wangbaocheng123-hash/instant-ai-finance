"""End-to-end checks of owner health, restart handling and bounded probes."""
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from instant_ai import topic_channels as ch, topic_news as news, topic_platforms as social
from instant_ai import robot_monitor, robot_opinion, robot_youtube
from datetime import datetime, UTC, timedelta
from instant_ai.blogger_library import BloggerLibrary
from instant_ai.collectors import Entry, FetchResult
from instant_ai.topic_monitor import Monitor


class ChannelTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"database"/"finance.db"
        self.library=BloggerLibrary(Path(tmp.name)/"blogger-agent")
        self.m=Monitor(self.path,self.library)
        self.now=int(time.time())

    def get(self,key,at=None):
        return next(x for x in ch.view(self.m,at or self.now)["items"] if x["id"]==key)

    def test_start_failure_retention_recovery_and_restart(self):
        with self.m.open(True) as db:
            ch.start(db,"google",100)
            ch.finish(db,"google",101,"ok","成功",10)
            for t in (120,130):
                ch.start(db,"google",t)
                ch.finish(db,"google",t+1,"failed","异常")
        self.m=Monitor(self.path,self.library)
        row=self.get("google")
        self.assertEqual((row["trouble"],row["failed"],row["success"],row["failures"]),(121,131,101,2))
        with self.m.open(True) as db:ch.start(db,"google",140)
        self.assertEqual(self.get("google",150)["state"],"running")
        self.assertEqual(self.get("google",270)["state"],"stale")
        with self.m.open(True) as db:ch.interrupted(db,271)
        self.assertEqual(self.get("google")["trouble"],121)
        with self.m.open(True) as db:ch.finish(db,"google",300,"ok","恢复")
        row=self.get("google")
        self.assertEqual((row["trouble"],row["recovered"],row["failures"]),(None,300,0))
        self.assertEqual(ch.view(self.m,301)["events"][0]["state"],"recovered")

    def test_real_driver_probe_without_jobs_and_shared_limits(self):
        self.m.dispatch(dict(action="channel_check",id="google"))
        self.assertEqual(self.get("google")["state"],"queued")
        with self.assertRaises(ValueError):self.m.dispatch(dict(action="channel_check",id="google"))
        def read(key,url,*_):
            self.assertEqual(self.get(key)["state"],"running")
            self.assertTrue(url.startswith("https://news.google.com/"))
            return FetchResult(200,"",b"","",""),[Entry("id","测试","https://example.org/1","",news.iso(self.now-1))]
        with patch.object(news,"fetch",side_effect=read):ch.probe(self.m)
        self.assertEqual(self.get("google")["count"],1)
        with self.assertRaises(ValueError):self.m.dispatch(dict(action="channel_check",id="google"))
        self.assertEqual(self.m.catalog()["history"],[])
        with self.m.open() as db:
            self.assertFalse(db.execute("SELECT * FROM hits").fetchall())

    def test_empty_or_blocked_news_is_not_success(self):
        for key,exc in [("bing",HTTPError("https://example.org/private",429,"private",{},None)),("bbc",None)]:
            self.m.dispatch(dict(action="channel_check",id=key))
            with patch.object(news,"fetch",return_value=(FetchResult(200,"",b"","",""),[]),side_effect=exc):
                ch.probe(self.m)
            row=self.get(key)
            self.assertEqual(row["state"],"limited" if exc else "failed")
            self.assertNotIn("private",str(row))
            self.assertFalse(row.get("success"))

    def test_boards_share_request_not_status_and_cache_does_not_reset_outage(self):
        value=dict(schema_version=1,boards=[dict(platform="douyin",ok=True,fetched_at=news.iso(self.now-1),
            items=[dict(url="https://www.douyin.com/hot/1",title="测试",rank=1)]),
            dict(platform="xiaohongshu",ok=False,error="限流")])
        response=FetchResult(200,"",json.dumps(value).encode(),None,None)
        with patch.object(social.collectors,"fetch",return_value=response) as fetch:
            self.assertTrue(ch.probe(self.m))
            self.assertFalse(ch.probe(self.m))
            self.assertEqual(fetch.call_count,1)
        row=self.get("douyin_hot")
        self.assertEqual(row["state"],"ok")
        self.assertEqual(self.get("xiaohongshu_hot")["state"],"limited")
        self.assertEqual(self.get("weibo_hot")["state"],"failed")
        self.assertEqual(self.get("douyin_hot",self.now+8000)["state"],"stale")
        with self.m.open(True) as db:db.execute("DELETE FROM limits")
        with patch.object(social.collectors,"fetch",side_effect=TimeoutError()):
            ch.probe(self.m)
        social.boards(self.m,None,social.BOARDS)
        current=self.get("douyin_hot")
        self.assertEqual((current["success"],current["state"]),(row["success"],"failed"))

    def test_heartbeat_is_independent_of_completed_receipts(self):
        self.assertEqual(self.get("worker")["state"],"setup")
        with patch.object(time,"time",return_value=self.now):self.m.worker(dict(action="claim"))
        row=self.get("worker",self.now+299)
        self.assertEqual(row["state"],"online")
        self.assertIsNone(row.get("success"))
        lost=self.get("worker",self.now+305)
        self.assertEqual((lost["state"],lost["trouble"]),("offline",self.now+300))
        with patch.object(time,"time",return_value=self.now+320):self.m.worker(dict(action="claim"))
        self.assertEqual(self.get("worker",self.now+321)["state"],"online")

    def test_owner_profile_rejects_url_unknown_driver_and_bad_format(self):
        for key,v in [("youtube","bad"),("facebook","not-a-number"),("custom","url"),
                      ("xiaohongshu","http://127.0.0.1/"),("weibo","")]:
            with self.assertRaises(ValueError):self.m.dispatch(dict(action="channel_save",platform=key,account=v))
        for key in ("worker","archive","http://127.0.0.1/"):
            with self.assertRaises(ValueError):self.m.dispatch(dict(action="channel_check",id=key))
        ident=self.m.dispatch(dict(action="channel_save",platform="youtube",account="UC"+"a"*22,label="示例"))["id"]
        self.m=Monitor(self.path,self.library)
        self.assertTrue(self.get(ident)["saved"])
        self.m.dispatch(dict(action="channel_check",id=ident))
        response=[("标题","https://youtube.com/watch?v=a",news.iso(self.now-1))],None,None
        with patch.dict(social.DRIVERS,{"youtube":lambda *args:response}):ch.probe(self.m)
        self.assertEqual(self.get(ident)["state"],"ok")
        self.m.dispatch(dict(action="channel_remove",id=ident))
        self.assertFalse(self.get(ident)["saved"])
        self.assertEqual(self.m.catalog()["watches"],[])

    def test_finance_projection_only_and_sanitized_error(self):
        with self.m.open():pass
        db=sqlite3.connect(self.path)
        try:
            db.execute("""CREATE TABLE sources(id,key,name,enabled,last_success_at,last_error,last_attempt_at,
                       last_item_count,next_fetch_at,failure_count)""")
            db.execute("INSERT INTO sources VALUES(1,'test','测试',1,NULL,'private',NULL,0,NULL,1)")
            db.commit()
            ch.financial(self.m,"test")
            self.assertEqual(self.get("wire:test")["state"],"running")
            ch.financial(self.m,"test",dict(status="error",error="private HTTP 429"))
            self.assertEqual(self.get("wire:test")["state"],"limited")
            self.assertNotIn("private",str(self.m.dispatch(dict(action="channels"))))
            self.assertEqual(db.execute("SELECT last_error FROM sources").fetchone()[0],"private")
            db.execute("UPDATE sources SET enabled=0")
            db.commit()
            self.assertEqual(self.get("wire:test")["state"],"paused")
        finally:
            db.close()


    def test_added_public_feed_is_scoped_to_new_queries(self):
        ident="nvidia-blog"
        with self.assertRaises(ValueError):
            self.m.dispatch(dict(action="channel_feed",id="https://localhost/"))
        self.m.dispatch(dict(action="channel_feed",id=ident))
        j=self.m.dispatch(dict(action="watch",q="芯片",minutes=60))
        self.assertIn(ident,news.sources(j["cfg"]))
        self.assertTrue(self.get(ident)["saved"])
        self.m.dispatch(dict(action="channel_remove",id=ident))
        new=self.m.dispatch(dict(action="query",q="测试"))
        self.assertNotIn(ident,news.sources(new["cfg"]))
        self.assertIn(ident,news.sources(self.m.catalog()["watches"][0]["cfg"]))

    def test_initial_probes_once_only_and_no_queries(self):
        with self.m.open(True) as db:
            ch.first_checks(db,self.now)
            ch.first_checks(db,self.now)
            queue=[r[0] for r in db.execute("SELECT id FROM channel_checks")]
            self.assertEqual(set(queue),{"google","bing","douyin_hot","weibo:",*news.FEEDS})
            self.assertFalse(db.execute("SELECT * FROM jobs").fetchall())
            db.execute("DELETE FROM channel_checks")
            for key in queue:ch.finish(db,key,self.now,"failed","测试")
            ch.first_checks(db,self.now+60)
            self.assertFalse(db.execute("SELECT * FROM channel_checks").fetchall())

    def test_cold_start_and_unreadable_catalog_are_not_success(self):
        path=self.path.parent.parent/"robot-monitor"/"monitor.db"
        self.assertEqual(self.get("robot:baidu-top")["state"],"idle")
        self.assertFalse(path.exists())
        path.parent.mkdir()
        path.write_bytes(b"unreadable store content"*50)
        self.assertEqual(self.get("robot:baidu-top")["state"],"unknown")
        self.assertEqual(self.get("robot")["state"],"failed")

    def test_live_channels_age_separately_from_selected_day_and_legacy_success(self):
        path=self.path.parent.parent/"robot-monitor"/"monitor.db"
        now=datetime.fromtimestamp(self.now,UTC)
        robot_monitor.initialize(path,now=now)
        with robot_monitor.connect(path,write=True) as db:
            db.executemany("""INSERT OR REPLACE INTO sources(key,name,channel,checked,last_ok,next_at,failures,error)
                VALUES(?,?,'hotlist',?,?,?,?,?)""",
                [(k,k,news.iso(self.now),news.iso(self.now-300),news.iso(self.now+600),int(bool(e)),e)
                 for k,e in (("baidu-top",None),("toutiao-top","HTTP 403 private"),("disabled","暂停"),
                             ("douyin_hot",None))])
            robot_opinion.initialize(db)
            day=now.astimezone(robot_opinion.ZONE).date()
            robot_opinion._save(db,robot_opinion.PLATFORMS[0],day,now,
                dict(state="live",evidence=[],posts=0,replies=0),None,False,today=day)
            robot_opinion._save(db,robot_opinion.PLATFORMS[0],day-timedelta(days=2),now,None,"HTTP 503",False,today=day)
            db.execute("REPLACE INTO meta VALUES('ros-forum',?)",(json.dumps(
                dict(head_checked=self.now,head_ok=self.now-3600,head_issue="HTTP 429",retry=self.now+3600)),))
        rows=ch.view(self.m,self.now)["items"]
        current={r["id"]:r for r in rows}
        self.assertEqual(len(rows),len(current))
        self.assertNotIn("robot:douyin_hot",current)
        self.assertEqual(current["robot:disabled"]["state"],"paused")
        self.assertEqual(current["robot:baidu-top"]["state"],"ok")
        self.assertEqual(current["robot:toutiao-top"]["state"],"restricted")
        self.assertNotIn("private",str(rows))
        self.assertEqual(current["discussion:hn"]["state"],"ok")
        self.assertEqual(current["discussion:ros-forum"]["state"],"limited")
        self.assertEqual(self.get("robot:baidu-top",self.now+2401)["state"],"stale")
        self.assertEqual(self.get("robot:baidu-top",self.now+1250)["state"],"ok")
        self.assertEqual(current["social:tiktok"]["state"],"auth")

    def test_youtube_channel_status_does_not_initiate_a_request(self):
        with patch.object(robot_youtube,"_key",return_value=None), patch.object(robot_youtube,"view") as fetch:
            self.assertEqual(self.get("youtube-official")["state"],"auth")
            fetch.assert_not_called()
        with patch.object(robot_youtube,"_key",return_value="placeholder"), patch.object(robot_youtube,"_request") as fetch:
            self.assertEqual(self.get("youtube-official")["state"],"idle")
            fetch.assert_not_called()

    def test_readonly_robot_metadata_no_urls(self):
        path=self.path.parent.parent/"robot-monitor"/"monitor.db"
        path.parent.mkdir()
        db=sqlite3.connect(path)
        try:
            db.execute("CREATE TABLE sources(key,name,channel,checked,last_ok,next_at,failures,error,url)")
            db.execute("INSERT INTO sources VALUES('dy','热榜','hot',?,NULL,NULL,1,'HTTP 429','private')",(news.iso(self.now),))
            db.commit()
            item=self.get("robot:dy")
            self.assertEqual(item["state"],"limited")
            self.assertNotIn("private",str(item))
        finally:
            db.close()
