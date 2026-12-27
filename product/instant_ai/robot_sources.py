"""Reviewed robots-monitor publishers and data adapters using the existing feed reader."""
from __future__ import annotations

import json
import math
import re
from html.parser import HTMLParser
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

from .collectors import Entry, parse_feed
from .official_monitor import _fetch_official_channel
from .rules import clean_text


@dataclass(frozen=True)
class Feed:
    key: str
    name: str
    url: str
    channel: str
    cohort: str
    language: str
    region: str
    minutes: int
    adapter: str = "rss"
    platform: str = ""
    scope: str = ""
    geo: str = ""


GDELT_QUERY = urlencode({
    "query": '("humanoid robot" OR "industrial robot" OR "robotics")',
    "mode": "TimelineVolRaw", "format": "json", "timespan": "1month",
})
FUND_URL = "https://www.efunds.com.cn/fund/159530.shtml"
NAV_URL = "https://api.efunds.com.cn/xcowch/front/fund/nav"
BEIJING = timezone(timedelta(hours=8))
FEEDS = (
    Feed("efunds-159530", "易方达国证机器人产业 ETF · 单位净值", FUND_URL,
         "fund", "external", "zh", "中国", 360, "efunds"),
    Feed("ieee-spectrum", "IEEE Spectrum 全栏目", "https://spectrum.ieee.org/feeds/feed.rss",
         "public", "fixed", "en", "美国", 30),
    Feed("open-robotics", "Open Robotics 社区", "https://discourse.openrobotics.org/latest.rss",
         "public", "expanded", "en", "", 60),
    Feed("automationspraxis-de", "Automationspraxis 德语产业新闻",
         "https://automationspraxis.industrie.de/feed/", "public", "expanded", "de", "德国", 120),
    Feed("ifr-press", "国际机器人联合会 IFR 公开新闻稿", "https://ifr.org/ifr-press-releases/",
         "professional", "professional", "en", "德国", 1440, "ifr"),
    Feed("arxiv-robotics", "arXiv Robotics 论文", "https://rss.arxiv.org/rss/cs.RO",
         "professional", "professional", "en", "", 1440),
    Feed("ros2-releases", "ROS 2 官方版本", "https://api.github.com/repos/ros2/ros2/releases?per_page=15",
         "professional", "professional", "en", "", 1440, "github"),
    Feed("moveit-releases", "MoveIt 2 官方版本", "https://api.github.com/repos/moveit/moveit2/releases?per_page=15",
         "professional", "professional", "en", "", 1440, "github"),
    Feed("hn-top", "Hacker News 科技热榜前 12", "https://hacker-news.firebaseio.com/v0/topstories.json",
         "hotlist", "external", "en", "", 60, "hn", "Hacker News", "科技首页榜单前 12"),
    Feed("baidu-top", "百度实时热搜前 50", "https://top.baidu.com/board?tab=realtime",
         "hotlist", "external", "zh", "中国", 60, "baidu", "百度热搜", "实时公开榜单前 50"),
    Feed("bluesky-top", "Bluesky 公共热榜前 12", "https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics?limit=12",
         "hotlist", "external", "多语言", "", 60, "bluesky", "Bluesky", "公共热榜接口前 12"),
    Feed("toutiao-top", "今日头条热榜", "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc",
         "hotlist", "external", "zh", "中国", 60, "toutiao", "今日头条", "公开榜单前 50 个条目"),
    Feed("v2ex-hot", "V2EX 公开热门话题", "https://www.v2ex.com/api/topics/hot.json",
         "popular-list", "external", "zh", "中国", 60, "v2ex", "V2EX", "公开热门话题接口返回的最近样本"),
    Feed("github-trending", "GitHub Trending 每日榜", "https://github.com/trending?since=daily",
         "popular-list", "external", "多语言", "全球", 60, "github-trending", "GitHub Trending", "每日热门仓库公开列表"),
    *(Feed(f"gtrends-{geo.lower()}", f"Google Trends {region}热门搜索",
           f"https://trends.google.com/trending/rss?geo={geo}",
           "trending-search", "external", language, region, 60, "google-trends",
           region, "地区 Trending now 公开 RSS 返回的检索词", geo)
      for geo, region, language in (("US", "美国", "en"), ("JP", "日本", "ja"), ("KR", "韩国", "ko"),
                                     ("DE", "德国", "de"), ("TW", "台湾地区", "zh"))),
    Feed("hn-search", "HN 搜索机器人相关讨论",
         "https://hn.algolia.com/api/v1/search_by_date?query=robotics&tags=story&hitsPerPage=12",
         "search", "search", "en", "", 60, "algolia"),
    Feed("crossref-robotics", "Crossref 机器人论文主动检索", "https://api.crossref.org/works",
         "search", "search", "多语言", "", 1440, "crossref"),
    Feed("gdelt-robotics", "GDELT 国际媒体索引（UTC）",
         "https://api.gdeltproject.org/api/v2/doc/doc?" + GDELT_QUERY,
         "database", "external", "多语言", "", 720, "gdelt"),
    Feed("wikimedia-robotics", "英文维基百科 Robotics 阅读量（UTC）",
         "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/Robotics/daily/",
         "attention", "external", "en", "", 1440, "wikimedia"),
)
# Only broad feeds are included in the fixed denominator. Index queries remain discovery leads.
EXISTING_FIXED = {"cnbc-top-news": ("en", "美国"), "cnbc-finance": ("en", "美国")}
FIXED_KEYS = frozenset(EXISTING_FIXED) | {f.key for f in FEEDS if f.cohort == "fixed"}
FIXED_VERSION = "fixed-v1"


