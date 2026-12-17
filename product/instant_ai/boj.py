"""Bank of Japan meeting dates and policy releases. No inferred decision times."""
from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .collectors import Entry, parse_feed
from .official_monitor import validate_official_url

TOKYO = ZoneInfo("Asia/Tokyo")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
WEEKDAYS = "mon tue wed thu fri sat sun".split()
DAY = r"(?:(?P<month>[a-zA-Z]+)\.?\s+)?(?P<day>\d{1,2})\s*\((?P<weekday>[a-zA-Z]+)\.?\)"


class _Meetings(HTMLParser):
    """Read only the Date of MPM column, never the forecasts, opinions or minutes."""

    def __init__(self):
        super().__init__()
        self.year = None
        self.cell = None
        self.first = False
        self.mpm = False
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.year = None
            self.mpm = False
        if tag == "tr":
            self.first = True
        if tag in {"caption", "th"} or (tag == "td" and self.first and self.mpm):
            self.cell = []
        if tag == "td":
            self.first = False

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "table":
            self.year = None
            self.mpm = False
        if self.cell is None or tag not in {"caption", "th", "td"}:
            return
        value = " ".join("".join(self.cell).split())
        self.cell = None
        if tag == "caption":
            match = re.fullmatch(r"Table\s*:\s*(20\d\d)", value)
            if match:
                self.year = int(match[1])
        elif tag == "th" and value == "Date of MPM":
            self.mpm = True
        elif tag == "td" and self.year:
            self.rows.append((self.year, value))


def _range(year: int, cell: str) -> tuple[date, date]:
    parts = re.sub(r"\s*\[PDF[^]]*\]$", "", cell).split(",")
    if len(parts) not in (1, 2):
        raise ValueError("日本央行会议日期列格式变化")
    days = []
    month = None
    for part in parts:
        match = re.fullmatch(DAY, part.strip())
        if not match or not (month or match["month"]):
            raise ValueError("日本央行会议日期待复核")
        if match["month"]:
            month = MONTHS.index(match["month"][:3].lower()) + 1
        day = date(year, month, int(match["day"]))
        if WEEKDAYS[day.weekday()] != match["weekday"][:3].lower():
            raise ValueError("日本央行会议日期与星期冲突")
        days.append(day)
    if len(days) == 2 and days[1] - days[0] != timedelta(days=1):
        raise ValueError("日本央行会议起止日期待复核")
    return days[0], days[-1]


def parse_meetings(body: bytes, url: str, now: datetime) -> list[dict]:
    parser = _Meetings()
    parser.feed(body.decode("utf-8"))
    today = now.astimezone(TOKYO).date()
    events = {}
    for year, cell in parser.rows:
        start, end = _range(year, cell)
        if end < today:
            continue
        # The regular schedule has one MPM per meeting month. Reject ambiguous
        # rows instead of silently overwriting another decision or inventing a time.
        key = f"boj:mpm:{end:%Y-%m}"
        if key in events:
            raise ValueError("日本央行同月多条会议安排，待核对")
        events[key] = {
            "key": key, "version": 1, "title": "日本央行利率决议（货币政策会议）",
            "date": end.isoformat(), "time": "", "status": "confirmed", "category": "market",
            "importance": 5, "originalTimeZone": "Asia/Tokyo", "originalScheduledAt": "",
            "note": f"日本当地会议日期 {start} 至 {end}。决议日为末日，公布时刻未定。"
                    "以日本银行声明为准，核实加息、降息或维持及前后利率，关注日元、美元、黄金与紫金矿业。",
            "source": {"name": "日本央行货币政策会议日程", "url": validate_official_url(url),
                       "verifiedAt": now.astimezone(UTC).replace(microsecond=0).isoformat(),
                       "publishedAt": "", "evidenceExcerpt": f"Date of MPM, {year}: {cell}"},
        }
    if not events:
        raise ValueError("日本央行日程未读到当前或未来会议，保留已核实记录")
    return list(events.values())


def parse_releases(body: bytes, now: datetime) -> list[Entry]:
    """The official RSS uses http inside an HTTPS response. Upgrade only BoJ links."""
    items = parse_feed(body, 100, naive_timezone_offset_minutes=540)
    if not items:
        raise ValueError("日本央行官方订阅未读到条目")
    result = []
    for item in items:
        parsed = urlsplit(item.url)
        if parsed.scheme not in {"https", "http"} or parsed.netloc != "www.boj.or.jp":
            continue
        path = parsed.path[3:] if parsed.path.startswith("/en/") else parsed.path
        if not re.fullmatch(r"/mopo/(?:mpmdeci/(?:mpr|state)_20\d\d|mpmsche_minu/(?:opinion|minu)_20\d\d)/[a-z0-9_-]+\.(?:pdf|html?)", path, re.I):
            continue
        if re.search(r"reference|参考|schedule|予定|訂正前", item.title, re.I):
            continue
        if "/mpmdeci/" in path and (re.search(
            r"statement on monetary policy|guideline for money market operations|当面の金融政策運営|金融市場調節方針|monetary policy decision|政策金利|金融政策決定会合における決定内容", item.title, re.I
        ) or re.search(r"/k[0-9]{6}a\.(?:pdf|html?)$", path)):
            label = "日本央行发布利率决议声明"
        elif "/opinion_" in path:
            label = "日本央行发布货币政策会议意见摘要"
        elif "/minu_" in path:
            label = "日本央行发布货币政策会议纪要"
        else:
            continue
        if not item.published_at:
            raise ValueError("日本央行公告缺少来源时间，等待复核")
        published = datetime.fromisoformat(item.published_at)
        if not now - timedelta(days=7) < published <= now:
            continue
        url = validate_official_url("https://www.boj.or.jp" + parsed.path)
        day = published.astimezone(TOKYO).date()
        # Keep the original document title as evidence, with no inferred rate.
        result.append(Entry(path, f"{label}（{day}）", url, item.title, item.published_at,
                            publisher="日本银行（日本央行）", publisher_url=url))
    return result


def save_releases(db, source_row, entries: list[Entry], at: str) -> None:
    from .service import _source_from_row, _upsert_entry
    source = _source_from_row(source_row)
    first_connected = datetime.fromisoformat(source_row["created_at"])
    for entry in entries:
        if datetime.fromisoformat(entry.published_at) < first_connected - timedelta(hours=24):
            continue
        identity = "boj-release:" + entry.source_item_id
        key = hashlib.sha256(identity.encode()).hexdigest()
        # Both translations of the same official document must produce one
        # notification and one policy signal, including after a restart.
        if db.execute("SELECT 1 FROM items WHERE canonical_key=?", (key,)).fetchone():
            continue
        # Old items can expire before their signal receipts. Do not replay one
        # from either feed while the original seven-day receipt still exists.
        if db.execute("SELECT 1 FROM monetary_policy_signals WHERE source_url IN (?,?)",
                      tuple("https://www.boj.or.jp" + lang + entry.source_item_id for lang in ("", "/en"))).fetchone():
            continue
        digest = hashlib.sha256((entry.url + entry.title + entry.summary).encode()).hexdigest()
        _upsert_entry(db, source, entry, digest, "", "application/rss+xml", 200,
                      canonical_identity=identity, observed_at=at)
