"""Independent social sources. No platform credential ever comes from the browser."""
from __future__ import annotations

import json
import os
import re
import stat
from html.parser import HTMLParser
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit, quote
from urllib.request import build_opener, HTTPRedirectHandler

from . import collectors, robot_youtube, topic_channels as channels
from .topic_news import clean_text, digest, iso, match, stamp

NAMES = {"youtube":"YouTube", "facebook":"Facebook", "xiaohongshu":"小红书", "kuaishou":"快手", "weibo":"微博"}
INTERVAL = {"youtube":900, "facebook":900, "xiaohongshu":1800, "kuaishou":1800, "weibo":600}
DOMAIN = {"youtube":"youtube.com","facebook":"facebook.com","xiaohongshu":"xiaohongshu.com",
          "kuaishou":"kuaishou.com","weibo":"weibo.com"}
TIPS = {"youtube":"填写频道 ID 读取官方订阅，留空需独立的搜索 API 密钥",
        "facebook":"填写数字主页 ID，需该主页的读取授权与服务器令牌",
        "xiaohongshu":"填写用户 ID，需本机已授权的小红书笔记订阅",
        "kuaishou":"填写主页 ID，需本机已授权的快手作品订阅",
        "weibo":"留空取公开热搜，填写用户 ID 需本机已授权的微博订阅"}
BOARDS = {"weibo_hot":"微博", "douyin_hot":"抖音", "xiaohongshu_hot":"小红书"}
SNAPSHOT = "https://solarhell.github.io/hot-search-crawler/latest.json"
SCHEMA = """
CREATE TABLE IF NOT EXISTS social_cache(key TEXT PRIMARY KEY, checked INTEGER, body TEXT);

CREATE TABLE IF NOT EXISTS platform_results(job TEXT,platform TEXT,state TEXT,note TEXT,checked INTEGER,
    PRIMARY KEY(job,platform));
CREATE TABLE IF NOT EXISTS platform_items(job TEXT,platform TEXT,item TEXT,title TEXT,url TEXT,published INTEGER,
    observed INTEGER,basis TEXT, PRIMARY KEY(job,platform,item));
CREATE TABLE IF NOT EXISTS platform_cursor(key TEXT PRIMARY KEY,success INTEGER,etag TEXT,modified TEXT);
"""


