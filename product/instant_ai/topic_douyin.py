"""Douyin data stays in the blogger domain. Scans are shared by exact window and author."""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections import Counter, defaultdict
from statistics import median
from urllib.parse import urlsplit

from .topic_news import DAY, buckets, digest, iso, match, stamp, tags

SCHEMA = """
CREATE TABLE IF NOT EXISTS dy.works(id TEXT PRIMARY KEY,author TEXT,published INTEGER,version INTEGER,body TEXT);
CREATE INDEX IF NOT EXISTS dy.by_time ON works(author,published);
CREATE TABLE IF NOT EXISTS dy.snapshots(work TEXT,at INTEGER,comments INTEGER,likes INTEGER,shares INTEGER,
  PRIMARY KEY(work,at));
CREATE TABLE IF NOT EXISTS dy.scans(id INTEGER PRIMARY KEY,author TEXT,start INTEGER,end INTEGER,status TEXT,
  checked_from INTEGER,checked_until INTEGER,error TEXT, cursor TEXT,lease TEXT,expires INTEGER,updated INTEGER,
  UNIQUE(author,start,end));
CREATE TABLE IF NOT EXISTS dy.requests(job TEXT,scan INTEGER,PRIMARY KEY(job,scan));
CREATE TABLE IF NOT EXISTS dy.corrections(job TEXT,work TEXT,vote TEXT,at INTEGER);
CREATE TABLE IF NOT EXISTS dy.state(key TEXT PRIMARY KEY,value INTEGER);
"""
ORDINARY = ("支持", "反对", "中立", "未明")
PRICE = ("看涨", "看跌", "震荡", "未明")
STATES = {"complete", "partial", "failed", "unchecked"}
ID = re.compile(r"[A-Za-z0-9_-]{1,160}")


def author_list(value):
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("一次可选 1 至 200 个账号")
    found = {}
    for a in value:
        key = str(a["id"]).strip()
        if not ID.fullmatch(key) or not str(a["name"]).strip():
            raise ValueError("请填写稳定账号 ID 和名称")
        found[key] = dict(id=key, name=str(a["name"]).strip()[:80])
    return list(found.values())


def enqueue(db, job, now):
    for author in job["cfg"]["authors"]:
        args = (author["id"], job["start"], job["end"])
        db.execute("""INSERT OR IGNORE INTO dy.scans(author,start,end,status,error,cursor,expires,updated)
                    VALUES(?,?,?,'unchecked','','',0,?)""", (*args, now))
        db.execute("""INSERT OR IGNORE INTO dy.requests SELECT ?,id FROM dy.scans
                    WHERE author=? AND start=? AND end=?""", (job["id"], *args))


def online(db, now):
    row = db.execute("SELECT value FROM dy.state WHERE key='heartbeat'").fetchone()
    return bool(row and now - row[0] < 300)


def claim(db, now):
    db.execute("REPLACE INTO dy.state VALUES('heartbeat',?)", (now,))
    row = db.execute("""SELECT s.*,j.id AS job_id,j.version,j.cfg FROM dy.scans s
        JOIN dy.requests r ON r.scan=s.id JOIN jobs j ON j.id=r.job
        WHERE s.status!='complete' AND s.expires<=? AND j.created>?
        ORDER BY s.updated,s.id LIMIT 1""", (now, now - DAY)).fetchone()
    if not row:
        return {"job": None}
    lease = secrets.token_hex(16)
    cfg = json.loads(row["cfg"])
    db.execute("UPDATE dy.scans SET lease=?,expires=?,updated=? WHERE id=?", (lease, now+240, now, row["id"]))
    return {"job": dict(job_id=row["job_id"], scan=row["id"], lease=lease, author_id=row["author"],
                        topic_id=row["version"], query_version=row["version"], group_version=cfg["group_version"],
                        cursor=row["cursor"], mode="incremental", window_start=iso(row["start"]), window_end=iso(row["end"]))}


def number(v):
    if v is not None and (type(v) is not int or not 0 <= v < 10**13):
        raise ValueError("互动计数须为空或非负整数")
    return v


