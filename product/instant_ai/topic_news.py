"""Bounded public discovery and deterministic, versioned topic matching."""
from __future__ import annotations

import hashlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from . import collectors
from .collectors import Entry, Source
from .database import DEFAULT_SOURCES, _bing_news, _google_news
from .rules import ENTITY_KEYWORDS, EVENT_KEYWORDS, _matches, clean_text, normalized_url

BJ = timezone(timedelta(hours=8))
DAY = 86400
ALIASES = {**ENTITY_KEYWORDS, "芯片": ("chip", "chips", "semiconductor", "半导体", "半導体"),
           "机器人": ("robot", "robots", "robotics", "ロボット", "로봇"),
           "电动车": ("电动汽车", "electric vehicle", "electric vehicles", "EV"),
           "足球": ("soccer", "football", "サッカー"), "地震": ("earthquake", "quake", "지진"),
           "气候": ("climate", "気候"), "能源": ("energy", "エネルギー"),
           "航天": ("spaceflight", "航天器", "宇航"), "利率": ("interest rate", "interest rates"),
           "日本": ("Japan", "日本国"), "中国": ("China", "Chinese"), "美国": ("United States", "U.S."),
           "特斯拉": ("Tesla", "TSLA"), "比特币": ("bitcoin", "BTC"), "石油": ("crude oil", "原油")}
STAGES = {"论文": ("论文", "arxiv", "preprint", "research paper"),
          "演示": ("演示", "展示", "demo", "prototype", "原型"),
          "验证": ("验证", "试验", "测试", "trial", "verified", "validated", "testing"),
          "量产": ("量产", "mass production", "volume production")}
FIXED = {"bbc": "英国广播公司", "guard": "卫报"}
CHANNELS = {**FIXED, "google": "谷歌新闻", "bing": "必应新闻", "hn": "科技社区公开榜", "archive": "即时 AI 已有新闻"}
FEEDS = {"bbc": "https://feeds.bbci.co.uk/news/world/rss.xml",
         "guard": "https://www.theguardian.com/sitemaps/news.xml",
         "hn": "https://news.ycombinator.com/"}
for source in DEFAULT_SOURCES:
    if source["key"] in {"cnbc-top-news", "bloomberg-markets-public"}:
        FEEDS[source["key"]] = source["url"]
        CHANNELS[source["key"]] = source["config"]["publisher"]

# Only allow pre-reviewed public subscriptions from the shared source registry.
EXTRA = {s["key"]:s for s in DEFAULT_SOURCES if s["kind"]=="rss" and s["key"] in {
    "openai-news","nvidia-blog","google-company-news","apple-newsroom",
    "microsoft-company-news","eia-today-in-energy","federal-reserve-speeches"}}
CHANNELS.update({k:s["name"] for k,s in EXTRA.items()})


def stamp(value) -> int:
    dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        raise ValueError("时间须带时区")
    return int(dt.timestamp())


def iso(ts):
    return datetime.fromtimestamp(ts, BJ).isoformat()


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def terms(value):
    if isinstance(value, str):
        value = re.split(r"[,，、;；\n|]+", value)
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ValueError("请使用逗号分隔检索词")
    return list(dict.fromkeys(x.strip()[:120] for x in value if x.strip()))[:18]


