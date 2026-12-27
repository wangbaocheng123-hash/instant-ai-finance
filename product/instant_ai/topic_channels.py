"""Owner-visible collection health. Keep receipts separate from query matches."""
from __future__ import annotations

from contextlib import closing
import os
import sqlite3
import time

from . import topic_news as news
from .blogger_library import BloggerLibraryUnavailable, MODEL_MR_TRANSFER_CREATOR_ID

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel_health(
 id TEXT PRIMARY KEY, state TEXT, attempted INTEGER, finished INTEGER, success INTEGER,
 trouble INTEGER, failed INTEGER, recovered INTEGER, failures INTEGER DEFAULT 0, note TEXT,
 count INTEGER, observed INTEGER);
CREATE TABLE IF NOT EXISTS channel_events(id TEXT, at INTEGER, state TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS by_channel ON channel_events(id,at);
CREATE TABLE IF NOT EXISTS channel_profiles(id TEXT PRIMARY KEY, label TEXT);
CREATE TABLE IF NOT EXISTS channel_checks(id TEXT PRIMARY KEY, queued INTEGER);
"""


def start(db, key, now):
    db.execute("""INSERT INTO channel_health(id,state,attempted) VALUES(?,'running',?)
                ON CONFLICT(id) DO UPDATE SET state='running',attempted=excluded.attempted""",(key,now))


def finish(db, key, now, state, note, count=None, observed=None):
    previous = db.execute("SELECT * FROM channel_health WHERE id=?",(key,)).fetchone()
    old = dict(previous) if previous else {}
    ok = state == "ok"
    bad = state in ("failed","limited","partial","offline")
    recovered = ok and old.get("trouble")
    db.execute("""REPLACE INTO channel_health VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (key,state,old.get("attempted") or now,now,now if ok else old.get("success"),
                (old.get("trouble") or now) if bad else None, now if bad else old.get("failed"),
                now if recovered else old.get("recovered"), (old.get("failures",0)+1) if bad else 0,
                note,count,observed))
    db.execute("INSERT INTO channel_events VALUES(?,?,?,?)",
               (key,now,"recovered" if recovered else state,note))


def interrupted(db, now):
    for row in db.execute("SELECT id FROM channel_health WHERE state='running'").fetchall():
        finish(db,row[0],now,"failed","服务重启时传输未完成，等待下次检查")


def financial(monitor, key, result=None):
    # Observability must never change which financial feeds run or their outcome.
    try:
        now = int(time.time())
        with monitor.open(True) as db:
            channel = "wire:"+key
            if result is None:
                start(db,channel,now)
            elif result["status"]=="error":
                state, note = error_label(result.get("error",""))
                finish(db,channel,now,state,note)
            else:
                count = result["items"]
                note = "HTTP 304 · 未变化" if result["status"]=="not_modified" else f"读取 {count} 条"
                finish(db,channel,now,"ok",note,count)
    except (OSError,sqlite3.Error,ValueError,KeyError):
        return


def error_label(error):
    if "429" in error:
        return "limited","上游限流 · HTTP 429"
    if "timed out" in error.lower() or "Timeout" in error:
        return "failed","上游连接超时"
    for code in ("403","401","404","503","502","500"):
        if "HTTP" in error and code in error:
            return "failed","上游未返回可用数据 · HTTP "+code
    return "failed","连接或解析失败，保留上次成功记录"


