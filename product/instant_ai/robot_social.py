"""Public robotics discussions, permitted account samples and external citations."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html import unescape
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from . import collectors, topic_platforms
from .robot_sources import parse_entries
from .rules import clean_text, normalized_url

ZONE = ZoneInfo("Asia/Shanghai")
NAMES = {"tiktok": "TikTok", "facebook": "Facebook", "x": "X", "instagram": "Instagram",
         "wechat_channels": "微信视频号"}
HOME = {"tiktok": "https://www.tiktok.com/", "facebook": "https://www.facebook.com/",
        "x": "https://x.com/", "instagram": "https://www.instagram.com/",
        "wechat_channels": "https://channels.weixin.qq.com/"}
DISCUSSIONS = {"github": "GitHub 机器人项目问题", "dev": "DEV 机器人开发者",
               "mastodon": "Mastodon 公开标签", "ur-forum": "优傲机器人 · 开发者论坛主帖",
               "zenn": "Zenn · 日本机器人开发者"}
DISCUSSION_LINKS = {
    "ur-forum": re.compile(r"https://forum\.universal-robots\.com/t/[^/?#\\\s]{1,300}/[1-9][0-9]{0,15}/?"),
    "zenn": re.compile(r"https://zenn\.dev/[a-zA-Z0-9_-]+/articles/[a-zA-Z0-9_-]+/?"),
}
LINKS = re.compile(r"""https://[a-zA-Z0-9.-]{1,80}/[^，。；！？<>\s"'\\]{1,1200}""")
PUBLIC_ID = r"[A-Za-z0-9_-]{5,180}"


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS social_posts (
        platform TEXT NOT NULL, identity TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
        day TEXT NOT NULL, published TEXT NOT NULL, seen TEXT NOT NULL, via TEXT NOT NULL, kind TEXT NOT NULL,
        PRIMARY KEY(platform,identity))""")
    db.execute("CREATE INDEX IF NOT EXISTS social_day ON social_posts(day,platform)")
    db.execute("""CREATE TABLE IF NOT EXISTS social_refs (
        platform TEXT NOT NULL, identity TEXT NOT NULL, url TEXT NOT NULL, citing_url TEXT NOT NULL,
        citing_title TEXT NOT NULL, day TEXT NOT NULL, seen TEXT NOT NULL, via TEXT NOT NULL,
        PRIMARY KEY(platform,identity,citing_url))""")
    db.execute("CREATE INDEX IF NOT EXISTS social_ref_day ON social_refs(day,platform)")


def canonical(url):
    """Accept post-specific links only. Never follow a redirect or save tracking/signing parameters."""
    if not isinstance(url, str) or len(url) > 1800 or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", parts.netloc.lower()):
        return None
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    if host in {"twitter.com", "mobile.twitter.com", "x.com"}:
        m = re.fullmatch(r"/(?:[\w]{1,15}|i/web)/status/([0-9]{6,22})(?:/(?:photo|video)/[0-9])?", path, re.ASCII)
        if m:
            return "x", m[1], "https://x.com/i/web/status/" + m[1]
    elif host == "tiktok.com":
        m = re.fullmatch(r"/@[A-Za-z0-9_.]{1,40}/(?:video|photo)/([0-9]{10,25})", path)
        if not m:
            m = re.fullmatch(r"/player/v1/([0-9]{10,25})", path)
        if m:
            return "tiktok", m[1], "https://www.tiktok.com" + path
    elif host == "instagram.com":
        m = re.fullmatch(r"/(?:p|reel|tv)/(" + PUBLIC_ID + ")", path)
        if m:
            return "instagram", m[1], "https://www.instagram.com" + path + "/"
    elif host in {"facebook.com", "m.facebook.com"}:
        m = re.fullmatch(r"/(?:[A-Za-z0-9_.-]+/(?:posts|videos)|reel)/(" + PUBLIC_ID + ")", path)
        if m:
            return "facebook", m[1], "https://www.facebook.com" + path
        query = parse_qs(parts.query)
        if path in {"/permalink.php", "/story.php"}:
            post, page = query.get("story_fbid", [""])[0], query.get("id", [""])[0]
            if re.fullmatch(PUBLIC_ID, post) and re.fullmatch(r"[0-9]{4,24}", page):
                return "facebook", post, f"https://www.facebook.com/permalink.php?story_fbid={post}&id={page}"
        if path == "/watch" and re.fullmatch(r"[0-9]{5,25}", query.get("v", [""])[0]):
            return "facebook", query["v"][0], "https://www.facebook.com/watch/?v=" + query["v"][0]
    elif host == "weixin.qq.com" and re.fullmatch(r"/sph/" + PUBLIC_ID, path):
        return "wechat_channels", path.split("/")[-1], "https://weixin.qq.com" + path
    return None


def references(text):
    if not isinstance(text, str):
        return []
    links = (canonical(v.rstrip(".,);]。")) for v in LINKS.findall(unescape(text[:150000])))
    return list(dict.fromkeys(link for link in links if link))[:12]


def feed_links(body):
    # Called only after successful parsing by robot_sources. Inspect item content,
    # not the publisher's profile or share buttons in the page header.
    if (not re.search(rb"(?:twitter|x|tiktok|instagram|facebook)\.com/|weixin\.qq\.com/sph/", body, re.I)
            or re.search(br"<!DOCTYPE|<!ENTITY", body, re.I)):
        return {}
    result = {}
    for node in ElementTree.fromstring(body).iter():
        if collectors._local_name(node.tag) not in {"entry", "item"}:
            continue
        # Atom XHTML entries can place the link on a nested anchor, outside the
        # content element's direct text. Ignore profiles and navigation outside the item.
        parts = []
        for field in node:
            if collectors._local_name(field.tag) not in {"content", "encoded", "description", "summary"}:
                continue
            parts.extend(field.itertext())
            parts.extend(e.get("href", "") for e in field.iter() if collectors._local_name(e.tag) == "a")
        text = " ".join(parts)
        links = references(text)
        if links:
            link = collectors._entry_link(node)
            if link:
                result[normalized_url(link)] = links
    return result


def save_references(db, links, page, title, day, seen, via):
    for key, ident, url in links:
        if url != page:
            db.execute("INSERT OR IGNORE INTO social_refs VALUES(?,?,?,?,?,?,?,?)",
                       (key, ident, url, page, title[:230], day, seen, via))


def _time(value, now):
    if not isinstance(value, str):
        raise ValueError("missing social date")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp > now + timedelta(minutes=5):
        raise ValueError("invalid social date")
    return stamp.astimezone(UTC).replace(microsecond=0)


def _discussion_rss(feed, body, now):
    entries = [e for e in parse_entries(feed, body)
               if e.published_at and DISCUSSION_LINKS[feed.platform].fullmatch(e.url)]
    if not entries:
        raise ValueError("no dated discussion links")
    links = feed_links(body)
    rows = []
    for entry in entries:
        stamp = datetime.fromisoformat(entry.published_at)
        if now - timedelta(days=30) <= stamp <= now + timedelta(minutes=5):
            rows.append((entry.url, entry.title[:230], stamp, links.get(entry.url, [])))
    return rows


def discussion(feed, body, now):
    """Repository issues exclude pull requests. Federated timelines overlap by permalink."""
    if feed.adapter == "discussion-rss":
        return _discussion_rss(feed, body, now)
    rows = json.loads(body)
    if not isinstance(rows, list) or len(rows) > (50 if feed.adapter == "dev" else 40):
        raise ValueError("unexpected discussion response")
    data = []
    invalid_dates = False
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid discussion entry")
        if feed.adapter == "issues":
            if "pull_request" in row:
                continue
            url = row["html_url"]
            if not re.fullmatch("https://github[.]com/" + re.escape(feed.scope) + r"/issues/[1-9][0-9]*", url, re.I):
                raise ValueError("unexpected issue repository")
            title, text, published = row["title"], row.get("body"), row.get("created_at")
        elif feed.adapter == "dev":
            url = row["url"]
            if not re.fullmatch(r"https://dev\.to/[\w-]+/[\w-]+", url) or "robotics" not in row["tag_list"]:
                continue
            title, text, published = row["title"], row.get("description"), row.get("published_at")
        else:
            if (row["visibility"] != "public" or row.get("sensitive") or row.get("reblog")
                    or not any(tag["name"].casefold() == feed.scope.casefold() for tag in row["tags"])):
                continue
            url = row["url"]
            if not url or not re.fullmatch(r"https://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/[^?#\s\\]{1,500}", url):
                continue
            text, published = row["content"], row.get("created_at")
            if feed.scope == "humanoid" and not re.search(r"robot|机器人|ロボット|로봇", clean_text(text), re.I):
                continue
            title = re.sub(r"https?://\S+", " ", clean_text(text))
        try:
            stamp = _time(published, now)
        except (ValueError, OverflowError):
            invalid_dates = True
            continue
        title = clean_text(title)[:230]
        if title and stamp >= now - timedelta(days=30):
            data.append((url, title, stamp, references(text)))
    if invalid_dates and not data:
        raise ValueError("no usable dated discussion entries")
    return data


def save_posts(db, key, via, rows, now):
    added = 0
    seen = now.astimezone(UTC).isoformat(timespec="seconds")
    for url, title, stamp, links in rows:
        day = stamp.astimezone(ZONE).date().isoformat()
        identity = canonical(url)[1] if key in NAMES else url
        if key == "ur-forum":
            # The title slug may change when a thread is renamed.
            identity = url.rstrip("/").rsplit("/", 1)[1]
        inserted = db.execute("INSERT OR IGNORE INTO social_posts VALUES(?,?,?,?,?,?,?,?,?)",
                              (key, identity, title, url, day, stamp.isoformat(), seen, via, "post")).rowcount
        added += inserted
        if links:
            if not inserted:
                url, title, day = db.execute("SELECT url,title,day FROM social_posts WHERE platform=? AND identity=?",
                                             (key, identity)).fetchone()
            save_references(db, links, url, title, day, seen, via)
    return added


def project_topics(db, topics, now, relevant):
    """Share already authorized topic samples without transferring job IDs or query strings."""
    cutoff = int((now - timedelta(days=30)).timestamp())
    cursor = db.execute("SELECT value FROM meta WHERE key='social-topic-cursor'").fetchone()
    since = max(cutoff, int(cursor[0]) if cursor else 0)
    latest = since
    for row in topics.execute("""SELECT DISTINCT platform,title,url,published,observed FROM platform_items
           WHERE platform IN ('facebook','x','instagram','tiktok','wechat_channels')
           AND published>=? AND observed>=? AND observed<=? ORDER BY observed""", (cutoff, since, int(now.timestamp()))):
        latest = max(latest, row["observed"])
        post = canonical(row["url"])
        if (post and post[0] == row["platform"] and row["published"] <= now.timestamp()
                and relevant(row["title"])):
            stamp = datetime.fromtimestamp(row["published"], UTC)
            save_posts(db, post[0], "题材授权采集", [(post[2], clean_text(row["title"])[:350], stamp, [])], now)
    if latest > since:
        db.execute("INSERT OR REPLACE INTO meta VALUES('social-topic-cursor',?)", (str(latest),))


def _account_api(key, now):
    # Only explicitly configured, owner-authorized accounts. No X usage-based calls.
    if key == "facebook":
        page = os.environ["INSTANT_AI_ROBOT_FACEBOOK_PAGE"]
        if not re.fullmatch(r"[0-9]{4,24}", page):
            raise ValueError("invalid page")
        stamp = int(now.timestamp())
        rows, _, _ = topic_platforms.facebook(page, {"start": stamp - 30*86400, "end": stamp}, None, None)
        return [dict(title=t, url=u, published=p) for t, u, p in rows]
    token = topic_platforms.private_key(key.upper() + "_TOKEN")
    if not token:
        raise ValueError("missing token")
    if key == "tiktok":
        host, method = "open.tiktokapis.com", "POST"
        path = "/v2/video/list/?fields=id,title,video_description,share_url,create_time"
        body = b'{"max_count":20}'
    elif key == "instagram":
        host, method = "graph.instagram.com", "GET"
        path = "/v27.0/me/media?fields=id,caption,permalink,timestamp&limit=50"
        body = None
    else:
        raise ValueError("no account API")
    client = HTTPSConnection(host, timeout=9)
    try:
        client.request(method, path, body=body, headers={"Authorization": "Bearer " + token,
                                                        "Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("account response unavailable")
        raw = response.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("response too large")
        obj = json.loads(raw)
        if key == "instagram":
            return [dict(title=p.get("caption"), url=p["permalink"], published=p["timestamp"]) for p in obj["data"]]
        if obj.get("error", {}).get("code") != "ok":
            raise ValueError("video list unavailable")
        return [dict(title=p.get("title") or p.get("video_description"), url=p["share_url"],
                     published=datetime.fromtimestamp(p["create_time"], UTC).isoformat())
                for p in obj["data"]["videos"]]
    finally:
        client.close()


def _export(path, key, now):
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid file")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_mode & 0o077)
                or info.st_size > 1024 * 1024):
            raise ValueError("invalid permissions or size")
        packet = json.loads(stream.read(1024 * 1024))
    if (set(packet) != {"platform", "collected_at", "items"} or packet["platform"] != key or
            _time(packet["collected_at"], now) < now - timedelta(days=2)):
        raise ValueError("export outdated or invalid")
    for item in packet["items"]:
        if _time(item["published"], now) > _time(packet["collected_at"], now):
            raise ValueError("post after export")
    return packet["items"]


def authorized(base, key, now, relevant):
    """One read-only export per platform or a bounded page of official results."""
    path = base / "authorized" / (key + ".json")
    if path.exists():
        raw, via = _export(path, key, now), "授权提供"
    elif ((key in {"instagram", "tiktok"} and os.environ.get(f"INSTANT_AI_TOPIC_{key.upper()}_TOKEN_FILE"))
          or (key == "facebook" and os.environ.get("INSTANT_AI_ROBOT_FACEBOOK_PAGE"))):
        raw, via = _account_api(key, now), "授权账号"
    else:
        return None
    if not isinstance(raw, list) or not 1 <= len(raw) <= 500:
        raise ValueError("no verifiable items")
    items = []
    valid = 0
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"url", "title", "published"}:
            raise ValueError("invalid social metadata")
        link = canonical(item["url"])
        if not link or link[0] != key:
            raise ValueError("invalid social post URL")
        stamp = _time(item["published"], now)
        if stamp < now - timedelta(days=30):
            continue
        title = clean_text(item["title"])[:350]
        if not title:
            continue
        valid += 1
        if relevant(title):
            items.append((link[2], title, stamp, []))
    if not valid:
        raise ValueError("no dated public titles")
    return via, items


def update_accounts(connect, path, root, now, relevant):
    base = path.parent if path else root
    for key in NAMES:
        with connect(path) as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", ("social:" + key,)).fetchone()
            state = json.loads(row[0]) if row else {}
        if state.get("next", 0) > now.timestamp():
            continue
        try:
            result = authorized(base, key, now, relevant)
            if result is None and not state:
                continue
            state["status"] = result[0] if result else "未配置"
        except (OSError, HTTPException, ValueError, KeyError, AttributeError, OverflowError, TypeError,
                topic_platforms.Unavailable):
            result = None
            state["status"] = "授权、数据或访问异常"
        state.update(checked=now.isoformat(timespec="seconds"), next=int(now.timestamp()) + 3600)
        with connect(path, write=True) as db:
            if result:
                save_posts(db, key, result[0], result[1], now)
                state["last_ok"] = state["checked"]
            db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", ("social:" + key, json.dumps(state)))


def coverage(db):
    counts, direct = {}, {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='social_refs'").fetchone():
        counts = dict(db.execute("SELECT platform,COUNT(DISTINCT identity) FROM social_refs GROUP BY platform"))
        direct = dict(db.execute("SELECT platform,COUNT(*) FROM social_posts GROUP BY platform"))
    result = []
    for key, name in NAMES.items():
        row = db.execute("SELECT value FROM meta WHERE key=?", ("social:" + key,)).fetchone()
        state = json.loads(row[0]) if row else {}
        status = state.get("status", "未配置授权样本")
        reason = f"{status}。" if row or not direct.get(key) else ""
        if direct.get(key):
            reason += f"授权样本累计 {direct[key]} 条。"
        if counts.get(key):
            reason += f"另有 {counts[key]} 条公开引用链接，未计入原帖数。"
        else:
            reason += "暂无可核验的公开引用链接。"
        result.append(dict(key=key, name=name, url=HOME[key], reason=reason, status=status,
                           checked=state.get("checked"), last_ok=state.get("last_ok"), next_at=state.get("next")))
    return result


def evidence(db, day):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='social_posts'").fetchone():
        return [], [], []
    # Keep busy channels from displacing every example from smaller communities.
    posts = [dict(r) for r in db.execute("""WITH samples AS (
            SELECT platform,title,url,published,via,identity,
                   ROW_NUMBER() OVER (PARTITION BY platform ORDER BY published DESC,identity) AS position
            FROM social_posts WHERE day=?
        ) SELECT platform,title,url,published,via FROM samples
        ORDER BY position,published DESC,platform LIMIT 80""", (day,))]
    counts = [{"name": DISCUSSIONS.get(key) or NAMES[key], "total": count}
              for key, count in db.execute("""SELECT platform,COUNT(*) FROM social_posts
                  WHERE day=? GROUP BY platform ORDER BY COUNT(*) DESC,platform""", (day,))]
    for item in posts:
        key = item.pop("platform")
        item["name"] = DISCUSSIONS.get(key) or NAMES[key] + " · " + item["via"]
    refs = [dict(r) for r in db.execute("""SELECT platform, url, citing_url, citing_title FROM social_refs
        WHERE day=? ORDER BY platform,identity,citing_url LIMIT 50""", (day,))]
    for ref in refs:
        ref["name"] = NAMES[ref.pop("platform")]
    return posts, refs, counts


def diagnostics(db):
    if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='social_refs'").fetchone():
        return {}
    return {
        "samples": dict(db.execute("SELECT platform,COUNT(*) FROM social_posts GROUP BY platform")),
        "citations": dict(db.execute("SELECT platform,COUNT(DISTINCT identity) FROM social_refs GROUP BY platform")),
        "access": {r[0].split(":")[1]: json.loads(r[1])["status"]
                   for r in db.execute("SELECT key,value FROM meta WHERE key LIKE 'social:%'")},
    }