def plan(data):
    q = unicodedata.normalize("NFKC", str(data.get("q") or "")).strip()
    if not q or len(q) > 120:
        raise ValueError("请输入 1 至 120 字题材")
    exclude = re.findall(r"(?:^|\s)-([^\s,，]+)", q)
    phrase = re.sub(r"(?:^|\s)-[^\s,，]+", " ", q).strip()
    include = re.findall(r'(?:^|\s)\+([^\s,，]+)', phrase)
    phrase = re.sub(r"(?:^|\s)\+[^\s,，]+", " ", phrase).strip()
    pieces = re.split(r"[,，、|;；]+|\s+(?:OR|或)\s+", phrase, flags=re.I)
    aliases = terms(pieces)
    if not aliases:
        raise ValueError("需提供主检索词")
    entities = []
    for entity, names in ALIASES.items():
        if any(_matches(phrase.casefold(), word) for word in (entity, *names)):
            entities.append(entity)
            if any(a.casefold() in {w.casefold() for w in (entity, *names)} for a in aliases):
                aliases.extend([entity, *names])
    # Keep constraints in compound queries. Each entity is a separate AND group.
    groups = []
    if "aliases" not in data and len(pieces) == 1:
        rest = phrase
        for entity in entities:
            names = list(dict.fromkeys([entity, *ALIASES[entity]]))
            for name in sorted(names, key=len, reverse=True):
                pattern = re.escape(name)
                if name.isascii():
                    pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
                if re.search(pattern, rest, re.I):
                    groups.append(names)
                    rest = re.sub(pattern, " ", rest, flags=re.I)
                    break
        if groups:
            aliases = groups.pop(0)
            rest = re.sub(r"最近|最新|目前|情况|怎么样|如何|有关|关于|消息|新闻|影响|进展|的|与|和|及|对|在|[？?]", " ", rest)
            include.extend(re.findall(r"[\w.-]{2,}", rest))
        elif " " in rest:
            words = rest.split()
            aliases = words[:1]
            include.extend(words[1:])
    if "groups" in data:
        groups = [terms(g) for g in data["groups"][:10] if terms(g)]
    aliases = terms(data.get("aliases", aliases))
    if not aliases:
        raise ValueError("至少保留一个主词或别名")
    return dict(q=q, entities=entities, aliases=aliases, groups=groups,
                include=terms(data.get("include", include)), exclude=terms(data.get("exclude", exclude)))


def match(text, cfg):
    value = unicodedata.normalize("NFKC", text).casefold()
    if any(_matches(value, word) for word in cfg["exclude"]):
        return ""
    matched = []
    for group in [cfg["aliases"], *cfg["groups"], *[[w] for w in cfg["include"]]]:
        word = next((w for w in group if _matches(value, w)), None)
        if not word:
            return ""
        matched.append(word)
    return " + ".join(matched)


def sources(cfg):
    query = " ".join(["(" + " OR ".join(t[:60] for t in part[:4]) + ")"
                      for part in [cfg["aliases"], *cfg["groups"]]] + cfg["include"])[:360]
    zh = bool(re.search("[一-龥]", cfg["q"]))
    # Bing's RSS endpoint accepts a plain language query. Use an English alias
    # when available to complement the Chinese Google edition.
    en = [next((x for x in g if x.isascii() and len(x)>2), g[0]) for g in [cfg["aliases"], *cfg["groups"]]]
    bing_query = " ".join(en + cfg["include"])[:160]
    urls = {**FEEDS, "google": _google_news(query + " when:7d", chinese=zh),
            "bing": _bing_news(bing_query, language="en-us" if bing_query.isascii() else "zh-cn")}
    urls.update({k:EXTRA[k]["url"] for k in cfg.get("feeds",[]) if k in EXTRA})
    scope = cfg["scope"]
    return {k: url for k, url in urls.items() if scope == "all" or
            (scope == "fixed" and k in FIXED) or (scope == "search" and k in ("google", "bing"))}


# Fixed public terms only. Each query shares the ordinary Bing cursor and rate limit.
ROBOT_SEARCH_URLS = tuple(_bing_news(term, language=locale) for term, locale in (
    ("具身智能", "zh-cn"), ("robotic arm", "en-us"), ("ロボット", "ja-jp"),
    ("灵巧手", "zh-cn"), ("humanoid robot", "en-us"), ("로봇", "ko-kr"),
    ("机器人 零部件", "zh-cn"), ("surgical robot", "en-us"), ("工业机器人", "zh-cn"),
))