def finance_rows(path, now):
    if not path.is_file():
        return []
    values=[]
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as conn:
            conn.row_factory=sqlite3.Row
            for r in conn.execute("""SELECT key,name,enabled,last_attempt_at,last_success_at,last_item_count,
                        failure_count,next_fetch_at,last_error FROM sources ORDER BY enabled DESC,id"""):
                state, note = ("ok","最近一轮读取成功") if r["last_success_at"] else ("idle","等待自动调度")
                if r["last_error"]:
                    state,note=error_label(r["last_error"])
                def ts(k):
                    return news.stamp(r[k]) if r[k] else None
                values.append(dict(id="wire:"+r["key"],name=r["name"],group="财经定时",state=state,note=note,
                                   paused=not r["enabled"],attempted=ts("last_attempt_at"),success=ts("last_success_at"),
                                   failures=r["failure_count"],due=ts("next_fetch_at"),
                                   count=r["last_item_count"] if state=="ok" else None))
    except (sqlite3.Error,ValueError,OSError):
        return [dict(id="finance",name="财经来源目录",group="财经定时",state="failed",note="暂时无法读取来源状态")]
    return values


def library_row(library,now):
    row=dict(id="library",name="抖音博主 · 资料库回传",group="博主",state="idle",note="尚无已接收的抖音作品")
    try:
        with library._connect() as conn:
            data=conn.execute("""SELECT max(received_at),max(completed_at),
                     min(CASE WHEN transport_status='accepted' THEN received_at END),
                     sum(CASE WHEN transport_status='accepted' THEN 1 ELSE 0 END)
                     FROM transfers WHERE creator_id<>? AND is_current=1 AND state='accepted'
                     AND lower(creator_platform)='douyin'""",(MODEL_MR_TRANSFER_CREATOR_ID,)).fetchone()
        received,done,pending,n=data
        if done:
            row.update(state="receipt",success=done,note="已收到完整作品。回执仅代表历史传输，不能判定采集端在线")
        if received:
            row.update(attempted=received)
        if pending:
            row.update(state="stale" if now-pending>=900 else "pending",
                       note=f"{n} 件已收到清单，尚未传完",waiting=pending)
    except BloggerLibraryUnavailable:
        row.update(state="setup",note="未连接既有博主资料库")
    return row


def worker_row(db,now):
    beat=db.execute("SELECT value FROM dy.state WHERE key='heartbeat'").fetchone()
    item=dict(id="worker",name="抖音博主 · 题材检查",group="博主",state="setup",
              note="尚未收到签名采集端心跳。需接入采集端并添加博主，历史作品仍可回查")
    if beat:
        item.update(heartbeat=beat[0],state="online",note="采集端在线，等待题材任务")
    if beat and now-beat[0]>=300:
        item.update(state="offline",trouble=beat[0]+300,note="连续 5 分钟未收到心跳，检查采集端和网络")
    return item


def platform_row(key, account, label):
    from . import topic_platforms as p
    name = p.NAMES[key]+(" · "+(label or account) if account else (" · 热搜直连" if key=="weibo" else " · 关键词" if key=="youtube" else " · 主页"))
    ready = ((key=="youtube" and (account or os.environ.get("INSTANT_AI_TOPIC_YOUTUBE_KEY_FILE"))) or
             (key=="facebook" and account and os.environ.get("INSTANT_AI_TOPIC_FACEBOOK_TOKEN_FILE")) or
             (key=="weibo" and not account) or
             (key in ("weibo","kuaishou","xiaohongshu") and account and
              os.environ.get("INSTANT_AI_TOPIC_"+key.upper()+"_RSSHUB")=="1"))
    return dict(id=key+":"+account,group="平台账号",name=name,state="idle" if ready else "setup",
                note=p.TIPS[key],probe=bool(ready and (account or key=="weibo")),platform=key,account=account)


def robot_rows(path):
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
            db.row_factory=sqlite3.Row
            items=[]
            for r in db.execute("""SELECT key,name,checked,last_ok,next_at,failures,error FROM sources
                      WHERE channel NOT IN ('instant-ai', 'topic') AND key NOT IN ('weibo_hot','douyin_hot','xiaohongshu_hot','efunds-159530') ORDER BY name"""):
                state,note=("ok","机器人监测最近采集成功") if r["last_ok"] else ("idle","等待采集")
                if r["error"]:
                    state,note=error_label(r["error"])
                    note+=" · 首次异常时间未记录"
                items.append(dict(id="robot:"+r["key"],name=r["name"],group="机器人",
                                  state=state,note=note,attempted=news.stamp(r["checked"]) if r["checked"] else None,
                                  due=news.stamp(r["next_at"]) if r["next_at"] else None,
                                  success=news.stamp(r["last_ok"]) if r["last_ok"] else None,failures=r["failures"]))
            return items
    except (sqlite3.Error,ValueError,OSError):
        return [dict(id="robot",name="机器人来源目录",group="机器人",state="failed",note="暂时无法读取来源状态")]