def put_work(db, author, data, now):
    work_id = str(data["work_id"])
    if not ID.fullmatch(work_id) or data.get("platform", "douyin") != "douyin":
        raise ValueError("作品 ID 或平台不符")
    if data.get("author_id", author) != author:
        raise ValueError("作品作者不符")
    old = db.execute("SELECT * FROM dy.works WHERE id=?", (work_id,)).fetchone()
    if old and old["author"] != author:
        raise ValueError("作品归属冲突")
    version = int(data.get("version", 1))
    if not 1 <= version <= 10**15:
        raise ValueError("内容版本无效")
    removed = data.get("withdrawn") is True
    if removed:
        if not old:
            raise ValueError("找不到待撤回作品")
        body, published = {"withdrawn": True}, old["published"]
    else:
        url = str(data["url"])
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc not in ("www.douyin.com", "douyin.com", "v.douyin.com")
                or len(url) > 1024 or not re.fullmatch(r"/[A-Za-z0-9_/-]+", parsed.path)):
            raise ValueError("需要抖音公开作品链接")
        published, seen = stamp(data["published_at"]), stamp(data["collected_at"])
        if published > seen + 60 or seen > now + 300:
            raise ValueError("作品时间不符")
        comments = []
        for c in data.get("comments", [])[:500]:
            own = c.get("is_author") is True and c.get("author_id") == author
            at = stamp(c["published_at"]) if c.get("published_at") else None
            if at and at > now+300:
                raise ValueError("评论时间不符")
            comments.append(dict(own=own, text=str(c["text"])[:600], at=at,
                                 id=str(c.get("reply_id", ""))[:160]))
        body = dict(title=str(data.get("title", ""))[:400], text=str(data.get("text", ""))[:24000],
                    verified=data.get("text_status") in ("official", "verified"), comments=comments,
                    url=parsed._replace(query="", fragment="").geturl(), seen=seen)
    encoded = json.dumps(body, ensure_ascii=False)
    if old and version == old["version"]:
        prior = json.loads(old["body"])
        if dict(prior, seen=None) != dict(body, seen=None) or published != old["published"]:
            raise ValueError("同版本内容冲突，请递增版本")
    if not old or version > old["version"]:
        db.execute("REPLACE INTO dy.works VALUES(?,?,?,?,?)", (work_id, author, published, version, encoded))
        if removed:
            db.execute("DELETE FROM dy.snapshots WHERE work=?", (work_id,))
    if not removed and (not old or version >= old["version"]):
        for snap in data.get("snapshots", [])[:300]:
            at = stamp(snap["observed_at"])
            if not published <= at <= now+300:
                raise ValueError("快照时间不符")
            values = [number(snap.get(k)) for k in ("comments", "likes", "shares")]
            db.execute("""INSERT INTO dy.snapshots VALUES(?,?,?,?,?) ON CONFLICT(work,at) DO UPDATE SET
                comments=coalesce(excluded.comments,comments),likes=coalesce(excluded.likes,likes),
                shares=coalesce(excluded.shares,shares)""", (work_id, at, *values))
    return "updated" if not old or version > old["version"] else "duplicate" if version == old["version"] else "older"


def submit(db, payload, now, *, owner=False):
    job_id, author = payload["job_id"], payload["author_id"]
    row = db.execute("""SELECT s.* FROM dy.scans s JOIN dy.requests r ON s.id=r.scan
                        WHERE r.job=? AND s.author=?""", (job_id, author)).fetchone()
    if not row or (not owner and (not row["lease"] or payload.get("lease") != row["lease"])):
        raise ValueError("任务、账号或领取凭证不匹配")
    if not owner:
        db.execute("REPLACE INTO dy.state VALUES('heartbeat',?)", (now,))
    results = []
    if not isinstance(payload.get("works", []), list) or len(payload.get("works", [])) > 200:
        raise ValueError("每批最多 200 条作品")
    for index, work in enumerate(payload.get("works", [])):
        db.execute("SAVEPOINT work_batch")
        try:
            result = put_work(db, author, work, now)
            results.append(dict(index=index, ok=True, result=result))
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError, sqlite3.IntegrityError):
            db.execute("ROLLBACK TO work_batch")
            results.append(dict(index=index, ok=False, error="作品、版本、链接、作者或快照字段不符"))
        finally:
            db.execute("RELEASE work_batch")
    status = payload.get("status", "partial")
    if status not in STATES:
        raise ValueError("覆盖状态无效")
    start = stamp(payload["checked_from"]) if payload.get("checked_from") else None
    end = stamp(payload["checked_until"]) if payload.get("checked_until") else None
    if (start and end and start > end) or (end and end > now + 300):
        raise ValueError("检查区间无效")
    bad = any(not r["ok"] for r in results)
    if status == "complete" and (bad or not start or not end or start > row["start"] or end < row["end"]):
        status = "partial"
    # Import is evidence only. It cannot certify a live account scan.
    if not owner:
        db.execute("""UPDATE dy.scans SET status=?,checked_from=?,checked_until=?,error=?,cursor=?,
                      updated=?,expires=? WHERE id=?""",
                   (status, start, end, str(payload.get("error", ""))[:160],
                    row["cursor"] if bad else str(payload.get("next_cursor", ""))[:256], now,
                    now + (900 if status == "failed" else 180), row["id"]))
    return dict(items=results, status=row["status"] if owner else status)


