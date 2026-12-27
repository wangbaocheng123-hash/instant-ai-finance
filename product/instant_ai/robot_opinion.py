"""Daily public discussion samples, separate from news and ranked snapshots."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from .robot_sources import robots_allowed
from .rules import clean_text

ZONE = ZoneInfo("Asia/Shanghai")
BACKFILL_DAYS = 30
QUERY_VERSION = "robot-public-v1"
PAGE_SIZE = 60
STACK_MAX_PAGES = 2
HN_MAX_PAGES = 6
HN_TERMS = ("robotics", "robot", "humanoid")
SOFTWARE_ONLY = re.compile(r"robots\.txt|robots? (?:exclusion protocol|files?\b.{0,48}\b(?:sites?|domains?|web|crawl))"
                           r"|googlebot|captcha|(?:web|ai) crawlers?|chatbots?", re.I)
PHYSICAL = re.compile(r"robotics|humanoid|industrial robot|具身|人形|机械臂|ロボット|로봇", re.I)


@dataclass(frozen=True)
class Platform:
    key: str
    title: str
    url: str
    endpoint: str
    scope: str


PLATFORMS = (
    Platform("hn", "Hacker News", "https://hn.algolia.com/api",
             "https://hn.algolia.com/api/v1/search_by_date",
             "公开索引中 robot、robotics、humanoid 命中的相关主帖和评论"),
    Platform("stack-robotics", "Robotics Stack Exchange", "https://robotics.stackexchange.com/",
             "https://api.stackexchange.com/2.3/posts", "机器人专业站的公开提问和回答"),
)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS opinion_days (
        source TEXT NOT NULL, day TEXT NOT NULL, version TEXT NOT NULL, checked TEXT NOT NULL,
        next_at TEXT NOT NULL, failures INTEGER NOT NULL DEFAULT 0, issue TEXT,
        observed TEXT, state TEXT, posts INTEGER, replies INTEGER, evidence TEXT,
        PRIMARY KEY(source,day,version))""")


def _allowed(platform, getter):
    try:
        return robots_allowed(platform.endpoint, getter=getter)
    except HTTPError as error:
        if platform.key == "stack-robotics" and error.code == 400:
            # This official API represents missing non-API paths with a 400
            # JSON response containing its internal 404 no_method error.
            with error:
                response = json.loads(error.read(2048))
            if response.get("error_id") == 404 and response.get("error_name") == "no_method":
                return True
        raise


def _page(platform, params, getter):
    host = urlsplit(platform.endpoint).hostname
    response = getter(host, platform.endpoint + "?" + urlencode(params))
    if response["status"] != 200:
        raise ValueError("平台未返回有效数据")
    result = json.loads(response["body"])
    if not isinstance(result, dict):
        raise ValueError("接口格式变化")
    return result


def _hn(platform, start, end, getter, relevant):
    entries = {}
    truncated = False
    for term in HN_TERMS:
        for page in range(HN_MAX_PAGES):
            result = _page(platform, {
                "query": term, "tags": "(story,comment)", "hitsPerPage": PAGE_SIZE, "page": page,
                "numericFilters": f"created_at_i>={start},created_at_i<{end}",
            }, getter)
            hits, pages = result["hits"], result["nbPages"]
            if (not isinstance(hits, list) or len(hits) > PAGE_SIZE or type(pages) is not int
                    or pages < 0 or (pages > page and not hits) or result.get("page", page) != page):
                raise ValueError("HN 搜索分页无法确认")
            for item in hits:
                identity = str(item["objectID"])
                tags, stamp = item["_tags"], item["created_at_i"]
                if not identity.isdecimal() or len(identity) > 14 or type(stamp) is not int:
                    raise ValueError("HN 条目标识或时间无效")
                if not start <= stamp < end:
                    continue
                reply = "comment" in tags
                if not reply and "story" not in tags:
                    continue
                title = clean_text(item.get("story_title" if reply else "title") or "")
                text = clean_text(item.get("comment_text") or "")[:3000] if reply else ""
                context = f"{title} {text}"
                if SOFTWARE_ONLY.search(context) and not PHYSICAL.search(context):
                    continue
                if not (relevant(title) or (text and relevant(text))):
                    continue
                entries[identity] = {
                    "url": f"https://news.ycombinator.com/item?id={identity}",
                    "title": title[:230] or ("与机器人相关的评论" if reply else "与机器人相关的帖子"),
                    "kind": "reply" if reply else "post", "stamp": stamp,
                }
            if page + 1 >= pages:
                # An index can cap its fetchable pagination despite reporting more hits.
                total = result.get("nbHits")
                if type(total) is int and total > max(1, pages) * PAGE_SIZE:
                    truncated = True
                break
        else:
            truncated = True
    return entries, truncated, False