def view(monitor,now):
    from . import topic_platforms as p
    items=[dict(id=k,name=name,group="新闻检索",state="idle",note="按题材采集，可单独检测",probe=True)
           for k,name in news.CHANNELS.items() if k!="archive" and k not in news.EXTRA]
    items.extend(dict(id=k,name=n+"热榜",group="公开热榜",state="idle",note="第三方榜单，每 10 分钟检查",probe=True,platform=k)
                 for k,n in p.BOARDS.items())
    wires=finance_rows(monitor.finance,now)
    wires.extend(robot_rows(monitor.finance.parent.parent/"robot-monitor"/"monitor.db"))
    lib=library_row(monitor.library,now)
    with monitor.open() as db:
        health={r["id"]:dict(r) for r in db.execute("SELECT * FROM channel_health")}
        queue=dict(db.execute("SELECT id,queued FROM channel_checks"))
        limits=dict(db.execute("SELECT key,due FROM limits"))
        profiles=dict(db.execute("SELECT id,label FROM channel_profiles"))
        for k,s in news.EXTRA.items():
            if k in profiles or k in health:
                items.append(dict(id=k,name=s["name"],group="新闻检索",state="idle",note="随全部来源查询",
                                  probe=True,saved=k in profiles,feed=True))
        items.extend([worker_row(db,now),lib])
        ids=dict.fromkeys([k+":" for k in p.NAMES]+[k for k in (*profiles,*health) if k.partition(":")[0] in p.NAMES])
        for ident in ids:
            key,_,account=ident.partition(":")
            items.append(dict(platform_row(key,account,profiles.get(ident)),saved=ident in profiles))
        items.extend(wires)
        for item in items:
            key=item["id"]
            old=health.get(key)
            if old:
                offline=item["state"]=="offline"
                state,note=item["state"],item["note"]
                existing=item.get("success")
                item.update(old)
                if existing and not item.get("success"):
                    item["success"]=existing
                if offline:
                    item.update(state=state,note=note,trouble=item["heartbeat"]+300)
                if state=="setup" and not item.get("probe"):
                    item.update(state=state,note=note)
            if key in p.BOARDS:
                item["due"]=limits.get("hot_snapshot")
            elif item.get("probe"):
                item["available"]=limits.get("platform:"+item["platform"] if item.get("platform") else key)
            if key in queue:
                item.update(state="queued",waiting=queue[key],note="等待后台检测")
            elif item.get("paused"):
                item.update(state="paused",note="当前来源已停用")
            elif item["state"]=="running":
                if now-item["attempted"]>(240 if key=="worker" else 120):
                    item.update(state="stale",note="传输超时，尚未收到完成回执",waiting=item["attempted"])
                else:
                    item.update(note="等待传输结果")
            elif item.get("due") and now>item["due"]+600 and item["state"] in ("ok","idle"):
                item.update(state="stale",waiting=item["due"],note="超过预计调度时间 10 分钟，等待下一轮")
            if key in p.BOARDS and item.get("observed") and now-item["observed"]>7200 and item["state"]=="ok":
                item.update(state="stale",waiting=item["observed"]+7200,note="榜单观察时间已超过两小时")
            if key.startswith("wire:") and item.get("failures") and not item.get("trouble"):
                item["note"]+=" · 首次异常时间未记录"
        events=[dict(r) for r in db.execute("""SELECT id,at,state,note FROM channel_events
                 WHERE at>=? AND state!='ok' ORDER BY rowid DESC LIMIT 80""",(now-7*news.DAY,))]
    return dict(now=now,items=items,events=events,feeds={k:s["name"] for k,s in news.EXTRA.items()})