def library_works(library, author, start, end):
    """Read the existing owner projection. Never trigger download or transcription."""
    result = library.creator_works(author)
    if not result:
        return
    for item in result["items"][:300]:
        try:
            date = stamp(item["published_at"])
            if not start <= date < end:
                continue
            info = library.work_detail(item["work_key"])
            if not info or info["platform"].casefold() != "douyin":
                continue
            original = info["video_text"]
            text = original["text"] or next((t["text"] for t in info["transcripts"]), "")
            comments = [dict(is_author=c.get("kind") in ("author_reply", "author_comment"),
                             author_id=author, published_at=c.get("published_at"), text=c.get("text", ""),
                             reply_id=c.get("comment_id", "")) for c in info["comments"][:500]]
            snap = info.get("comment_snapshot")
            snapshots = []
            if snap and snap.get("captured_at") and snap.get("expected_total"):
                snapshots.append(dict(observed_at=snap["captured_at"], comments=snap["expected_total"]))
            yield dict(work_id=info["source_work_id"], url=info["source_url"], title=info["title"],
                       text=text or info["description"], text_status="official" if original["official"] else "unconfirmed",
                       published_at=info["published_at"], collected_at=info["captured_at"], comments=comments,
                       version=info["transfer"]["source_revision"], snapshots=snapshots)
        except (KeyError, TypeError, ValueError):
            continue


def opinion(text, cfg):
    labels = PRICE if cfg["price"] else ORDINARY
    if not text or re.search(r"[?？]|据称|据报道|有人说|转述|网传|他认为|她认为|不确定|不看|不支持|不反对|未必", text):
        return labels[-1]
    if any(w and w.casefold() not in text.casefold() for w in [cfg["target"], cfg["horizon"]]):
        return labels[-1]
    if cfg["price"]:
        text = text.replace("看多", "看涨").replace("看空", "看跌")
    found = [label for label in labels[:-1] if re.search(r"(?:我|本人|个人)(?:认为|判断|预计|明确|仍然|依然)?[^。！\n]{0,32}" + label, text)]
    return found[0] if len(found) == 1 else labels[-1]


def delta(snaps, start, end):
    before = [s for s in snaps if start-3600 <= s["at"] <= start and s["comments"] is not None]
    after = [s for s in snaps if end-3600 <= s["at"] <= end and s["comments"] is not None]
    if not before or not after or before[-1]["at"] >= after[-1]["at"]:
        return None
    seq = [s["comments"] for s in snaps if before[-1]["at"] <= s["at"] <= after[-1]["at"]]
    if any(x is None or y is None or x > y for x,y in zip(seq,seq[1:])):
        return None
    return seq[-1] - seq[0]


