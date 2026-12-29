"""Reviewed robots-monitor publishers and data adapters using the existing feed reader."""
from __future__ import annotations

import json
import math
import re
from html.parser import HTMLParser
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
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
    naive_offset: int = 0


GDELT_QUERY = urlencode({
    "query": '("humanoid robot" OR "industrial robot" OR "robotics")',
    "mode": "TimelineVolRaw", "format": "json", "timespan": "1month",
})
# Dated metadata from limited public lists. Do not let newly added specialist
# publishers change the denominator of the existing fixed monitoring sample.
INDUSTRY_FEEDS = (
    Feed("yaskawa-news", "安川电机 · 官方新闻", "https://www.yaskawa-global.com/feed",
         "public", "expanded", "en", "日本", 180),
    Feed("robot-china", "中国机器人网 · 行业资讯", "https://www.robot-china.com/news/",
         "public", "expanded", "zh", "中国", 60, "robot-china"),
    Feed("ofweek-robot", "OFweek 机器人网", "https://robot.ofweek.com/",
         "public", "expanded", "zh", "中国", 60, "ofweek"),
    # The front page only features a subset of the dated category lists.
    *(Feed("ofweek-" + key, "OFweek · " + name, f"https://robot.ofweek.com/CAT-{section}.html",
           "public", "expanded", "zh", "中国", 180, "ofweek-section")
      for key, name, section in (
          ("humanoid", "人形机器人", "898890-humanoidRobot"),
          ("industrial", "工业机器人", "8321202-GYJQR"),
          ("service", "服务机器人", "8321203-FWQJQR"),
          ("components", "机器人零部件", "8321201-JQRPJ"),
      )),
    Feed("qbitai-tech", "量子位 · AI 科技资讯", "https://www.qbitai.com/feed",
         "public", "expanded", "zh", "中国", 60, "headlines"),
    Feed("digitimes-tech", "DIGITIMES · 科技供应链", "https://www.digitimes.com/rss/daily.xml",
         "public", "expanded", "en", "台湾地区", 60, "headlines"),
    Feed("newatlas-robot", "New Atlas · 机器人技术", "https://newatlas.com/robotics/index.rss",
         "public", "expanded", "en", "", 180),
    Feed("sifted-tech", "Sifted · 欧洲科技创投", "https://sifted.eu/feed",
         "public", "expanded", "en", "", 180, "headlines"),
    Feed("eu-startups-tech", "EU-Startups · 欧洲初创企业", "https://www.eu-startups.com/feed/",
         "public", "expanded", "en", "", 180, "headlines"),
    Feed("ithome-tech", "IT之家 · 科技资讯", "https://www.ithome.com/rss/",
         "public", "expanded", "zh", "中国", 30, "headlines"),
    Feed("cnbeta-tech", "cnBeta · 科技资讯", "https://www.cnbeta.com.tw/backend.php",
         "public", "expanded", "zh", "", 60, "headlines"),
    Feed("robot-start", "日本 Robot Start", "https://robotstart.info/rss20/index.rdf",
         "public", "expanded", "ja", "日本", 60),
    Feed("robot-news-kr", "韩国机器人新闻", "https://www.irobotnews.com/rss/allArticle.xml",
         "public", "expanded", "ko", "韩国", 60, naive_offset=540),
    Feed("ai-times-kr", "韩国 AI Times", "https://www.aitimes.com/rss/allArticle.xml",
         "public", "expanded", "ko", "韩国", 60, "headlines", naive_offset=540),
    Feed("heise-tech", "德国 Heise 科技新闻", "https://www.heise.de/rss/heise-atom.xml",
         "public", "expanded", "de", "德国", 60, "headlines"),
    Feed("techxplore-robot", "Tech Xplore · 机器人研究", "https://techxplore.com/rss-feed/robotics-news/",
         "public", "expanded", "en", "", 60),
    Feed("robohub", "Robohub · 机器人研究与产业", "https://robohub.org/feed/",
         "public", "expanded", "en", "", 120),
    Feed("automation-news", "Robotics & Automation News · 机器人与自动化",
         "https://roboticsandautomationnews.com/feed/", "public", "expanded", "en", "", 60),
    Feed("spectrum-robot", "IEEE Spectrum · 机器人专栏", "https://spectrum.ieee.org/feeds/topic/robotics.rss",
         "public", "expanded", "en", "美国", 120),
    Feed("techcrunch-robot", "TechCrunch · 机器人专栏", "https://techcrunch.com/category/robotics/feed/",
         "public", "expanded", "en", "美国", 120),
    Feed("nvidia-robot", "英伟达 · 机器人技术发布", "https://blogs.nvidia.com/blog/category/robotics/feed/",
         "public", "expanded", "en", "美国", 120),
)
INDUSTRY_KEYS = frozenset(feed.key for feed in INDUSTRY_FEEDS)
INDUSTRY_DAYS = 30