class Unavailable(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate(values):
    if not isinstance(values,dict):
        raise ValueError("渠道格式无效")
    for k,v in values.items():
        if k in BOARDS and v == "":
            continue
        if k not in NAMES or not isinstance(v,str) or not re.fullmatch(r"[\w-]{0,96}",v,re.ASCII):
            raise ValueError("请填写平台 ID，不要填写网址或凭据")
        if v and ((k=="facebook" and not v.isdigit()) or (k=="youtube" and not re.fullmatch(r"UC[\w-]{22}",v))):
            raise ValueError("请核对数字主页 ID 或 UC 开头的频道 ID")
    return values


def private_key(name):
    path = os.environ.get("INSTANT_AI_TOPIC_"+name+"_FILE")
    if path:
        try:
            file = Path(path)
            mode = file.stat().st_mode
            if stat.S_ISREG(mode) and not mode & 0o077 and file.stat().st_size <= 4096:
                return file.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            pass
    return ""


def rss(key,url,etag,modified):
    src = collectors.Source(0,key,NAMES[key],"rss",url,2,[],{},etag,modified)
    res = collectors.fetch(src,timeout=10)
    if res.status==304:
        return None,etag,modified
    rows = collectors.parse_feed(res.body,100,infer_missing_dates=False)
    if not rows:
        raise Unavailable("订阅没有可核验的作品链接")
    return [(r.title,r.url,r.published_at) for r in rows],res.etag,res.last_modified


def youtube(account,job,etag,modified):
    if account:
        return rss("youtube","https://www.youtube.com/feeds/videos.xml?channel_id="+account,etag,modified)
    key=private_key("YOUTUBE_KEY")
    if not robot_youtube.KEY_FORMAT.fullmatch(key):
        raise Unavailable(TIPS["youtube"])
    result=robot_youtube._request("search",{"part":"snippet","type":"video","q":job["cfg"]["q"],
                  "publishedAfter":iso(job["start"]),"publishedBefore":iso(job["end"]),"maxResults":25,"order":"date"},key)
    return [(v["snippet"]["title"],"https://www.youtube.com/watch?v="+v["id"]["videoId"],v["snippet"]["publishedAt"])
            for v in result["items"] if robot_youtube.VIDEO_ID.fullmatch(v["id"]["videoId"])],None,None


def facebook(account,job,etag,modified):
    token=private_key("FACEBOOK_TOKEN")
    if not token or not account:
        raise Unavailable(TIPS["facebook"])
    client=HTTPSConnection("graph.facebook.com",timeout=9)
    try:
        query=urlencode(dict(fields="message,permalink_url,created_time",limit=50,since=job["start"],until=job["end"]))
        client.request("GET","/v27.0/"+account+"/published_posts?"+query, headers={"Authorization":"Bearer "+token})
        res=client.getresponse()
        if res.status!=200:
            raise Unavailable("主页接口拒绝请求或配额受限 · HTTP "+str(res.status))
        payload=json.loads(res.read(512*1024))
        return [(p["message"][:300],p["permalink_url"],p["created_time"])
                for p in payload["data"] if p.get("message") and p.get("permalink_url")],None,None
    finally:
        client.close()


def local_feed(key,account,route):
    # Exact loopback route only. The owner configures and authorizes each source independently.
    if not account or os.environ.get("INSTANT_AI_TOPIC_"+key.upper()+"_RSSHUB")!="1":
        raise Unavailable(TIPS[key])
    url="http://127.0.0.1:1200/"+route
    with build_opener(NoRedirect()).open(url,timeout=12) as res:
        entries=collectors.parse_feed(res.read(2*1024*1024),100,infer_missing_dates=False)
    if not entries:
        raise Unavailable("未取得可核验的公开作品链接和标题")
    return [(e.title,e.url,e.published_at) for e in entries],None,None


def xiaohongshu(account,job,etag,modified):
    return local_feed("xiaohongshu",account,"xiaohongshu/user/"+account+"/notes")


def kuaishou(account,job,etag,modified):
    return local_feed("kuaishou",account,"kuaishou/profile/"+account)


class WeiboList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.topic=False
        self.rows=[]

    def handle_starttag(self,tag,attrs):
        if tag=="td":
            self.topic="td-02" in str(dict(attrs).get("class",""))
        if tag=="a" and self.topic:
            self.topic="title"

    def handle_data(self,data):
        if self.topic=="title" and data.strip():
            self.rows.append((data.strip(),"https://s.weibo.com/weibo?q="+quote(data.strip()),None))
            self.topic=False


def weibo(account,job,etag,modified):
    if account:
        return local_feed("weibo",account,"weibo/user/"+account)
    src=collectors.Source(0,"weibo","微博","html_links","https://s.weibo.com/top/summary",2,[],{})
    response=collectors.fetch(src,timeout=8)
    html=response.body.decode("utf8","replace")
    if "Sina Visitor System" in html:
        raise Unavailable("返回访客验证页，未取得榜位")
    parser=WeiboList()
    parser.feed(html)
    if not parser.rows:
        raise Unavailable("热搜榜位不可读")
    return parser.rows,None,None


DRIVERS={"youtube":youtube,"facebook":facebook,"xiaohongshu":xiaohongshu,"kuaishou":kuaishou,"weibo":weibo}


def collect(monitor,job,key,account):
    import time
    from urllib.error import HTTPError
    now=int(time.time())
    code=cache_key(key,account,job)
    key_id="platform:"+key
    ident=key+":"+account
    with monitor.open(True) as db:
        limit=db.execute("SELECT due,failures FROM limits WHERE key=?",(key_id,)).fetchone()
        cached=db.execute("SELECT * FROM social_cache WHERE key=?",(code,)).fetchone()
        cursor=db.execute("SELECT * FROM platform_cursor WHERE key=?",(code,)).fetchone()
        if limit and limit["due"]>now:
            if not job["id"]:
                return
            if cached:
                project(db,job,key,json.loads(cached["body"]),cached["checked"])
            db.execute("REPLACE INTO platform_results VALUES(?,?,?,?,?)",
                       (job["id"],key,"cached" if cached else "limited","限速或退避至 "+iso(limit["due"]),now))
            return
        channels.start(db,ident,now)
        db.execute("REPLACE INTO limits VALUES(?,?,?)",(key_id,now+INTERVAL[key],limit["failures"] if limit else 0))
    try:
        data,etag,modified=DRIVERS[key](account,job,cursor["etag"] if cursor else None,cursor["modified"] if cursor else None)
        now=int(time.time())
        with monitor.open(True) as db:
            valid,hits=project(db,job,key,data,now)
            if data is None and cached:
                project(db,job,key,json.loads(cached["body"]),cached["checked"])
            elif data is not None:
                db.execute("REPLACE INTO social_cache VALUES(?,?,?)",(code,now,json.dumps(data)))
            db.execute("REPLACE INTO platform_cursor VALUES(?,?,?,?)",(code,now,etag,modified))
            db.execute("UPDATE limits SET failures=0 WHERE key=?",(key_id,))
            note="订阅未变化 · HTTP 304" if data is None else f"读取 {valid} 条 · 本次新增命中 {hits} 条"
            channels.finish(db,ident,now,"ok",("检测成功 · 读取 "+str(valid)+" 条" if not job["id"] and data is not None else note),valid)
            if not job["id"]:
                db.execute("DELETE FROM platform_items WHERE job=''")
                return
            db.execute("REPLACE INTO platform_results VALUES(?,?,'ok',?,?)",(job["id"],key,note,now))
    except Exception as exc:
        note=str(exc) if isinstance(exc,Unavailable) else f"HTTP {exc.code} · 平台暂不可读" if isinstance(exc,HTTPError) else "接口未连接或数据格式异常"
        now=int(time.time())
        config=note==TIPS[key]
        failures=(limit["failures"] if limit else 0)+1
        with monitor.open(True) as db:
            db.execute("UPDATE limits SET failures=?,due=? WHERE key=?",
                       (failures,now if config else now+min(21600,INTERVAL[key]*2**min(4,failures-1)),key_id))
            channels.finish(db,ident,now,"setup" if config else "limited" if "429" in note else "failed",note)
            if not job["id"]:
                return
            db.execute("REPLACE INTO platform_results VALUES(?,?,'failed',?,?)",(job["id"],key,note,now))


def view(db, job):
    rows=[]
    for key,account in job["cfg"].get("platforms",{}).items():
        if key in BOARDS:
            rows.append(board_view(db,job,key))
            continue
        row=db.execute("SELECT * FROM platform_results WHERE job=? AND platform=?",(job["id"],key)).fetchone()
        last=db.execute("SELECT success FROM platform_cursor WHERE key=?",(cache_key(key,account,job),)).fetchone()
        items=[dict(i) for i in db.execute("SELECT * FROM platform_items WHERE job=? AND platform=?", (job["id"],key))]
        rows.append(dict(key=key,name=NAMES[key],account=account,last_ok=last[0] if last else None,
                         state=row["state"] if row else "pending",note=row["note"] if row else "等待平台采集",items=items))
    return rows

def cache_key(key,account,job):
    # API keyword searches and time-bounded page responses are query-specific.
    scoped = key=="facebook" or (key=="youtube" and not account)
    return digest(key+":"+account+(":"+job["version"]+str(job["start"])+str(job["end"]) if scoped else ""))


def project(db,job,key,data,now):
    rows=[]
    valid=0
    for title,url,published in data or []:
        parts=urlsplit(url)
        host=parts.hostname or ""
        if parts.scheme!="https" or parts.username or not (host==DOMAIN[key] or host.endswith("."+DOMAIN[key])):
            continue
        if not published and key!="weibo":
            continue
        at=stamp(published) if published else None
        valid+=1
        if not job["start"] <= (at or now) < job["end"] + (0 if at else 180):
            continue
        title=clean_text(title)[:350]
        basis=match(title,job["cfg"])
        if basis:
            rows.append((job["id"],key,digest(url),title,url,at,now,basis))
    if data and not valid:
        raise Unavailable("来源未提供有效时间或平台链接")
    db.executemany("INSERT OR IGNORE INTO platform_items VALUES(?,?,?,?,?,?,?,?)",rows)
    return valid,len(rows)


def _board_data(value,key,now):
    platform=key.removesuffix("_hot")
    board=next((b for b in value.get("boards",[]) if isinstance(b,dict) and b.get("platform")==platform),{})
    if "限流" in str(board.get("error","")) or "429" in str(board.get("error","")):
        raise Unavailable("上游报告限流 · 缺采")
    if board.get("ok") is not True:
        raise Unavailable("上游未提供本平台榜单")
    when=stamp(board["fetched_at"])
    if not 0<=now-when<=7200:
        raise Unavailable("快照超出两小时或时间异常")
    rows=[]
    for entry in board["items"][:100]:
        url=entry["url"]
        parts=urlsplit(url)
        host=parts.hostname or ""
        domain=platform+".com"
        if parts.scheme!="https" or parts.username or not (host==domain or host.endswith("."+domain)):
            continue
        title=clean_text(entry["title"])[:200]
        if title:
            rank=entry["rank"]
            if not str(rank).isascii() or not str(rank).isdecimal() or not 1 <= int(rank) <= 100:
                raise Unavailable("榜位异常 · 缺采")
            rows.append((title,url,int(rank)))
    if key == "douyin_hot" and len(rows) != len(board["items"]):
        raise Unavailable("抖音热榜含无效条目 · 缺采")
    if len({row[2] for row in rows}) != len(rows) or len({row[1] for row in rows}) != len(rows):
        raise Unavailable("重复榜位或链接 · 缺采")
    if not rows:
        raise Unavailable("没有可核验的榜位")
    return when,rows


def boards(monitor,job,keys):
    """One network request, independent board receipts, separate query-window checks."""
    import time
    now=int(time.time())
    with monitor.open(True) as db:
        cached=db.execute("SELECT * FROM social_cache WHERE key='hot_snapshot'").fetchone()
        limit=db.execute("SELECT due FROM limits WHERE key='hot_snapshot'").fetchone()
        request=not limit or limit[0]<=now
        if request:
            db.execute("REPLACE INTO limits VALUES('hot_snapshot',?,0)",(now+600,))
            for key in BOARDS:
                channels.start(db,key,now)
    value=json.loads(cached["body"]) if cached else {}
    state="cached"
    if request:
        try:
            res=collectors.fetch(collectors.Source(0,"hot_snapshot","公开榜单","rss",SNAPSHOT,2,[],{}),timeout=10)
            fresh=json.loads(res.body)
            if fresh.get("schema_version")!=1 or not isinstance(fresh.get("boards"),list):
                raise ValueError
            state,value="ok",fresh
        except Exception as exc:
            state,reason=channels.error_label(str(exc))
    now=int(time.time())
    with monitor.open(True) as db:
        if state=="ok":
            db.execute("REPLACE INTO social_cache VALUES('hot_snapshot',?,?)",(now,json.dumps(value)))
        for key in BOARDS:
            try:
                when,rows=_board_data(value,key,now)
                note=f"第三方快照 · {len(rows)} 个可核对榜位"
            except (ValueError,KeyError,TypeError,OverflowError,AttributeError,Unavailable) as exc:
                rows,when=[],0
                note=str(exc) if isinstance(exc,Unavailable) else "榜单格式或时间异常"
            if request:
                if state!="ok":
                    channels.finish(db,key,now,state,reason)
                elif rows:
                    channels.finish(db,key,now,"ok",note,len(rows),when)
                else:
                    channels.finish(db,key,now,"limited" if "限流" in note else "failed",note)
            if not job or key not in keys:
                continue
            status=state
            if rows and job["start"]<=when<job["end"]:
                hits=0
                for title,url,rank in rows:
                    basis=match(title,job["cfg"])
                    if basis:
                        hits+=1
                        db.execute("INSERT OR IGNORE INTO platform_items VALUES(?,?,?,?,?,NULL,?,?)",
                                   (job["id"],key,digest(url),f"第 {rank} 名 · {title}",url,when,basis))
                note+=f" · 命中 {hits} 条 · 观察 {iso(when)}"
                if state in ("failed","limited"):
                    note="连接异常，沿用旧"+note
            else:
                if rows:
                    note="榜单观察时间不在本次查询时段"
                status,when="failed",0
            db.execute("REPLACE INTO platform_results VALUES(?,?,?,?,?)",(job["id"],key,status,note,when))
    # The scheduled probe has no query-completion callback. Project after releasing the write lock.
    if request and job is None:
        monitor._notify_news()


def board_view(db,job,key):
    row=db.execute("SELECT * FROM platform_results WHERE job=? AND platform=?",(job["id"],key)).fetchone()
    items=[dict(i) for i in db.execute("SELECT * FROM platform_items WHERE job=? AND platform=?",(job["id"],key))]
    return dict(key=key,name=BOARDS[key]+"热榜",account="hot-search-crawler",last_ok=row["checked"] if row else None,
                state=row["state"] if row else "pending",note=row["note"] if row else "等待快照",items=items)