def _stack(platform, start, end, getter):
    entries = {}
    truncated = backoff = False
    for page in range(1, STACK_MAX_PAGES + 1):
        result = _page(platform, {"site": "robotics", "page": page, "pagesize": PAGE_SIZE,
                                  "sort": "creation", "order": "asc", "fromdate": start, "todate": end - 1}, getter)
        rows, more = result["items"], result["has_more"]
        if (not isinstance(rows, list) or len(rows) > PAGE_SIZE or type(more) is not bool
                or (more and not rows)):
            raise ValueError("机器人问答分页无法确认")
        for item in rows:
            stamp, identity, kind = item["creation_date"], item["post_id"], item["post_type"]
            if (type(stamp) is not int or type(identity) is not int or identity <= 0
                    or kind not in {"question", "answer"}):
                raise ValueError("机器人问答条目格式变化")
            if not start <= stamp < end:
                continue
            post = kind == "question"
            entries[identity] = {
                "url": f"https://robotics.stackexchange.com/{'q' if post else 'a'}/{identity}",
                "title": f"{'公开提问' if post else '公开回答'} #{identity}", "stamp": stamp,
                "kind": "post" if post else "reply",
            }
        backoff = bool(result.get("backoff") or result.get("quota_remaining") == 0)
        if not more or backoff:
            truncated = more
            break
    else:
        truncated = True
    return entries, truncated, backoff


def collect(platform, day, now, getter, relevant):
    midnight = datetime.combine(day, time(), ZONE)
    start = int(midnight.timestamp())
    end = min(int((midnight + timedelta(days=1)).timestamp()), int(now.timestamp()))
    if end <= start:
        return None, "当日窗口尚未开始", False
    try:
        if not _allowed(platform, getter):
            return None, "来源规则未允许访问", True
        rows, truncated, backoff = (_hn(platform, start, end, getter, relevant) if platform.key == "hn"
                                    else _stack(platform, start, end, getter))
    except HTTPError as error:
        with error:
            return None, f"HTTP {error.code}", error.code in {403, 429}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None, "来源暂不可读或接口格式变化", False
    counts = Counter(row["kind"] for row in rows.values())
    evidence = sorted(rows.values(), key=lambda item: (item["kind"], -item["stamp"], item["url"]))
    status = "partial" if truncated else "live" if day == now.astimezone(ZONE).date() else "complete"
    return {"state": status,
            "posts": counts["post"] if not truncated or counts["post"] else None,
            "replies": counts["reply"] if not truncated or counts["reply"] else None,
            "evidence": evidence}, "分页或配额受限，只有部分样本" if truncated else None, backoff


def _planned(db, today, now):
    at = now.astimezone(UTC).isoformat(timespec="seconds")
    first = (today - timedelta(days=BACKFILL_DAYS)).isoformat()
    rows = {(row["source"], row["day"]): row for row in db.execute(
        "SELECT source,day,next_at,state FROM opinion_days WHERE day>=? AND version=?",
        (first, QUERY_VERSION))}
    candidates = [today - timedelta(days=offset) for offset in range(1, BACKFILL_DAYS + 1)]
    for platform in PLATFORMS:
        blocked = db.execute("SELECT value FROM meta WHERE key=?", (f"opinion-rate:{platform.key}",)).fetchone()
        if blocked and blocked[0] > at:
            continue
        yesterday = candidates[0]
        # Start with completed days, then the live count, then pace historical fills.
        for day in (yesterday, today, *candidates[1:]):
            row = rows.get((platform.key, day.isoformat()))
            if day == today and now.astimezone(ZONE).hour == 0:
                continue
            if row and day < yesterday and row["state"] == "complete":
                continue
            if not row or row["next_at"] <= at:
                yield platform, day
                break