def command(monitor,p,now):
    from . import topic_platforms as platforms
    op=p["action"]
    ident=str(p.get("id",""))
    if op=="channels":
        return view(monitor,now)
    if op=="channel_check":
        row=next((v for v in view(monitor,now)["items"] if v["id"]==ident),None)
        if not row or not row.get("probe"):
            raise ValueError("此通道需先配置账号或由采集端发起")
        if row["state"] in ("running","queued"):
            raise ValueError("检测已在进行中")
        if (row.get("due") or row.get("available") or 0)>now:
            raise ValueError("尚在采集间隔或退避期，请等待允许检测时间")
    with monitor.open(True) as db:
        if op=="channel_feed":
            if ident not in news.EXTRA:
                raise ValueError("请选择目录内的公开新闻源")
            db.execute("REPLACE INTO channel_profiles VALUES(?,?)",(ident,news.CHANNELS[ident]))
        elif op=="channel_save":
            key,account,label=str(p.get("platform","")),str(p.get("account","")).strip(),str(p.get("label","")).strip()
            if not account or key not in platforms.NAMES or len(label)>40:
                raise ValueError("请选择平台并填写公开账号 ID")
            platforms.validate({key:account})
            ident=key+":"+account
            if not db.execute("SELECT 1 FROM channel_profiles WHERE id=?",(ident,)).fetchone() and db.execute(
                    "SELECT count(*) FROM channel_profiles").fetchone()[0]>=100:
                raise ValueError("最多保存 100 条账号线路")
            db.execute("REPLACE INTO channel_profiles VALUES(?,?)",(ident,label))
        elif op=="channel_remove":
            db.execute("DELETE FROM channel_profiles WHERE id=?",(ident,))
            db.execute("DELETE FROM channel_checks WHERE id=?",(ident,))
        elif op=="channel_check":
            db.execute("INSERT OR IGNORE INTO channel_checks VALUES(?,?)",(ident,now))
        else:
            raise ValueError("未知渠道操作")
    monitor.wake.set()
    return dict(ok=True,id=ident)


def first_checks(db,now):
    # One initial connectivity sample per built-in public source, never a watch.
    for key in ["douyin_hot","google","bing",*news.FEEDS,"weibo:"]:
        if not db.execute("SELECT 1 FROM channel_health WHERE id=?",(key,)).fetchone():
            db.execute("INSERT OR IGNORE INTO channel_checks VALUES(?,?)",(key,now))


def probe(monitor):
    from . import topic_platforms as platforms
    now=int(time.time())
    with monitor.open(True) as db:
        row=db.execute("SELECT id FROM channel_checks ORDER BY queued,rowid LIMIT 1").fetchone()
        if row:
            ident=row[0]
            db.execute("DELETE FROM channel_checks WHERE id=?",(ident,))
        else:
            limit=db.execute("SELECT due FROM limits WHERE key='hot_snapshot'").fetchone()
            if limit and limit[0]>now:
                return False
            ident="douyin_hot"
    if ident in platforms.BOARDS:
        platforms.boards(monitor,None,platforms.BOARDS)
        return True
    # Public test phrase is independent of query history and saved subscriptions.
    cfg=dict(news.plan({"q":"机器人"}),scope="all",feeds=[ident] if ident in news.EXTRA else [])
    key,_,account=ident.partition(":")
    if key in platforms.NAMES:
        job=dict(id="",cfg=cfg,start=now-news.DAY,end=now,version="check")
        platforms.collect(monitor,job,key,account)
    elif ident in news.CHANNELS and ident!="archive":
        monitor._fetch(dict(id="",start=now-news.DAY,end=now),ident,news.sources(cfg)[ident])
    return True