ROBOT_PROJECTS = {
    "isaaclab": ("NVIDIA Isaac Lab", "isaac-sim/IsaacLab"),
    "isaacros": ("NVIDIA Isaac ROS", "NVIDIA-ISAAC-ROS/isaac_ros_common"),
    "lerobot": ("Hugging Face LeRobot", "huggingface/lerobot"),
    "mujoco": ("Google DeepMind MuJoCo", "google-deepmind/mujoco"),
    "nav2": ("ROS 导航 Nav2", "ros-navigation/navigation2"),
}
RELEASE_FEEDS = tuple(
    Feed(key + "-releases", name + " 官方版本",
         f"https://api.github.com/repos/{repo}/releases?per_page=15",
         "professional", "professional", "en", "", 1440, "github")
    for key, (name, repo) in ROBOT_PROJECTS.items()
)
RESEARCH_FEED = Feed("europe-pmc", "Europe PMC · 机器人研究文献",
                     "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                     "professional", "professional", "多语言", "", 360, "europe-pmc")
DISCUSSION_FEEDS = (
    *(Feed(key + "-issues", name + " 公开问题",
           f"https://api.github.com/repos/{repo}/issues?state=all&per_page=40&sort=created&direction=desc",
           "discussion", "external", "多语言", "", 180, "issues", "github", repo)
      for key, (name, repo) in ROBOT_PROJECTS.items() if key in {"lerobot", "nav2", "isaaclab"}),
    Feed("dev-robotics", "DEV · 机器人开发者", "https://dev.to/api/articles?tag=robotics&per_page=50",
         "discussion", "external", "多语言", "", 120, "dev", "dev"),
    Feed("ur-forum", "优傲机器人 · 开发者论坛主帖", "https://forum.universal-robots.com/latest.rss",
         "discussion", "external", "多语言", "", 180, "discussion-rss", "ur-forum"),
    Feed("zenn-robotics", "Zenn · 日本机器人开发者", "https://zenn.dev/topics/robotics/feed",
         "discussion", "external", "ja", "日本", 180, "discussion-rss", "zenn"),
    *(Feed("mastodon-" + key, "Mastodon · #" + tag,
           "https://mastodon.social/api/v1/timelines/tag/" + quote(tag) + "?limit=40",
           "discussion", "external", "多语言", "", minutes, "mastodon", "mastodon", tag)
      for key, tag, minutes in (("robotics", "robotics", 60), ("humanoid", "humanoidrobot", 60),
                                ("zh", "机器人", 60), ("ja", "ロボット", 60), ("humanoid-en", "humanoid", 60),
                                ("ros2", "ros2", 180), ("humanoids", "humanoidrobots", 180),
                                ("de", "robotik", 180), ("fr", "robotique", 180))),
)
FEEDS = (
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
    *INDUSTRY_FEEDS, RESEARCH_FEED, *RELEASE_FEEDS, *DISCUSSION_FEEDS,
)
# Only broad feeds are included in the fixed denominator. Index queries remain discovery leads.
EXISTING_FIXED = {"cnbc-top-news": ("en", "美国"), "cnbc-finance": ("en", "美国")}
FIXED_KEYS = frozenset(EXISTING_FIXED) | {f.key for f in FEEDS if f.cohort == "fixed"}
FIXED_VERSION = "fixed-v1"


def fetch(host: str, url: str, *, etag: str = "", last_modified: str = "") -> dict:
    return _fetch_official_channel(url, etag=etag, last_modified=last_modified,
                                   exact_hosts=frozenset({host}))


def robots_allowed(url: str, getter=fetch) -> bool:
    host = urlsplit(url).hostname
    try:
        response = getter(host, f"https://{host}/robots.txt")
    except HTTPError as error:
        if error.code in (404, 410):
            error.close()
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


def source_url(feed: Feed, now: datetime) -> str:
    if feed.adapter == "europe-pmc":
        end = now.astimezone(UTC).date()
        query = ("(TITLE:robotics OR TITLE:humanoid OR TITLE:\"surgical robot\" OR TITLE:robotic) "
                 f"AND FIRST_PDATE:[{end - timedelta(days=29)} TO {end}]")
        return feed.url + "?" + urlencode({"query": query, "format": "json", "pageSize": 500,
                                          "sort": "FIRST_PDATE_D desc"})
    if feed.adapter == "crossref":
        end = now.astimezone(UTC).date()
        past = end - timedelta(days=7)
        query = urlencode({"query.title": "robotics humanoid robot",
            "filter": f"from-pub-date:{past},until-pub-date:{end},type:journal-article",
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


class _IndustryList(HTMLParser):
    """Only read dated cards. Never follow any link supplied by a listing."""

    def __init__(self, adapter):
        super().__init__()
        self.adapter = adapter
        self.entries = {}
        self.card_depth = 0
        self.link = self.title = self.capture = self.label = ""

    def add(self, url, title, day, clock=None):
        try:
            if clock:
                stamp = datetime.strptime(f"{day} {clock} +0800", "%Y-%m-%d %H:%M %z")
                published = stamp.astimezone(UTC).isoformat()
            else:
                datetime.strptime(day, "%Y-%m-%d")
                published = day
        except ValueError:
            return
        title = clean_text(title)
        if title and len(self.entries) < 200:
            self.entries[url] = Entry(url, title, url, "", published)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        href = values.get("href") or ""
        if self.adapter == "robot-china":
            if tag == "a":
                match = re.fullmatch(r"https://www\.robot-china\.com/news/(\d{4})(\d{2})/(\d{2})/\d+\.html", href)
                if match:
                    self.add(href, values.get("title") or "", "-".join(match.groups()))
            return
        classes = (values.get("class") or "").split()
        section = self.adapter == "ofweek-section"
        cards = {"list_model"} if section else {"deep_read_cont_info", "deep_read_cont_info_noimg"}
        if tag == "div" and cards.intersection(classes):
            self.card_depth = 1
            self.link = self.title = self.capture = self.label = ""
        elif self.card_depth:
            if tag == "div":
                self.card_depth += 1
            elif tag == "a" and re.fullmatch(r"https://robot\.ofweek\.com/\d{4}-\d{2}/ART-\d+-\d+-\d+\.html", href):
                self.link, self.title, self.capture = href, "", "a"
            elif tag == "span" and ("date" if section else "deep_read_title") in classes:
                self.label, self.capture = "", "span"

    def handle_data(self, data):
        if self.capture == "a":
            self.title += data
        elif self.capture == "span":
            self.label += data

    def handle_endtag(self, tag):
        if tag == "div" and self.card_depth:
            self.card_depth -= 1
        if tag != self.capture:
            return
        self.capture = ""
        if tag == "span" and self.card_depth and self.link:
            # The front page prints MM-DD, sections give Beijing local time.
            # Match the URL month and the card date before accepting either.
            month = urlsplit(self.link).path.split("/")[1]
            label = self.label.strip()
            if self.adapter == "ofweek-section":
                stamp = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", label.rsplit("|", 1)[-1].strip())
                if stamp and stamp[1][:7] == month:
                    self.add(self.link, self.title, stamp[1], stamp[2])
                self.link = ""
            elif re.fullmatch(r"\d{2}-\d{2}", label) and month[-2:] == label[:2]:
                self.add(self.link, self.title, month[:5] + label)
                self.link = ""


def parse_entries(feed: Feed, body: bytes) -> list[Entry]:
    if feed.adapter in {"robot-china", "ofweek", "ofweek-section"}:
        reader = _IndustryList(feed.adapter)
        reader.feed(body.decode("utf-8-sig" if feed.adapter == "robot-china" else "gb18030"))
        reader.close()
        if not reader.entries:
            raise ValueError("no dated industry headlines")
        return list(reader.entries.values())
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
            try:
                parts = row["published"]["date-parts"][0]
                if not isinstance(parts, list) or len(parts) != 3 or not isinstance(row["title"], list):
                    continue
                day = datetime(*parts).date().isoformat()
                doi, title, url = row["DOI"], row["title"][0], row["URL"]
            except (KeyError, IndexError, ValueError, TypeError, OverflowError):
                # Crossref records can have missing fields or incomplete calendar dates.
                continue
            if all(isinstance(value, str) and value for value in (doi, title, url)):
                result.append(Entry(doi, clean_text(title), url, "", day))
        if records and not result:
            raise ValueError("no complete Crossref metadata")
        return result
    if feed.adapter == "europe-pmc":
        results = json.loads(body)["resultList"]["result"]
        if not isinstance(results, list) or len(results) > 500:
            raise ValueError("invalid Europe PMC results")
        entries = []
        for row in results:
            source, uid = row.get("source"), row.get("id", "")
            if (source not in {"MED", "PMC", "PPR"} or not re.fullmatch(r"(?:PMC|PPR)?[0-9]+", uid)
                    or not row.get("firstPublicationDate") or not row.get("title")):
                continue
            entries.append(Entry(source + ":" + uid, clean_text(row["title"]),
                                 f"https://europepmc.org/article/{source}/{uid}", "", row["firstPublicationDate"]))
        if results and not entries:
            raise ValueError("invalid Europe PMC metadata")
        return entries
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
    limit = 200 if feed.adapter == "headlines" else 100
    entries = parse_feed(body, max_entries=limit + 1, naive_timezone_offset_minutes=feed.naive_offset,
                         infer_missing_dates=False)
    if len(entries) > limit:
        raise ValueError("feed exceeds entry budget")
    if feed.key in INDUSTRY_KEYS and not any(row.published_at for row in entries):
        raise ValueError("no dated RSS items")
    if feed.adapter == "headlines":
        # On broad technology feeds mentions in unrelated snippets, chatbot
        # software and the video game Astro Bot are not robotics stories.
        entries = [replace(row, summary="") for row in entries
                   if not re.search(r"聊天机器人|《宇宙机器人", row.title)]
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
            if (at.hour or at.minute or at.second or at.date() > now.astimezone(UTC).date()
                    or at.date() in previous or isinstance(val, bool) or not isinstance(val, (float, int))
                    or not math.isfinite(val) or val < 0 or val != int(val)):
                raise ValueError("invalid daily observation")
            previous.add(at.date())
            # A rolling timeline can end with the current, incomplete UTC day.
            if at.date() == now.astimezone(UTC).date():
                continue
            points.append((at.date().isoformat(), metric, val))
    return points