def fetch(host: str, url: str, *, etag: str = "", last_modified: str = "", query_body=None) -> dict:
    return _fetch_official_channel(url, etag=etag, last_modified=last_modified, query_body=query_body,
                                   exact_hosts=frozenset({host}))


def robots_allowed(url: str, getter=fetch) -> bool:
    host = urlsplit(url).hostname
    try:
        response = getter(host, f"https://{host}/robots.txt")
    except HTTPError as error:
        if error.code in (404, 410):
            return True
        raise
    if response["status"] != 200:
        return False
    body = response["body"].decode("utf-8", errors="replace").removeprefix("\ufeff")
    if body.lstrip().startswith("<"):
        raise ValueError("unrecognized robots.txt")
    parser = RobotFileParser()
    parser.parse(body.splitlines())
    agent = "Instant-AI-Official-Monitor"
    # Python's RobotFileParser does not implement wildcard/end anchors.
    # Match the small subset used by the documented HN JSON endpoint against
    # the exact published policy, otherwise retain the conservative parser.
    hn_policy = {"User-agent: *", "Allow: /*.json$", "Allow: /*.json?*$", "Disallow: /"}
    rules = {line.strip() for line in body.splitlines() if line.strip() and not line.lstrip().startswith("#")}
    if host == "hacker-news.firebaseio.com" and rules == hn_policy:
        return urlsplit(url).path.endswith(".json")
    return parser.can_fetch(agent, url)