def summarize(db, job):
    cfg, start, end = job["cfg"], job["start"], job["end"]
    scans = {s["author"]: dict(s) for s in db.execute(
        "SELECT s.* FROM dy.scans s JOIN dy.requests r ON r.scan=s.id WHERE r.job=?", (job["id"],))}
    fixes = {s["work"]: s["vote"] for s in db.execute("SELECT * FROM dy.corrections WHERE job=? ORDER BY rowid", (job["id"],))}
    answers, works, highlights, audience = [], [], defaultdict(set), Counter()
    labels = PRICE if cfg["price"] else ORDINARY
    for a in cfg["authors"]:
        aid = a["id"]
        scan = scans.get(aid, {})
        times, history, diffs = [], [], []
        count = cumulative = 0
        has_comments = False
        for row in db.execute("SELECT * FROM dy.works WHERE author=? AND published>=? AND published<? ORDER BY published",
                              (aid, start-DAY*30, end)):
            body = json.loads(row["body"])
            if body.get("withdrawn"):
                continue
            text = body["title"] + " " + body["text"]
            basis = match(text, cfg)
            replies = [c for c in body["comments"] if c["own"] and c["at"] and start <= c["at"] < end
                       and cfg["replies"] and match(c["text"], cfg)]
            published = row["published"]
            direct = bool(basis and start <= published < end)
            if not direct and not replies and not basis:
                continue
            snaps = [dict(s) for s in db.execute("SELECT * FROM dy.snapshots WHERE work=? AND at<=? ORDER BY at", (row["id"], end))]
            change = delta(snaps, start, end) if basis else None
            if change is not None:
                diffs.append(change)
            if not direct and not replies and change is None:
                continue
            if direct:
                count += 1
                times.append(published)
                history.append((published, opinion(body["text"], cfg) if body["verified"] else "未明", row["id"]))
            for reply in replies:
                times.append(reply["at"])
                history.append((reply["at"], opinion(reply["text"], cfg), row["id"]))
            if snaps and snaps[-1]["comments"] is not None:
                cumulative += snaps[-1]["comments"]
                has_comments = True
            for c in body["comments"]:
                if not c["own"] and c["at"] and start <= c["at"] < end:
                    v = opinion(c["text"], {**cfg, "price": False, "target": "", "horizon": ""})
                    audience[v] += 1
            if direct or replies:
                for tag in tags(text + " ".join(c["text"] for c in replies)):
                    highlights[tag].add(aid)
            pos = text.casefold().find((basis.split(" + ")[0] if basis else "").casefold())
            works.append(dict(id=row["id"], author=aid, title=body["title"], url=body["url"], published=published,
                              seen=body["seen"], version=row["version"], basis=basis or "本人回复", direct=direct,
                              excerpt=text[max(0,pos-40):max(0,pos)+150], verified=body["verified"], delta=change,
                              snapshot=snaps[-1] if snaps else None, replies=replies[:20],
                              comments=[c["text"] for c in body["comments"] if not c["own"]][:10]))
        history.sort()
        decisions = [dict(at=t, vote=fixes.get(w, v), id=w, manual=w in fixes) for t,v,w in history]
        vote = next((d["vote"] for d in reversed(decisions) if d["vote"] != "未明" or d["manual"]), "未明")
        first = min(times, default=None)
        event = cfg["event"]
        delay = min((t-event for t in times if t >= event), default=None) if event else None
        answers.append(dict(**a, status=scan.get("status","unchecked"), error=scan.get("error",""),
                            checked_from=scan.get("checked_from"), checked_until=scan.get("checked_until"),
                            first=first, delay=delay, early=bool(event and first and first < event),
                            count=count, vote=vote if first else None, history=decisions, delta=sum(diffs) if diffs else None,
                            comparable=len(diffs), cumulative=cumulative if has_comments else None))
    full = [a for a in answers if a["status"] == "complete"]
    voiced = [a for a in answers if a["first"]]
    covered = [a for a in full if a["first"]]
    diffs = [a["delta"] for a in answers if a["delta"] is not None]
    delays = [a["delay"] for a in voiced if a["delay"] is not None]
    return dict(authors=answers, works=works, complete=len(full), missing=len(answers)-len(full),
                responders=len(voiced), confirmed=len(covered), silent=len(full)-len(covered),
                total=sum(a["count"] for a in answers), delta=sum(diffs) if diffs else None,
                comparable=sum(a["comparable"] for a in answers),
                curve=buckets(job, [a["first"] for a in voiced], bool(full) and len(full) == len(answers)),
                votes={v: sum(a["vote"] == v for a in voiced) for v in labels},
                topics=sorted(((k,len(v)) for k,v in highlights.items()), key=lambda x:-x[1]),
                audience=audience, earliest=min(delays, default=None), median=median(delays) if delays else None,
                early=sum(a["early"] for a in answers))