class Headlines(HTMLParser):
    """HN's public HTML is a supplemental observation, never a dated story."""
    active = False
    url = ""

    def __init__(self):
        super().__init__()
        self.entries = []

    def handle_starttag(self, tag, attrs):
        if tag == "span" and dict(attrs).get("class") == "titleline":
            self.active = True
        elif tag == "a" and self.active:
            self.url = dict(attrs).get("href", "")
            self.active = False

    def handle_data(self, data):
        if self.url:
            self.entries.append(Entry("", data, self.url, "", None))
            self.url = ""


def fetch(key, url, etag, modified):
    response = collectors.fetch(Source(0, key, CHANNELS[key], "rss", url, 3, [], {}, etag, modified), timeout=12)
    if response.status == 304:
        return response, []
    if key == "guard":
        root = ET.fromstring(response.body)
        entries = [Entry("", item.findtext(".//{*}title", ""), item.findtext("{*}loc", ""), "",
                         item.findtext(".//{*}publication_date")) for item in root.findall("{*}url")[:1200]]
        if not entries:
            raise ValueError("无可读站点地图")
    elif key == "hn":
        parser = Headlines()
        parser.feed(response.body.decode("utf8"))
        entries = parser.entries
        if not entries:
            raise ValueError("公开榜单为空")
    else:
        entries = collectors.parse_feed(response.body, 180, infer_missing_dates=False)
    return response, entries


def project(key, entries, now):
    rows = []
    for entry in entries:
        try:
            url = entry.url
            if key == "bing" and urlsplit(url).hostname in {"www.bing.com", "bing.com"}:
                url = parse_qs(urlsplit(url).query).get("url", [""])[0]
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or len(url) > 3000:
                continue
            host = parts.hostname.removeprefix("www.")
            required = {"guard": "theguardian.com", "bbc": "bbc.", "cnbc-top-news": "cnbc.com",
                        "bloomberg-markets-public": "bloomberg.com"}.get(key)
            if required and not (host.startswith("bbc.") if key == "bbc" else host == required or host.endswith("." + required)):
                continue
            title = clean_text(entry.title)[:400]
            publisher = (entry.publisher or (host if key in ("bing", "google", "archive") else CHANNELS[key]))[:120]
            if key == "google":
                title = title.removesuffix(" - " + publisher)
            published = stamp(entry.published_at) if key != "hn" else now
            if title and published <= now:
                rows.append(dict(url=normalized_url(url), publisher=publisher, title=title, published=published,
                                 seen=now, source=key))
        except (TypeError, ValueError, OverflowError):
            continue
    return rows


def in_scope(row, cfg):
    if cfg["lang"] == "zh" and not re.search("[一-龥]", row["title"]):
        return False
    if cfg["lang"] == "en" and not re.search("[a-zA-Z]{3,}", row["title"]):
        return False
    return not cfg["region"] or cfg["region"].casefold() in row["title"].casefold()