def _save(db, platform, day, now, result, issue, backoff, *, today):
    at = now.astimezone(UTC).isoformat(timespec="seconds")
    key = (platform.key, day.isoformat(), QUERY_VERSION)
    prior = db.execute("SELECT * FROM opinion_days WHERE source=? AND day=? AND version=?", key).fetchone()
    failure = (prior["failures"] if prior else 0) + 1 if result is None else 0
    if failure:
        gap = timedelta(minutes=min(720, 15 * 2 ** min(failure, 6)))
    elif result["state"] == "partial":
        gap = timedelta(hours=4)
    else:
        gap = timedelta(hours=2) if day == today else timedelta(days=21)
    # Give the previous day one additional pass after index latency has settled.
    if result and result["state"] == "complete" and day == today - timedelta(days=1):
        if now.astimezone(ZONE).hour < 10:
            gap = timedelta(hours=6)
        elif prior and prior["state"] != "complete":
            gap = timedelta(hours=4)
    if backoff:
        delay = (now + timedelta(hours=12)).astimezone(UTC).isoformat(timespec="seconds")
        db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (f"opinion-rate:{platform.key}", delay))
    deadline = (now + gap).astimezone(UTC).isoformat(timespec="seconds")
    keep = prior and prior["observed"] and (not result or (prior["state"] == "complete" and result["state"] != "complete"))
    values = [None, None, None, None, None]
    if keep:
        values = [prior[k] for k in ("observed", "state", "posts", "replies", "evidence")]
    elif result:
        values = [at, result["state"], result["posts"], result["replies"], json.dumps(result["evidence"], ensure_ascii=False)]
    db.execute("INSERT OR REPLACE INTO opinion_days VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (*key, at, deadline, failure, issue, *values))


def update(connect, *, path, now, getter, relevant):
    today = now.astimezone(ZONE).date()
    with connect(path, write=True) as db:
        initialize(db)
        plan = list(_planned(db, today, now))
    if not plan:
        return

    def visit(job):
        platform, day = job
        return platform, day, collect(platform, day, now, getter, relevant)

    with ThreadPoolExecutor(max_workers=len(plan)) as executor:
        results = list(executor.map(visit, plan))
    with connect(path, write=True) as db:
        for platform, day, (data, issue, backoff) in results:
            _save(db, platform, day, now, data, issue, backoff, today=today)


def snapshot(db, start):
    rows = []
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='opinion_days' AND type='table'").fetchone()
    if exists:
        rows = [dict(row) for row in db.execute("""SELECT source,day,version,checked,issue,observed,state,posts,replies
                    FROM opinion_days WHERE day>=? AND version=? ORDER BY day,source""", (start, QUERY_VERSION))]
    return {"platforms": [{"key": p.key, "name": p.title, "url": p.url, "scope": p.scope} for p in PLATFORMS],
            "days": rows, "backfill_days": BACKFILL_DAYS}


def sources_for_day(db, day):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='opinion_days' AND type='table'").fetchone()
    if not exists:
        return []
    rows = []
    for row in db.execute("""SELECT source, state, observed, issue, posts, replies, evidence
                              FROM opinion_days WHERE day=? AND version=? ORDER BY source""", (day, QUERY_VERSION)):
        item = dict(row)
        evidence = json.loads(item.pop("evidence") or "[]")
        item["examples"] = ([p for p in evidence if p["kind"] == "post"][:10]
                            + [p for p in evidence if p["kind"] == "reply"][:10])
        rows.append(item)
    return rows
