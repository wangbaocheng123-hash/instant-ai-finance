"""Adapters for permitted public platform snapshots; only titles and links leave the adapter."""

from html.parser import HTMLParser
from urllib.parse import urlencode
from xml.etree import ElementTree
import json
import re

from .rules import clean_text

SNAPSHOT_CHANNELS = ("hotlist", "popular-list", "trending-search")
REPO = re.compile(r"/([A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100})")
SOURCES_REQUIRING_ACCESS = (
    ("bilibili", "哔哩哔哩", "https://www.bilibili.com/v/popular/rank/all", "热门接口不允许当前方式访问，公开网页响应没有可验证的榜单条目。"),
    ("douyin", "抖音直连", "https://www.douyin.com/hot", "官网直连未取得可验证榜单。抖音热榜另走第三方公开快照，覆盖见上方记录。"),
    ("weibo", "微博直连", "https://s.weibo.com/top/summary", "热搜读取返回站点提示页，待接入合规来源。"),
    ("zhihu", "知乎", "https://www.zhihu.com/hot", "站点规则未允许当前方式访问热榜。"),
    ("reddit", "Reddit", "https://www.reddit.com/r/robotics/", "公开 RSS 路径未开放给当前采集服务，待验证授权 API。"),
    ("x", "X", "https://developer.x.com/", "暂无授权的数据接口配置。"),
    ("tiktok", "TikTok", "https://ads.tiktok.com/business/creativecenter/", "暂无已验证的机器人热门话题接口。"),
)


def _number(value):
    identity = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,22}", identity):
        raise ValueError("missing public content identifier")
    return identity


def read_toutiao(body):
    response = json.loads(body)
    rows = response["data"]
    if response.get("status") != "success" or not isinstance(rows, list) or not 10 <= len(rows) <= 100:
        raise ValueError("Toutiao ranking unavailable")
    items = []
    for rank, row in enumerate(rows[:50], 1):
        identity = _number(row["ClusterIdStr"])
        title = clean_text(row["Title"])[:300]
        # Some clusters point directly to a story with a different article ID.
        # Keep the cluster for deduplication and only publish the verified clean URL.
        url = row["Url"].partition("?")[0].partition("#")[0]
        if not title or not re.fullmatch(
                rf"https://www\.toutiao\.com/(?:trending/{identity}|article/[1-9][0-9]{{0,22}})/?", url):
            raise ValueError("invalid Toutiao ranking record")
        items.append((rank, identity, title, url.rstrip("/") + "/"))
    if len({item[1] for item in items}) != len(items):
        raise ValueError("duplicated Toutiao snapshot items")
    return items


def read_v2ex(body):
    rows = json.loads(body)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
        raise ValueError("V2EX Hot topics unavailable")
    items = []
    for row in rows:
        identity = _number(row["id"])
        title = clean_text(row["title"])[:300]
        if not title or not re.fullmatch(rf"https://www\.v2ex\.com/t/{identity}(?:#reply[0-9]+)?", row["url"]):
            raise ValueError("invalid V2EX hot topic")
        items.append((0, identity, title, f"https://www.v2ex.com/t/{identity}"))
    if len({item[1] for item in items}) != len(items):
        raise ValueError("duplicated V2EX snapshot items")
    return items


class _GitHubTrending(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_row = False
        self.in_heading = False
        self.in_description = False
        self.repo = ""
        self.description = []
        self.rows = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "article" and "Box-row" in (attrs.get("class") or "").split():
            self.in_row = True
            self.repo = ""
            self.description = []
        elif self.in_row and tag == "h2":
            self.in_heading = True
        elif self.in_heading and tag == "a" and not self.repo:
            link = REPO.fullmatch(attrs.get("href") or "")
            if link:
                self.repo = link[1]
        elif self.in_row and tag == "p" and self.repo:
            self.in_description = True

    def handle_data(self, data):
        if self.in_description:
            self.description.append(data)

    def handle_endtag(self, tag):
        if not self.in_row:
            return
        if tag == "h2":
            self.in_heading = False
        elif tag == "p":
            self.in_description = False
        elif tag == "article":
            self.in_row = self.in_heading = self.in_description = False
            if self.repo:
                title = self.repo + " " + clean_text(" ".join(self.description))[:190]
                self.rows.append((0, self.repo.casefold(), title.rstrip(), "https://github.com/" + self.repo))


def read_github_trending(body):
    parser = _GitHubTrending()
    parser.feed(body.decode("utf-8"))
    rows = parser.rows
    if not 5 <= len(rows) <= 30 or len({row[1] for row in rows}) != len(rows):
        raise ValueError("GitHub Trending list unavailable")
    return rows


def read_google_trends(body, geo):
    if re.search(br"<!DOCTYPE|<!ENTITY", body, re.I):
        raise ValueError("unsupported trends RSS declaration")
    root = ElementTree.fromstring(body)
    rows = root.findall("channel/item")
    if root.tag != "rss" or not 1 <= len(rows) <= 30:
        raise ValueError("Google trends sample unavailable")
    items = []
    for row in rows:
        title = clean_text(row.findtext("title") or "")[:220]
        if not title or not row.findtext("pubDate"):
            raise ValueError("invalid Google search trend")
        url = "https://trends.google.com/trends/explore?" + urlencode({"geo": geo, "q": title})
        items.append((0, title.casefold(), title, url))
    if len({item[1] for item in items}) != len(items):
        raise ValueError("duplicated Google trend subjects")
    return items


PUBLIC_SNAPSHOT_READERS = {
    "toutiao": read_toutiao,
    "v2ex": read_v2ex,
    "github-trending": read_github_trending,
}