def fund_history(now, getter):
    """Query the issuer's public historical NAV table. Dates are disclosure dates in China."""
    end = now.astimezone(BEIJING).date()
    start = end - timedelta(days=366)
    request = dict(fundCode="159530", pageIndex=0, pageSize=367, siteID="1",
                   startDate=start.isoformat(), endDate=end.isoformat())
    result = getter("api.efunds.com.cn", NAV_URL, query_body=json.dumps(request).encode())
    value = json.loads(result["body"])
    if (result["status"] != 200 or not isinstance(value, dict) or value.get("status") != 1
            or not isinstance(value.get("data"), dict)):
        raise ValueError("fund history unavailable")
    rows = value["data"]["data"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 367 or value["data"]["total"] != len(rows):
        raise ValueError("incomplete NAV table")
    seen = set()
    points = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("shortName"), str):
            raise ValueError("invalid NAV row")
        day = date.fromisoformat(row["navDate"])
        if (day in seen or not start <= day <= end or "易方达国证机器人产业" not in row["shortName"]
                or not re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", str(row["netValue"]))):
            raise ValueError("unexpected NAV entry")
        nav = float(row["netValue"])
        if not 0 < nav < 10000:
            raise ValueError("invalid NAV")
        points.append((day.isoformat(), "nav", nav))
        if row.get("growthRate") is not None:
            change = float(row["growthRate"])
            if isinstance(row["growthRate"], bool) or not -100 <= change <= 100:
                raise ValueError("invalid official daily change")
            points.append((day.isoformat(), "nav_change", change))
        seen.add(day)
    return result, points


def source_url(feed: Feed, now: datetime) -> str:
    if feed.adapter == "efunds":
        return NAV_URL
    if feed.adapter == "crossref":
        past = now.astimezone(UTC).date() - timedelta(days=7)
        query = urlencode({"query.bibliographic": "robotics humanoid robot",
            "filter": f"from-pub-date:{past},type:journal-article",
            "select": "DOI,title,published,URL", "rows": "15", "sort": "score"})
        return feed.url + "?" + query
    if feed.adapter == "wikimedia":
        end = now.astimezone(UTC).date() - timedelta(days=2)
        return feed.url + f"{end - timedelta(days=28):%Y%m%d}/{end:%Y%m%d}"
    return feed.url


class _IfrPressList(HTMLParser):
    def __init__(self):
        super().__init__()
        self.list_active = False
        self.link = ""
        self.row = ""
        self.title = ""
        self.capture = ""
        self.entries = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "ul" and "more-list" in (attributes.get("class") or "").split():
            self.list_active = True
        if not self.list_active:
            return
        if tag == "li":
            self.link, self.row, self.title = "", "", ""
        if tag == "a" and re.fullmatch(r"/ifr-press-releases/news/[a-z0-9-]{1,150}", attributes.get("href") or ""):
            self.link = attributes["href"]
        if tag in {"i", "h3"}:
            self.capture = tag

    def handle_data(self, data):
        if self.list_active and self.capture == "i":
            self.row += data
        if self.list_active and self.capture == "h3":
            self.title += data

    def handle_endtag(self, tag):
        if tag == self.capture:
            self.capture = ""
        if self.list_active and tag == "li" and self.link and self.title:
            found = re.match(r"([A-Z][a-z]{2} \d{1,2}, \d{4})", self.row.strip())
            if found:
                day = datetime.strptime(found.group(1), "%b %d, %Y").date().isoformat()
                self.entries.append(Entry(self.link, clean_text(self.title), "https://ifr.org" + self.link, "", day))
        if tag == "ul" and self.list_active:
            self.list_active = False


def parse_entries(feed: Feed, body: bytes) -> list[Entry]:
    if feed.adapter == "ifr":
        reader = _IfrPressList()
        reader.feed(body.decode("utf-8"))
        if not 1 <= len(reader.entries) <= 50:
            raise ValueError("invalid IFR press listing")
        return reader.entries
    if feed.adapter == "algolia":
        records = json.loads(body)["hits"]
        if not isinstance(records, list) or len(records) > 12:
            raise ValueError("invalid search metadata")
        return [Entry(row["objectID"], clean_text(row["title"]),
                      "https://news.ycombinator.com/item?id=" + row["objectID"], "", row["created_at"])
                for row in records if row.get("title") and re.fullmatch(r"\d{1,12}", row["objectID"])]
    if feed.adapter == "crossref":
        records = json.loads(body)["message"]["items"]
        if not isinstance(records, list) or len(records) > 15:
            raise ValueError("invalid metadata result")
        result = []
        for row in records:
            parts = row.get("published", {}).get("date-parts", [[]])[0]
            titles = row.get("title") or []
            if len(parts) != 3 or not titles:
                continue
            day = datetime(*parts).date().isoformat()
            result.append(Entry(row["DOI"], clean_text(titles[0]), row["URL"], "", day))
        return result
    if feed.adapter == "github":
        records = json.loads(body)
        if not isinstance(records, list) or len(records) > 15:
            raise ValueError("invalid release list")
        return [
            Entry(str(row["id"]), clean_text(row.get("name") or row["tag_name"]),
                  row["html_url"], "", row["published_at"])
            for row in records if not row["draft"] and not row["prerelease"] and row.get("published_at")
        ]
    if re.search(br"<!DOCTYPE|<!ENTITY", body, re.I):
        raise ValueError("unsupported RSS declaration")
    entries = parse_feed(body, max_entries=101, infer_missing_dates=False)
    if len(entries) > 100:
        raise ValueError("feed exceeds entry budget")
    return entries


def read_bluesky(body: bytes):
    rows = json.loads(body)["topics"]
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError("invalid Bluesky topics list")
    result = []
    for rank, row in enumerate(rows, 1):
        title = clean_text(row["topic"])[:400]
        path = row["link"]
        if re.fullmatch(r"/profile/[a-zA-Z0-9.:_-]{1,160}/feed/[a-zA-Z0-9_-]{1,64}", path):
            result.append((rank, path, title, "https://bsky.app" + path))
        elif path == "/search" or path.startswith("/search?"):
            # The API may suggest a search link. Build our own from the topic.
            result.append((rank, title, title, "https://bsky.app/search?" + urlencode({"q": title})))
        else:
            raise ValueError("invalid Bluesky topic URL")
    return result


def read_baidu_hotlist(body: bytes) -> list[tuple[int, str, str, str]]:
    match = re.search(r"<!--s-data:(.*?)-->", body.decode("utf-8"), re.S)
    if not match:
        raise ValueError("Baidu ranking payload missing")
    cards = json.loads(match[1])["data"]["cards"]
    rows = next((card["content"] for card in cards if card.get("component") == "rankList"), [])
    if not isinstance(rows, list) or not 12 <= len(rows) <= 65:
        raise ValueError("invalid Baidu ranking rows")
    result = {}
    for row in rows:
        if row.get("isTop"):
            continue
        rank = row["index"]
        title = clean_text(row["word"])[:300]
        if type(rank) is not int or not 0 <= rank < 50 or not title or rank in result:
            continue
        result[rank] = (rank + 1, title, title, "https://www.baidu.com/s?" + urlencode({"wd": title}))
    if len(result) != 50:
        raise ValueError("Baidu top ranks unavailable")
    return [result[rank] for rank in sorted(result)]


def read_hotlist(body: bytes, host: str, getter) -> list[tuple[int, int, str, str]]:
    top = json.loads(body)
    if not isinstance(top, list) or not top:
        raise ValueError("invalid HN ranked list")
    result = []
    for rank, item_id in enumerate(top[:12], 1):
        if type(item_id) is not int or not 1 <= item_id <= 1_000_000_000:
            raise ValueError("invalid HN identifier")
        response = getter(host, f"https://{host}/v0/item/{item_id}.json")
        item = json.loads(response["body"])
        if response["status"] != 200 or not isinstance(item, dict) or item.get("id") != item_id:
            raise ValueError("invalid HN story response")
        if not item.get("deleted") and not item.get("dead") and isinstance(item.get("title"), str):
            result.append((rank, item_id, clean_text(item["title"])[:400],
                           f"https://news.ycombinator.com/item?id={item_id}"))
    return result


def parse_series(feed: Feed, body: bytes, now: datetime) -> list[tuple[str, str, float]]:
    raw = json.loads(body)
    points = []
    if feed.adapter == "wikimedia":
        values = raw["items"]
        if not 0 < len(values) <= 31:
            raise ValueError("invalid pageview count")
        groups = [("pageviews", "%Y%m%d%H", values, "timestamp", "views")]
    else:
        timeline = raw["timeline"]
        if not 1 <= len(timeline) <= 3:
            raise ValueError("invalid GDELT timeline")
        groups = []
        for series in timeline:
            name = series["series"].strip().casefold()
            metric = {"article count": "articles", "total articles": "articles", "articles": "articles",
                      "norm": "indexed_articles", "total monitored articles": "indexed_articles"}.get(name)
            if metric:
                groups.append((metric, "%Y%m%dT%H%M%SZ", series["data"], "date", "value"))
        if not any(group[0] == "articles" for group in groups):
            raise ValueError("GDELT did not return verified article counts")
    for metric, fmt, values, day_key, value_key in groups:
        # Only daily UTC bins are accepted. Intraday bins would overwrite one another.
        previous = set()
        for row in values:
            if len(previous) >= 32:
                raise ValueError("too many time bins")
            at = datetime.strptime(row[day_key], fmt).replace(tzinfo=UTC)
            val = row[value_key]
            if (at.hour or at.minute or at.date() >= now.astimezone(UTC).date()
                    or at.date() in previous or isinstance(val, bool) or not isinstance(val, (float, int))
                    or not math.isfinite(val) or val < 0 or val != int(val)):
                raise ValueError("invalid daily observation")
            previous.add(at.date())
            points.append((at.date().isoformat(), metric, val))
    return points
