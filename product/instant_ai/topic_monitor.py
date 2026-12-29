"""Single-owner query history, recurring watches and restartable collection."""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError

from . import topic_news as news, topic_douyin as dy
from . import topic_platforms as platforms, topic_channels as channels
from .blogger_library import BLOGGER_LIBRARY
from .paths import DATABASE_PATH
from .topic_news import DAY, digest, stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, version TEXT, cfg TEXT, start INTEGER, end INTEGER,
 created INTEGER, state TEXT, watch TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created);
CREATE INDEX IF NOT EXISTS jobs_by_watch ON jobs(watch,created);
CREATE TABLE IF NOT EXISTS watches(id TEXT PRIMARY KEY, cfg TEXT, minutes INTEGER, active INTEGER, due INTEGER);
CREATE TABLE IF NOT EXISTS groups(id TEXT PRIMARY KEY,name TEXT,authors TEXT);
CREATE TABLE IF NOT EXISTS results(job TEXT, key TEXT, state TEXT, note TEXT, done INTEGER, count INTEGER,
 full INTEGER, last_ok INTEGER, PRIMARY KEY(job,key));
CREATE TABLE IF NOT EXISTS cursors(id TEXT PRIMARY KEY,etag TEXT,modified TEXT,success INTEGER,full_from INTEGER);
CREATE TABLE IF NOT EXISTS limits(key TEXT PRIMARY KEY, due INTEGER, failures INTEGER);
CREATE TABLE IF NOT EXISTS headlines(id TEXT PRIMARY KEY, cursor TEXT, source TEXT, title TEXT,url TEXT,
 publisher TEXT, published INTEGER, seen INTEGER);