def buckets(job, times, covered):
    n = 24 if job["end"] - job["start"] <= DAY else min(30, (job["end"] - job["start"] + DAY - 1) // DAY)
    width = (job["end"] - job["start"]) / n
    counts = Counter(int((ts - job["start"]) // width) for ts in times)
    return [dict(at=round(job["start"] + i * width), value=counts.get(i, 0 if covered else None)) for i in range(n)]


def tags(title):
    text = title.casefold()
    return [name for name, words in (*STAGES.items(), *EVENT_KEYWORDS)
            if any(_matches(text, w) for w in words)]


def event_signature(row, cfg):
    text = row["title"].casefold()
    names = [name for name, words in ALIASES.items() if any(_matches(text, w) for w in (name, *words))]
    action = next((name for name, words in (
        ("开通", ("开通", "通车", "开航", "首发列车", "开通运营", "inaugurates")),
        ("签署", ("签署", "签订", "signs", "signing")), ("批准", ("批准", "通过法案", "approves")),
        ("收购", ("收购", "acquires", "acquisition")), ("发布", ("发布", "launches", "unveils")),
        ("降息", ("降息", "cuts rates")), ("加息", ("加息", "raises rates")),
        ("上调", ("上调", "increases")), ("下调", ("下调", "reduces")),
        ("融资", ("融资", "raises funding")), ("量产", STAGES["量产"]))
        if any(_matches(text, w) for w in words)), "")
    # A project name or named object is stronger evidence than a generic query word.
    objects = re.findall(r"[\u4e00-\u9fff]{2,6}(?:高铁|铁路|航线|大桥|机场|工程|项目|法案|条约|协议|公司|集团|大会|联赛)", text)
    numbers = re.findall(r"\b[a-z]+-?\d+\w*|\d+(?:\.\d+)?%", text)
    if action and objects:
        return (action,tuple(o[-4:] if o.endswith(("高铁","铁路","航线","机场","大桥")) else o[-6:] for o in objects))
    if action and names and (len(names) > 1 or numbers):
        return (action,tuple(names),tuple(numbers))
    return ("title",re.sub(r"[\W_]+","",text))


def summarize(job, rows, statuses):
    cfg = job["cfg"]
    complete = all(any(s["key"] == k and s["full"] and s["state"] == "ok" for s in statuses) for k in FIXED)
    fixed, fixed_hits, articles, links, events = set(), set(), {}, {}, {}
    fixed_links = {}
    clusters = {}
    raw = 0
    supplements = []
    for row in sorted(rows, key=lambda r: r["published"]):
        if not in_scope(row, cfg) or (row["source"] != "hn" and not job["start"] <= row["published"] < job["end"]):
            continue
        basis = match(row["title"], cfg)
        if row["source"] == "hn":
            if basis:
                supplements.append(row)
            continue
        key = re.sub(r"[\W_]+", "", row["title"].casefold())
        if not key:
            continue
        if row["source"] in FIXED:
            fixed_key = fixed_links.setdefault(row["url"],key)
            fixed.add(fixed_key)
            if basis:
                fixed_hits.add(fixed_key)
        if not basis:
            continue
        raw += 1
        key = links.setdefault(row["url"], key)
        ref = {k: row[k] for k in ("publisher", "url", "seen", "source")}
        if key in articles:
            if ref not in articles[key]["refs"]:
                articles[key]["refs"].append(ref)
            continue
        signature = event_signature(row,cfg)
        eid, first = clusters.get(signature, ("",0))
        if not eid or row["published"]-first > 36*3600:
            eid = digest(str(signature)+str(row["published"]))
            clusters[signature] = (eid,row["published"])
        article = {**row, "basis": basis, "refs": [ref], "event": eid, "tags": tags(row["title"])}
        articles[key] = article
        event = events.setdefault(eid, dict(id=eid, title=row["title"], at=row["published"], count=0))
        event["count"] += 1
    counts = Counter(r["publisher"] for r in articles.values())
    stages = {s: [a["published"] for a in articles.values() if s in a["tags"]] for s in STAGES}
    available = bool(articles) or any(s["state"] == "ok" and s["key"] != "hn" for s in statuses)
    return dict(raw=raw, total=len(articles) if available else None, events=len(events) if available else None,
                publishers=len({r["publisher"] for a in articles.values() for r in a["refs"]}) if available else None,
                fixed=len(fixed_hits), denominator=len(fixed) if complete and fixed else None, observed=len(fixed),
                targeted=sum(any(r["source"] in ("bing", "google") for r in a["refs"]) for a in articles.values()),
                curve=buckets(job, [a["published"] for a in articles.values()], complete),
                new_events=buckets(job, [e["at"] for e in events.values()], complete),
                ranks=sorted(events.values(), key=lambda e: (-e["count"], -e["at"])),
                breakdown=counts.most_common(), reports=list(reversed(articles.values())), hot=supplements,
                stages=[dict(label=s, count=len(times), curve=buckets(job, times, complete)) for s, times in stages.items()])