CREATE INDEX IF NOT EXISTS by_seen ON headlines(seen);
CREATE INDEX IF NOT EXISTS by_cursor ON headlines(cursor,published);
CREATE TABLE IF NOT EXISTS hits(job TEXT,article TEXT,PRIMARY KEY(job,article));
CREATE TABLE IF NOT EXISTS aggregates(job TEXT PRIMARY KEY, summary TEXT, comparable INTEGER);
CREATE TABLE IF NOT EXISTS observations(series TEXT,at INTEGER,value INTEGER,PRIMARY KEY(series,at));
"""
POLL = {"google": 300, "bing": 8, "bbc": 600, "guard": 600, "hn": 900}
LOG = logging.getLogger(__name__)


def configuration(p):
    cfg = news.plan(p)
    cfg["platforms"] = platforms.validate(p.get("platforms", {}))
    for k, default, options in [("mode", "news", ("news","both","dy")), ("lang","all",("all","zh","en")),
                                ("scope","all",("all","fixed","search","platform"))]:
        cfg[k] = p.get(k, default)
        if cfg[k] not in options:
            raise ValueError("查询范围无效")
    for k in ("region","target","horizon","group"):
        cfg[k] = str(p.get(k, "")).strip()[:80]
    cfg.update(authors=dy.author_list(p.get("authors", [])), days=int(p.get("days",1)),
               price=p.get("price") is True, replies=p.get("replies") is True,
               event=stamp(p["event"]) if p.get("event") and isinstance(p["event"],str) else int(p.get("event") or 0))
    cfg["group_version"] = digest(json.dumps(cfg["authors"], sort_keys=True))
    if cfg["mode"]!="dy" and cfg["scope"]=="platform" and not cfg["platforms"]:
        raise ValueError("请先在平台通道中选择至少一项")
    if cfg["mode"] != "news" and not cfg["authors"]:
        raise ValueError("请先选择博主或添加账号 ID")
    if cfg["days"] not in (0,1,7,30):
        raise ValueError("时间窗无效")
    return cfg


def uid():
    return uuid.uuid4().hex


class Monitor:
    def __init__(self, finance=DATABASE_PATH, library=BLOGGER_LIBRARY):
        self.finance, self.library = Path(finance), library
        self.path = self.finance.with_name("topic_monitor.db")
        self.blogger_path = self.finance.parent.parent / "blogger-agent" / "database" / "topic_douyin.db"
        self.initialized = False
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.on_news_ready = None

    @contextmanager
    def open(self, write=False):
        with self.lock:
            if not self.initialized:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.blogger_path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=6)
            db.row_factory = sqlite3.Row
            db.execute("ATTACH DATABASE ? AS dy", (str(self.blogger_path),))
            if not self.initialized:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA dy.journal_mode=WAL")
                db.executescript(SCHEMA + dy.SCHEMA + platforms.SCHEMA + channels.SCHEMA)
                self.initialized = True
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    def catalog(self):
        items = self.library.creators()["items"]
        with self.open() as db:
            groups = [dict(id=r["id"], name=r["name"], authors=json.loads(r["authors"]))
                      for r in db.execute("SELECT * FROM groups ORDER BY rowid DESC")]
            watches = [dict(dict(r), cfg=json.loads(r["cfg"])) for r in db.execute("SELECT * FROM watches ORDER BY rowid DESC")]
            history = [dict(id=r["id"], q=json.loads(r["cfg"])["q"], end=r["end"], watch=r["watch"], state=r["state"])
                       for r in db.execute("SELECT * FROM jobs ORDER BY created DESC,rowid DESC LIMIT 150")]
            return dict(platforms=platforms.TIPS, history=history, watches=watches, groups=groups, online=dy.online(db,int(time.time())),
                        authors=[dict(id=a["creator_id"], name=a["display_name"]) for a in items if str(a.get("platform","")).casefold()=="douyin"])

    @staticmethod
    def _job(db, key):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("查询不存在或已到期")
        return dict(dict(row), cfg=json.loads(row["cfg"]))

    @staticmethod
    def _queue(db, cfg, now, start, end, watch=""):
        if end > now or end <= start or end-start > DAY*30 or end-start < 60 or end < now-30*DAY:
            raise ValueError("截止点不得在未来，最多查询近 30 日内的窗口")
        if db.execute("SELECT count(*) FROM jobs WHERE state IN ('pending','running')").fetchone()[0] >= 12:
            raise ValueError("待采集任务较多，请稍后再试")
        key, data = uid(), json.dumps(cfg, sort_keys=True, ensure_ascii=False)
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,'pending',?)", (key, digest(data), data, start, end, now, watch))
        if cfg["mode"] != "dy":
            if cfg["scope"] == "all":
                db.execute("INSERT INTO results VALUES(?, 'archive','pending','等待读取已有新闻',0,0,0,NULL)", (key,))
            for channel,url in news.sources(cfg).items():
                cursor = digest(url)
                last = db.execute("SELECT success FROM cursors WHERE id=?", (cursor,)).fetchone()
                db.execute("INSERT INTO results VALUES(?,?,'pending','等待采集',0,0,0,?)",
                           (key,channel,last[0] if last else None))
                db.execute("""INSERT OR IGNORE INTO hits SELECT ?,id FROM headlines WHERE cursor=?
                              AND published>=? AND published<?""", (key,cursor,start,end))
        if cfg["mode"] != "news":
            dy.enqueue(db, Monitor._job(db,key), now)
        return key

    def _archive(self, key, start, end, now):
        if not self.finance.is_file():
            with self.open(True) as db:
                db.execute("DELETE FROM results WHERE job=? AND key='archive'", (key,))
            return
        conn = sqlite3.connect(self.finance.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)
        try:
            hits = conn.execute("""SELECT e.title,e.url,e.published_at,e.fetched_at,e.publisher_name FROM evidence e
                  JOIN sources s ON e.source_id=s.id WHERE s.enabled=1 AND e.published_at IS NOT NULL
                  ORDER BY e.published_at DESC LIMIT 6000""").fetchall()
        finally:
            conn.close()
        rows = []
        for title,url,date,fetched,publisher in hits:
            try:
                published = stamp(date)
                if max(start, now-3*DAY) <= published < end:
                    rows += news.project("archive", [news.Entry("",title,url,"",date,publisher=publisher)], stamp(fetched))
            except (TypeError,ValueError):
                continue
        with self.open(True) as db:
            self._save(db,key,"archive",rows)
            db.execute("""UPDATE results SET state='cached',note='已有新闻快照',count=?,last_ok=?
                       WHERE job=? AND key='archive'""",(len(rows),max((r["seen"] for r in rows),default=None),key))

    @staticmethod
    def _save(db,key,cursor,rows):
        values = [(digest(cursor+r["url"]+r["title"]+str(r["published"])), cursor,r["source"],r["title"],
                   r["url"],r["publisher"],r["published"],r["seen"]) for r in rows]
        db.executemany("INSERT OR IGNORE INTO headlines VALUES(?,?,?,?,?,?,?,?)", values)
        db.executemany("INSERT OR IGNORE INTO hits VALUES(?,?)", ((key,v[0]) for v in values))

    def watch_status(self, now):
        """One snapshot of saved schedules and their latest run. No discovery or collection."""
        watches = []
        with self.open() as db:
            online = dy.online(db, now)
            rows = db.execute("""SELECT w.*, j.id AS job, j.state, j.end, a.summary
                FROM watches w LEFT JOIN jobs j ON j.rowid=(
                    SELECT rowid FROM jobs WHERE watch=w.id ORDER BY created DESC,rowid DESC LIMIT 1)
                LEFT JOIN aggregates a ON a.job=j.id ORDER BY w.active DESC, w.rowid DESC""")
            for row in rows:
                cfg, job = json.loads(row["cfg"]), row["job"]
                item = dict(id=row["id"], q=cfg["q"], mode=cfg["mode"], scope=cfg["scope"],
                            price=cfg["price"], target=cfg["target"], active=bool(row["active"]),
                            platforms=list(cfg.get("platforms", {})) if cfg["mode"] != "dy" else [],
                            days=cfg["days"], minutes=row["minutes"], due=row["due"] if row["active"] else None,
                            job=job, state=row["state"], end=row["end"])
                if cfg["mode"] != "dy":
                    # Do not count a local archive read as a successful live request.
                    states = [r[0] for r in db.execute("""SELECT state FROM results
                              WHERE job=? AND key!='archive'""", (job,))]
                    boards = [r[0] for r in db.execute("SELECT state FROM platform_results WHERE job=?", (job,))]
                    total = len(states) + len(cfg.get("platforms", {}))
                    states.extend(boards)
                    item["news"] = dict(total=total, ok=states.count("ok"), cached=states.count("cached"),
                                        hits=json.loads(row["summary"]).get("total") if row["summary"] else None)
                if cfg["mode"] != "news":
                    # Local job completion only reflects local reads. Use the actual author scans.
                    scans = list(db.execute("""SELECT status,expires FROM dy.scans s
                               JOIN dy.requests r ON r.scan=s.id WHERE r.job=?""", (job,)))
                    item["dy"] = dict(total=len(cfg["authors"]), online=online,
                                      complete=sum(r["status"] == "complete" for r in scans),
                                      partial=sum(r["status"] == "partial" for r in scans),
                                      failed=sum(r["status"] == "failed" for r in scans),
                                      collecting=any(r["expires"] > now and r["status"] != "complete" for r in scans))
                watches.append(item)
        return dict(now=now, watches=watches)

    def dispatch(self, p):
        op, now = p.get("action"), int(time.time())
        if op in ("channels","channel_save","channel_remove","channel_check","channel_feed"):
            return channels.command(self,p,now)
        if op == "plan":
            return news.plan(p)
        if op == "watch_status":
            return self.watch_status(now)
        if op == "catalog":
            return self.catalog()
        if op == "view":
            return self.view(p["id"])
        with self.open(True) as db:
            if op == "query":
                cfg = configuration(p)
                if cfg["scope"]=="all" and cfg["mode"]!="dy":
                    cfg["feeds"]=[s[0] for s in db.execute("SELECT id FROM channel_profiles ORDER BY id") if s[0] in news.EXTRA]
                end = stamp(p["end"]) if p.get("end") else now-now%60
                start = end-cfg["days"]*DAY if cfg["days"] else stamp(p["start"])
                key = self._queue(db, cfg, now, start, end)
            elif op == "group":
                authors, name = dy.author_list(p["authors"]), str(p["name"]).strip()[:50]
                if not authors or not name:
                    raise ValueError("请填写组名并添加博主")
                key = p.get("id") or uid()
                if not re_group_id(key):
                    raise ValueError("分组编号无效")
                db.execute("REPLACE INTO groups VALUES(?,?,?)", (key,name,json.dumps(authors)))
                return dict(id=key)
            elif op == "remove_group":
                db.execute("DELETE FROM groups WHERE id=?", (p["id"],))
                return {"ok":True}
            elif op == "watch":
                cfg = configuration(p)
                if cfg["scope"]=="all" and cfg["mode"]!="dy":
                    cfg["feeds"]=[s[0] for s in db.execute("SELECT id FROM channel_profiles ORDER BY id") if s[0] in news.EXTRA]
                minutes = int(p.get("minutes",60))
                if minutes not in (15,30,60,180,360,720,1440) or not cfg["days"]:
                    raise ValueError("请选择滚动时间窗和监测频率")
                key = p.get("replace") or uid()
                if p.get("replace") and not db.execute("SELECT 1 FROM watches WHERE id=?", (key,)).fetchone():
                    raise ValueError("待替换监测不存在")
                db.execute("REPLACE INTO watches VALUES(?,?,?,1,?)", (key,json.dumps(cfg),minutes,now+minutes*60))
                end = now-now%60
                key = self._queue(db,cfg,now,end-cfg["days"]*DAY,end,key)
            elif op == "toggle":
                if type(p["active"]) is not bool:
                    raise ValueError("状态无效")
                db.execute("UPDATE watches SET active=?,due=? WHERE id=?", (p["active"],now,p["id"]))
                self.wake.set()
                return {"ok":True}
            elif op == "import":
                return dy.submit(db,p,now,owner=True)
            elif op == "correct":
                job = self._job(db,p["id"])
                if p["vote"] not in (dy.PRICE if job["cfg"]["price"] else dy.ORDINARY):
                    raise ValueError("观点无效")
                if not any(w["id"] == p["work"] for w in dy.summarize(db,job)["works"]):
                    raise ValueError("作品不属于本查询")
                db.execute("INSERT INTO dy.corrections VALUES(?,?,?,?)", (p["id"],p["work"],p["vote"],now))
                return {"ok":True}
            else:
                raise ValueError("操作无效")
        if cfg["mode"] != "dy" and cfg["scope"] == "all":
            try:
                self._archive(key,start if op=="query" else end-cfg["days"]*DAY,end,now)
            except sqlite3.Error:
                with self.open(True) as db:
                    db.execute("UPDATE results SET state='failed',note='新闻快照暂不可用' WHERE job=? AND key='archive'", (key,))
        self.wake.set()
        return self.view(key)

    def worker(self,p):
        now = int(time.time())
        with self.open(True) as db:
            if p["action"] == "claim":
                previous=db.execute("SELECT value FROM dy.state WHERE key='heartbeat'").fetchone()
                if previous and now-previous[0]>=300:
                    channels.finish(db,"worker",previous[0]+300,"offline","心跳超时")
                    db.execute("INSERT INTO channel_events VALUES('worker',?,'recovered','心跳恢复，等待作品回执')",(now,))
                    db.execute("UPDATE channel_health SET state='online',trouble=NULL,recovered=?,note='心跳已恢复' WHERE id='worker'",(now,))
                result=dy.claim(db,now)
                if result["job"]:
                    channels.start(db,"worker",now)
                return result
            if p["action"] == "submit":
                result=dy.submit(db,p,now)
                count=sum(s["ok"] for s in result["items"])
                status=result["status"]
                state="ok" if status=="complete" else "failed" if status=="failed" else "partial"
                note={"ok":"检查完整","failed":"采集端报告失败","partial":"本次检查未覆盖完整时段"}[state]
                channels.finish(db,"worker",now,state,f"{note} · {count} 件作品通过校验",count)
                return result
            raise ValueError("未知采集操作")

    def _fetch(self, job, channel, url):
        key, cursor, now = job["id"], digest(url), int(time.time())
        with self.open(True) as db:
            current = db.execute("SELECT * FROM cursors WHERE id=?", (cursor,)).fetchone()
            limit = db.execute("SELECT * FROM limits WHERE key=?", (channel,)).fetchone()
            if channel == "bing" and limit and 0 < limit["due"] - now <= 8:
                wait = limit["due"] - now
            else:
                wait = 0
            if limit and limit["due"] > now and not wait:
                db.execute("UPDATE results SET state=?,note=?,done=? WHERE job=? AND key=?",
                           ("cached" if current else "limited","限速或退避至 "+news.iso(limit["due"]),now,key,channel))
                return
            db.execute("REPLACE INTO limits VALUES(?,?,?)", (channel,now+wait+POLL.get(channel,600),limit["failures"] if limit else 0))
            channels.start(db,channel,now)
        try:
            if wait:
                time.sleep(wait)
            res, entries = news.fetch(channel,url,current["etag"] if current else None,current["modified"] if current else None)
            now = int(time.time())
            found = news.project(channel,entries,now)
            if res.status != 304 and not found:
                raise ValueError("未取得标题和链接")
            full_from = min((r["published"] for r in found), default=now) if len(found)==len(entries) else now
            if res.status == 304 and current:
                full_from = current["full_from"]
            rows = [r for r in found if (channel == "hn" and job["end"] >= now-180) or max(job["start"],now-3*DAY) <= r["published"] < job["end"]]
            full = full_from <= job["start"] and job["start"] >= now-3*DAY
            with self.open(True) as db:
                # Cache the whole permitted interval for later 304s and changed windows.
                cache = rows if channel=="hn" else [r for r in found if r["published"] >= now-3*DAY]
                self._save(db,key,cursor,cache)
                if not key:
                    db.execute("DELETE FROM hits WHERE job=''")
                channels.finish(db,channel,now,"ok",("机器人监测 · " if job.get("robot") else "连通检测 · " if not key else "")+
                                (f"HTTP {res.status} · 读取 {len(found)} 条" if res.status!=304 else "HTTP 304 · 未变化"),len(found))
                db.execute("""DELETE FROM hits WHERE job=? AND article IN
                            (SELECT id FROM headlines WHERE cursor=? AND source!='hn' AND (published<? OR published>=?))""",
                           (key,cursor,job["start"],job["end"]))
                db.execute("REPLACE INTO cursors VALUES(?,?,?,?,?)",(cursor,res.etag,res.last_modified,now,full_from))
                db.execute("UPDATE limits SET failures=0 WHERE key=?", (channel,))
                db.execute("""UPDATE results SET state='ok',note=?,done=?,count=?,full=?,last_ok=?
                            WHERE job=? AND key=?""", (f"HTTP {res.status} · 读取 {len(entries)} 条",now,len(rows),
                                                     int(full),now,key,channel))
        except Exception as exc:
            now=int(time.time())
            failures = (limit["failures"] if limit else 0)+1
            status = exc.code if isinstance(exc,HTTPError) else 0
            delay = min(21600,(3600 if status==429 else 300)*2**min(6,failures-1))
            note = (f"HTTP {status}" if status else "来源连接或格式异常") + " · 退避至 "+news.iso(now+delay)
            with self.open(True) as db:
                state,reason=channels.error_label(str(exc))
                channels.finish(db,channel,now,state,reason)
                db.execute("UPDATE limits SET failures=?,due=? WHERE key=?", (failures,now+delay,channel))
                db.execute("UPDATE results SET state='failed',note=?,done=? WHERE job=? AND key=?", (note,now,key,channel))

    def _read_library(self,job):
        for a in job["cfg"]["authors"]:
            for work in dy.library_works(self.library,a["id"],job["start"],job["end"]):
                with self.open(True) as db:
                    dy.submit(db,dict(author_id=a["id"],job_id=job["id"],works=[work]),int(time.time()),owner=True)

    def run_one(self):
        now = int(time.time())
        with self.open(True) as db:
            for watch in db.execute("SELECT * FROM watches WHERE active=1 AND due<=? ORDER BY due LIMIT 1",(now,)):
                end, cfg = now-now%60, json.loads(watch["cfg"])
                try:
                    self._queue(db,cfg,now,end-cfg["days"]*DAY,end,watch["id"])
                except ValueError:
                    break
                db.execute("UPDATE watches SET due=? WHERE id=?",(now+watch["minutes"]*60,watch["id"]))
            row = db.execute("SELECT id FROM jobs WHERE state='pending' ORDER BY created,rowid LIMIT 1").fetchone()
            if not row:
                return False
            job = self._job(db,row[0])
            db.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
            pending = {s[0] for s in db.execute("SELECT key FROM results WHERE job=? AND state='pending'",(job["id"],))}
        state = "done"
        try:
            if "archive" in pending:
                self._archive(job["id"],job["start"],job["end"],now)
            with ThreadPoolExecutor(max_workers=5) as pool:
                futures = [pool.submit(self._fetch,job,k,url) for k,url in news.sources(job["cfg"]).items() if k in pending]
                if job["cfg"]["mode"] != "dy":
                    chosen = job["cfg"].get("platforms",{})
                    board_keys = chosen.keys() & platforms.BOARDS.keys()
                    if board_keys:
                        futures.append(pool.submit(platforms.boards,self,job,board_keys))
                    futures.extend(pool.submit(platforms.collect,self,job,k,v) for k,v in chosen.items() if k not in board_keys)
                if job["cfg"]["mode"] != "news":
                    futures.append(pool.submit(self._read_library,job))
                for f in futures:
                    f.result()
        except Exception as exc:
            LOG.warning("topic collection failed: %s", type(exc).__name__)
            state = "failed"
        if state == "done" and job["cfg"]["mode"] != "dy":
            self._notify_news()
        with self.open(True) as db:
            db.execute("UPDATE jobs SET state=? WHERE id=?", (state,job["id"]))
        if state == "done" and job["cfg"]["mode"] != "dy":
            self._freeze(job["id"])
        return True

    @staticmethod
    def _series_key(job):
        return digest(json.dumps({k:v for k,v in job["cfg"].items() if k!="days"},sort_keys=True))

    def _freeze(self,key):
        """Keep numeric observations after headline expiry. Never archive article text or URLs."""
        job = self.view(key)
        summary = job["news"]
        counts = {k:v for k,v in summary.items() if k not in ("ranks","reports","hot","breakdown","previous")}
        comparable = summary["denominator"] is not None and all(s["state"]=="ok" or s["key"]=="archive" for s in job["sources"])
        with self.open(True) as db:
            db.execute("REPLACE INTO aggregates VALUES(?,?,?)",(key,json.dumps(counts),int(comparable)))
            if job["cfg"]["days"] == 1 and summary["total"] is not None:
                db.execute("REPLACE INTO observations VALUES(?,?,?)",(self._series_key(job),job["start"],summary["total"]))

    def cleanup(self, now):
        with self.open(True) as db:
            db.execute("DELETE FROM channel_events WHERE at<?",(now-7*DAY,))
            db.execute("""DELETE FROM channel_health WHERE finished<? AND id LIKE '%:%' AND id NOT LIKE 'wire:%'
                       AND id NOT IN (SELECT id FROM channel_profiles)""",(now-30*DAY,))
            db.execute("DELETE FROM social_cache WHERE checked<?",(now-3*DAY,))
            db.execute("DELETE FROM platform_items WHERE observed<? OR published<?",(now-3*DAY,now-3*DAY))
            db.execute("DELETE FROM platform_results WHERE checked<?",(now-7*DAY,))
            db.execute("DELETE FROM headlines WHERE published<?",(now-3*DAY,))
            db.execute("DELETE FROM jobs WHERE created<?", (now-30*DAY,))
            db.execute("DELETE FROM aggregates WHERE job NOT IN (SELECT id FROM jobs)")
            db.execute("DELETE FROM observations WHERE at<?",(now-31*DAY,))
            db.execute("DELETE FROM results WHERE job NOT IN (SELECT id FROM jobs)")
            db.execute("DELETE FROM hits WHERE job NOT IN (SELECT id FROM jobs) OR article NOT IN (SELECT id FROM headlines)")
            db.execute("DELETE FROM cursors WHERE success<?", (now-3*DAY,))
            db.execute("DELETE FROM dy.requests WHERE job NOT IN (SELECT id FROM jobs)")
            db.execute("DELETE FROM dy.scans WHERE id NOT IN (SELECT scan FROM dy.requests)")
            db.execute("DELETE FROM dy.corrections WHERE job NOT IN (SELECT id FROM jobs)")
            db.execute("DELETE FROM dy.works WHERE published<?",(now-60*DAY,))
            db.execute("DELETE FROM dy.snapshots WHERE work NOT IN (SELECT id FROM dy.works)")

    def _notify_news(self):
        if self.on_news_ready:
            try:
                self.on_news_ready(self.path)
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
                LOG.warning("robot projection deferred: %s", type(exc).__name__)

    def refresh_robot_news(self, now):
        """Share cursors, cache and throttling with manual and scheduled searches."""
        cfg = configuration({"q": "机器人", "scope": "search"})
        with self.open() as db:
            recent = dict(db.execute("SELECT id,success FROM cursors WHERE success>?", (now - 1800,)))
        general = news.sources(cfg)
        pending = {channel: url for channel, url in general.items() if digest(url) not in recent}
        # Use the idle check between broad searches for one specialist edition.
        # Leave a freshly completed manual search alone, and never double-poll the same channel.
        if "bing" not in pending and now - recent[digest(general["bing"])] >= 600:
            urls = news.ROBOT_SEARCH_URLS
            url = urls[(now // 1800) % len(urls)]
            if digest(url) not in recent:
                pending["bing"] = url
        for channel, url in pending.items():
            self._fetch(dict(id="", start=now-DAY, end=now, robot=True), channel, url)
        if pending:
            self._notify_news()

    def loop(self):
        last = 0
        next_robot = 0
        while True:
            try:
                now = int(time.time())
                if not last:
                    with self.open(True) as db:
                        channels.interrupted(db,now)
                        channels.first_checks(db,now)
                        db.execute("UPDATE jobs SET state='pending' WHERE state='running'")
                if now-last >= 900:
                    self.cleanup(now)
                    last = now
                worked=self.run_one()
                if channels.probe(self) or worked:
                    continue
                if now >= next_robot:
                    next_robot = now + 900
                    self.refresh_robot_news(now)
            except Exception as exc:
                LOG.warning("topic scheduler: %s", type(exc).__name__)
            self.wake.wait(30)
            self.wake.clear()

    def view(self,key):
        now = int(time.time())
        with self.open() as db:
            job = self._job(db,key)
            statuses = [dict(dict(r), name=news.CHANNELS[r["key"]])
                        for r in db.execute("SELECT * FROM results WHERE job=?",(key,))]
            rows = [dict(r) for r in db.execute("""SELECT h.* FROM hits x JOIN headlines h ON h.id=x.article
                   WHERE x.job=? AND h.published>=?""", (key,now-3*DAY))]
            job.update(platforms=platforms.view(db,job) if job["cfg"]["mode"]!="dy" else [],sources=statuses, online=dy.online(db,now), current=now,
                       news=news.summarize(job,rows,statuses) if job["cfg"]["mode"]!="dy" else None,
                       dy=dy.summarize(db,job) if job["cfg"]["mode"]!="news" else None)
            summary = job["news"]
            if summary is not None:
                frozen = db.execute("SELECT * FROM aggregates WHERE job=?",(key,)).fetchone()
                if frozen:
                    summary.update(json.loads(frozen["summary"]))
                    summary["expired"] = len(summary["reports"]) < (summary["total"] or 0)
                summary["previous"] = None
                if frozen and frozen["comparable"]:
                    previous = db.execute("""SELECT a.summary FROM jobs j JOIN aggregates a ON j.id=a.job
                        WHERE j.version=? AND j.end=? AND j.start=? AND a.comparable=1 ORDER BY created DESC LIMIT 1""",
                        (job["version"],job["start"],2*job["start"]-job["end"])).fetchone()
                    if previous:
                        summary["previous"] = json.loads(previous[0])["total"]
                if job["cfg"]["days"] in (7,30):
                    # Show prior 24-hour observations only on exact boundaries, never as present evidence.
                    old = dict(db.execute("SELECT at,value FROM observations WHERE series=? AND at>=? AND at<?",
                                          (self._series_key(job),job["start"],job["end"]-3*DAY)))
                    summary["history"] = [{"at":p["at"],"value":old.get(p["at"])} for p in summary["curve"]] if old else []
            return job


def re_group_id(value):
    return isinstance(value,str) and len(value)==32 and value.isalnum()


MONITOR = Monitor()
