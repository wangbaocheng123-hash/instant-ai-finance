"""Long-lived robot research metadata, isolated from the news retention database."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

from . import database
from .paths import LIBRARY_ROOT
from . import robot_opinion, robot_platforms, robot_social, robot_youtube, topic_douyin, topic_news, topic_platforms
from .robot_sources import (
    EXISTING_FIXED, FEEDS, FIXED_KEYS, FIXED_VERSION, INDUSTRY_DAYS, INDUSTRY_KEYS, RELEASE_FEEDS,
    fetch, parse_entries, parse_series, read_baidu_hotlist, read_bluesky,
    read_hotlist, robots_allowed, source_url,
)
from .rules import clean_text, normalized_url

ZONE = ZoneInfo("Asia/Shanghai")
ROOT = LIBRARY_ROOT / "robot-monitor"
SCHEMA = 1
TAXONOMY = json.loads(Path(__file__).with_name("robot-taxonomy.v1.json").read_text(encoding="utf-8"))
DISCOVERY = TAXONOMY["discovery"]
LOG = logging.getLogger(__name__)
POLL_LOCK = threading.Lock()
RELEASE_KEYS = {"ros2-releases", "moveit-releases"} | {feed.key for feed in RELEASE_FEEDS}
MAX_BODY_RECORDS = 30_000
DEFAULT_WARNING_RATIO = 150
STRENGTH = r"获批|正式交付|已交付|已量产|实现量产|签署.{0,8}订单|signed.{0,24}order|delivered|began mass production|started mass production|量産開始|正式受注|공급 계약|serienproduktion gestartet"
PLANNING = r"计划|预计|或将|有望|拟|传闻|据传|预期|目标|plans? to|will|rumou?r|expects?|aims? to|検討|予定|계획|예정|plant"
RISK = r"召回|裁员|破产|停产|事故|亏损|订单取消|recall|layoffs?|bankruptcy|injur(?:y|ies)|fatal|safety incident|cancell?ed order|リコール|사고|rückruf"
POSITIVE = r"突破|创新|中标|获批|投产|增长|breakthrough|launch(?:es|ed)?|raises funding|record growth|wins contract|受注|양산|durchbruch"
EVENT_TYPES = {
    "order": r"订单|中标|contract|purchase order|受注|수주|auftrag",
    "delivery": r"交付|delivered|deliveries|納入|납품|auslieferung",
    "production": r"量产|投产|mass production|量産|양산|serienproduktion",
    "product": r"发布|推出|首发|launch|unveil|announc|発表|공개|vorstell",
    "risk": RISK,
}


def now_text(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat()


def day_of(value: datetime) -> str:
    return value.astimezone(ZONE).date().isoformat()


def hash_text(value: str) -> str:
    return hashlib.blake2b(value.encode(), digest_size=16).hexdigest()


def normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", clean_text(value)).casefold()


def match(pattern: str, value: str) -> bool:
    return re.search(pattern, value, re.I) is not None


def classify(title: str, summary: str, rules: dict, source: str, cohort: str) -> dict:
    context = normalize(title + " " + summary[:500])
    discovery = cohort in {"expanded", "search"}
    companies = [name for name, terms in TAXONOMY["companies"].items()
                 if match(r"(?<![a-z])(?:" + terms + r")(?![a-z])", context)]
    # A general company name still needs robotics context unless it is a robotics-only product or company.
    anchors = {"特斯拉 Optimus", "宇树科技", "优必选", "Figure AI", "波士顿动力", "智元机器人", "Universal Robots", "Neura Robotics", "ABB Robotics"}
    relevant = (cohort == "professional" or any(name in anchors for name in companies)
                or (source in INDUSTRY_KEYS and match(r"\brobotic\b", context))
                or match(r"(?<![a-z])(?:" + TAXONOMY["anchor"] + r")(?![a-z])", context)
                or any(term.casefold() in context for term in rules["anchors"]))
    # Broaden discovery without moving the fixed-news or platform heat baselines.
    if discovery and not relevant:
        specialist = source.startswith("ofweek-") or source in {"robot-china", "robot-start", "robot-news-kr"}
        relevant = (match(r"(?<![a-z])(?:" + DISCOVERY["anchor"] + r")(?![a-z])", context)
                    or specialist and match(DISCOVERY["specialist"], context))
    if not relevant:
        return {"relevant": 0, "categories": [], "companies": [], "tone": "neutral",
                "stage": "other", "event": "", "event_tag": ""}
    categories = [name for name, terms in TAXONOMY["categories"].items() if match(terms, context)]
    if discovery:
        companies.extend(name for name, terms in DISCOVERY["aliases"].items()
                         if name not in companies and match(r"(?<![a-z])(?:" + terms + r")(?![a-z])", context))
        categories.extend(name for name, terms in DISCOVERY["categories"].items()
                          if name not in categories and match(terms, context))
    categories.extend(name for name, terms in rules["categories"].items()
                      if name not in categories and any(term.casefold() in context for term in terms))
    plan = match(PLANNING, context)
    risk = match(RISK, context)
    positive = match(POSITIVE, context)
    tone = "negative" if risk else "positive" if positive else "neutral"
    if source in RELEASE_KEYS:
        stage = "verified_release"
    elif plan:
        stage = "expectation"
    elif source == "ifr-press" and match(r"sales|installations?|now operate|robot density|sales volume", context):
        stage = "verified_industry_report"
    elif source == "arxiv-robotics":
        stage = "preprint"
    elif match(STRENGTH, context):
        stage = "commercial_claim"
    else:
        stage = "reported"
    event = next((key for key, rx in EVENT_TYPES.items() if match(rx, context)), "")
    # Recognized company + a distinctive model identifier improves same-event linking.
    # Keep dates, plain quantities and ambiguous publisher phrases out of the key.
    tag = re.search(r"(?<![a-z0-9])(?:figure\s*0[1-4]|g1|h1|h2|r1|a2|gr-?[12]|walker\s*s\d*|optimus\s*(?:gen\s*\d+)?)(?![a-z0-9])", context)
    event_tag = (companies[0] + "|" + re.sub(r"\s+", "", tag[0]) + "|" + event
                 if len(companies) == 1 and tag and event else "")
    return {"relevant": 1, "categories": categories or ["机器人综合"], "companies": companies,
            "tone": tone, "stage": stage, "event": event, "event_tag": event_tag}


def _discussion_relevant(text: str) -> bool:
    return bool(classify(text, "", {"anchors": [], "categories": {}}, "discussion", "discussion")["relevant"])


def _safe_url(value: str) -> str | None:
    try:
        parts = urlsplit(value)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or "." not in parts.hostname
                or parts.username or parts.password or parts.port not in (None, 80, 443) or len(value) > 1600):
            return None
        if any(re.search(r"secret|token|password|auth|api.?key|session", key, re.I)
               for key, _ in parse_qsl(parts.query)):
            return None
        return normalized_url(value)
    except ValueError:
        return None


def _title_signature(title: str) -> tuple[str, str]:
    # Preserve digits and Unicode words. Only keep hashes for general-news rows.
    norm = re.sub(r"[\W_]+", "", normalize(title))
    if len(norm) < 18:
        return hash_text(norm), ""
    grams = {norm[i:i + 3] for i in range(len(norm) - 2)}
    digest = [min(hashlib.blake2s(gram.encode(), person=i.to_bytes(4, "little"), digest_size=4).hexdigest()
                  for gram in grams) for i in range(24)]
    return hash_text(norm), "".join(digest)


@contextmanager
def connect(path: Path | None = None, *, write=False):
    target = path or ROOT / "monitor.db"
    if not write and not target.is_file():
        yield None
        return
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            if not write:
                db.execute("PRAGMA query_only=ON")
            yield db
    finally:
        db.close()


DOUYIN_BOARD = "douyin_hot"


def initialize(path: Path | None = None, *, now: datetime) -> None:
    with connect(path, write=True) as db:
        db.execute("PRAGMA journal_mode=WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, SCHEMA):
            raise RuntimeError("unsupported robot monitor database version")
        if version == 0:
            db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS rules (
              version INTEGER PRIMARY KEY, effective_day TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sources (
              key TEXT PRIMARY KEY, name TEXT, url TEXT, channel TEXT, cohort TEXT, language TEXT, region TEXT,
              enabled_at TEXT, checked TEXT, last_ok TEXT, next_at TEXT, failures INTEGER DEFAULT 0,
              error TEXT, seen INTEGER, relevant INTEGER, etag TEXT, modified TEXT,
              robot_day TEXT, robot_state INTEGER);
            CREATE TABLE IF NOT EXISTS hourly (
              src TEXT NOT NULL, hour TEXT NOT NULL, day TEXT NOT NULL, ok INTEGER NOT NULL,
              PRIMARY KEY (src,hour));
            CREATE INDEX IF NOT EXISTS hourly_day ON hourly(day,src);
            CREATE TABLE IF NOT EXISTS observations (
              src TEXT NOT NULL, identity TEXT NOT NULL, article TEXT NOT NULL, title_hash TEXT NOT NULL,
              signature TEXT NOT NULL, day TEXT NOT NULL, published TEXT NOT NULL, seen TEXT NOT NULL,
              cohort TEXT NOT NULL, version INTEGER NOT NULL, relevant INTEGER NOT NULL,
              title TEXT NOT NULL, url TEXT NOT NULL, publisher TEXT NOT NULL,
              categories TEXT NOT NULL, companies TEXT NOT NULL, tone TEXT NOT NULL,
              stage TEXT NOT NULL, event TEXT NOT NULL, event_tag TEXT NOT NULL,
              PRIMARY KEY (src,identity));
            CREATE INDEX IF NOT EXISTS obs_day ON observations(day,cohort,seen);
            CREATE INDEX IF NOT EXISTS obs_source ON observations(src,article);
            CREATE INDEX IF NOT EXISTS obs_seen ON observations(seen);
            CREATE TABLE IF NOT EXISTS days (
              day TEXT NOT NULL, cohort TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(day,cohort));
            CREATE TABLE IF NOT EXISTS day_versions (
              day TEXT NOT NULL, cohort TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(day,cohort,observed_at));
            CREATE TABLE IF NOT EXISTS series (
              src TEXT NOT NULL, day TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL,
              seen TEXT NOT NULL, url TEXT NOT NULL, PRIMARY KEY(src,day,metric));
            CREATE TABLE IF NOT EXISTS hotlist (
              src TEXT NOT NULL, hour TEXT NOT NULL, day TEXT NOT NULL,
              item TEXT NOT NULL, rank INTEGER NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
              PRIMARY KEY(src,hour,item));
            CREATE INDEX IF NOT EXISTS hotlist_day ON hotlist(day);
            PRAGMA user_version=1;
            COMMIT;
        """)
        robot_social.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS hotlist_snapshots (
            src TEXT NOT NULL, hour TEXT NOT NULL, day TEXT NOT NULL, slots INTEGER NOT NULL,
            PRIMARY KEY(src,hour))""")
        db.execute("""CREATE INDEX IF NOT EXISTS hotlist_snapshots_day ON hotlist_snapshots(day)""")
        db.execute("""CREATE TABLE IF NOT EXISTS hotlist_values (
            src TEXT NOT NULL, sample TEXT NOT NULL, item TEXT NOT NULL, heat INTEGER NOT NULL,
            PRIMARY KEY(src,sample,item))""")
        db.execute("INSERT OR IGNORE INTO meta VALUES('started',?)", (now_text(now),))
        # Set once on upgrade. Previously closed days retain their original source cohort.
        db.execute("INSERT OR IGNORE INTO meta VALUES('douyin_heat_from',?)", (day_of(now),))
        db.execute("INSERT OR IGNORE INTO rules VALUES(1,'0001-01-01',?)",
                   (json.dumps({"anchors": [], "categories": {}, "warning": DEFAULT_WARNING_RATIO}),))


def save_rules(payload: dict, *, path=None, now: datetime) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"anchors", "categories", "warning"}:
        raise ValueError("关键词配置格式无效")
    warning = payload["warning"]
    if type(warning) is not int or not 110 <= warning <= 1000:
        raise ValueError("预警热度阈值须为 110 至 1000")

    def keywords(values):
        if (not isinstance(values, list) or len(values) > 35
                or any(not isinstance(v, str) or not 2 <= len(v.strip()) <= 48 for v in values)):
            raise ValueError("每组最多 35 个关键词，每个至少 2 字")
        return list(dict.fromkeys(normalize(v) for v in values if normalize(v)))

    categories = payload["categories"]
    if not isinstance(categories, dict) or len(categories) > 12:
        raise ValueError("最多设置 12 个补充分组")
    if any(not isinstance(label, str) or not 2 <= len(label.strip()) <= 24 for label in categories):
        raise ValueError("分组名称须为 2 至 24 字")
    clean = {"anchors": keywords(payload["anchors"]),
             "categories": {clean_text(label): keywords(terms) for label, terms in categories.items()},
             "warning": warning}
    if any(len(label) < 2 for label in clean["categories"]) or len(categories) != len(clean["categories"]):
        raise ValueError("分组名称重复或无效")
    earliest = (now.astimezone(ZONE).date() + timedelta(days=1)).isoformat()
    with connect(path, write=True) as db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("SELECT max(effective_day) FROM rules").fetchone()[0]
        # Keep all accepted versions. A second edit on the same day can append
        # another version for tomorrow; only the latest version applies.
        if latest > earliest:
            raise ValueError("服务器时钟变动，暂时无法保存规则")
        version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM rules").fetchone()[0]
        db.execute("INSERT INTO rules VALUES(?,?,?)", (version, earliest, json.dumps(clean, ensure_ascii=False)))
    return {"version": version, "effective": earliest}


def _rules(db, day: str):
    row = db.execute("SELECT * FROM rules WHERE effective_day<=? ORDER BY effective_day DESC, version DESC LIMIT 1", (day,)).fetchone()
    return row["version"], json.loads(row["data"])


def _source(db, key, name, url, channel, cohort, language, region, at):
    db.execute("""INSERT INTO sources(key,name,url,channel,cohort,language,region,enabled_at) VALUES(?,?,?,?,?,?,?,?)
       ON CONFLICT(key) DO UPDATE SET name=excluded.name,url=excluded.url""",
       (key, name, url, channel, cohort, language, region, at))


def _observe(db, *, source, cohort, identity, title, url, summary, publisher, published, observed, cutoff=7):
    if not title or not published:
        return 0, 0
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
            source_day = date.fromisoformat(published)
            age = (observed.astimezone(ZONE).date() - source_day).days
            if not 0 <= age <= cutoff:
                return 0, 0
            day, published_display = published, published
        else:
            parsed = datetime.fromisoformat(published.replace("Z", "+00:00"))
            if parsed.tzinfo is None or not observed - timedelta(days=cutoff) <= parsed <= observed + timedelta(minutes=5):
                return 0, 0
            day, published_display = day_of(parsed), now_text(parsed)
        url = _safe_url(url)
    except (AttributeError, TypeError, ValueError):
        return 0, 0
    if not url:
        return 0, 0
    title = clean_text(title)[:480]
    article = hash_text(url.split("://", 1)[1])
    identity = hash_text(identity[:1500]) if identity else article
    if db.execute("SELECT 1 FROM observations WHERE src=? AND (identity=? OR article=?)",
                  (source, identity, article)).fetchone():
        return 0, 0
    version, rule = _rules(db, day)
    label = classify(title, summary or "", rule, source, cohort)
    if source == "europe-pmc" and "/article/PPR/" in url:
        label["stage"] = "preprint"
    relevant = label["relevant"]
    if not relevant and cohort != "fixed":
        return 0, 0
    exact, signature = _title_signature(title)
    db.execute("""INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (source, identity, article, exact, signature, day, published_display, now_text(observed),
                cohort, version, relevant, title if relevant else "", url if relevant else "",
                clean_text(publisher)[:140] if relevant else "",
                json.dumps(label["categories"], ensure_ascii=False), json.dumps(label["companies"], ensure_ascii=False),
                label["tone"], label["stage"], label["event"], label["event_tag"]))
    return 1, relevant


def _mark_hour(db, key, at: datetime, ok: bool):
    hour = at.astimezone(ZONE).strftime("%Y-%m-%dT%H")
    db.execute("""INSERT INTO hourly VALUES(?,?,?,?)
        ON CONFLICT(src,hour) DO UPDATE SET ok=MAX(ok,excluded.ok)""", (key, hour, hour[:10], int(ok)))


def project_news(db, now: datetime, *, news_path=None) -> None:
    target = news_path or database.DATABASE_PATH
    if not target.is_file():
        return
    with closing(sqlite3.connect(Path(target).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as news:
        news.row_factory = sqlite3.Row
        point = db.execute("SELECT value FROM meta WHERE key='news_cursor'").fetchone()
        cursor = int(point[0]) if point else 0
        high = news.execute("SELECT COALESCE(MAX(rowid),0) FROM evidence").fetchone()[0]
        if cursor > high:
            cursor = 0
        owner_anchors = _rules(db, day_of(now))[1]["anchors"]
        # Repeated pulls cannot re-add a news row. IDs are durable independently
        # of the source database's short evidence retention and restarts.
        rows = news.execute("""SELECT e.rowid AS seq, e.source_item_id,e.title,e.url,e.published_at,e.publisher_name,
          e.fetched_at,s.key,s.name,s.url AS source_url, COALESCE(i.summary,'') AS summary
          FROM evidence e JOIN sources s ON s.id=e.source_id
          LEFT JOIN item_evidence ie ON ie.evidence_id=e.id LEFT JOIN items i ON i.id=ie.item_id
          WHERE e.rowid>? ORDER BY e.rowid LIMIT ?""", (cursor, MAX_BODY_RECORDS)).fetchall()
        novel = Counter()
        matched = Counter()
        at = now_text(now)
        for row in rows:
            key = row["key"]
            cohort = "fixed" if key in EXISTING_FIXED else "expanded"
            if cohort != "fixed" and not classify(row["title"], row["summary"],
                    {"anchors": [], "categories": {}}, key, cohort)["relevant"]:
                # Owner rules may make an unrecognized headline relevant.
                if not owner_anchors:
                    continue
            language, region = EXISTING_FIXED.get(key, ("", ""))
            _source(db, key, row["name"], _safe_url(row["source_url"]) or "", "instant-ai", cohort, language, region, at)
            added, related = _observe(db, source=key, cohort=cohort, identity=row["source_item_id"] or "",
                                      title=row["title"], url=row["url"], summary=row["summary"], publisher=row["publisher_name"],
                                      published=row["published_at"], observed=now)
            novel[key] += added
            matched[key] += related
        if rows:
            db.execute("INSERT OR REPLACE INTO meta VALUES('news_cursor',?)", (str(rows[-1]["seq"]),))
        for key in novel:
            db.execute("UPDATE sources SET seen=COALESCE(seen,0)+?,relevant=COALESCE(relevant,0)+? WHERE key=?",
                       (novel[key], matched[key], key))
        for row in news.execute("SELECT * FROM sources"):
            if row["key"] in EXISTING_FIXED:
                language, region = EXISTING_FIXED[row["key"]]
                _source(db, row["key"], row["name"], row["url"], "instant-ai", "fixed", language, region, at)
            checked, success = row["last_attempt_at"], row["last_success_at"]
            if checked:
                error = "暂停" if not row["enabled"] else "原采集器来源失效" if row["last_error"] else None
                db.execute("UPDATE sources SET checked=?,last_ok=?,error=? WHERE key=? AND channel='instant-ai'",
                           (checked, success, error, row["key"]))
        # The existing collection manifests hold actual attempts including
        # conditional 304 responses. No second fetch to the original publisher.
        for run in news.execute("SELECT started_at,details_json FROM collection_runs WHERE started_at>=? AND status<>'running'",
                                (now_text(now - timedelta(days=3)),)):
            dt = datetime.fromisoformat(run["started_at"])
            for result in json.loads(run["details_json"] or "[]"):
                key = result.get("key")
                if key in EXISTING_FIXED:
                    _mark_hour(db, key, dt, result.get("status") in {"ok", "not_modified"})


def _shared_snapshot(db, key, title, payload, now):
    """Bucket by upstream observation time, even when pulled after midnight."""
    name = title + "热榜 · 第三方快照"
    at = now_text(now)
    _source(db, key, name, topic_platforms.SNAPSHOT, "hotlist", "external", "zh", "中国", at)
    try:
        when, rows = topic_platforms._board_data(payload, key, int(now.timestamp()))
        seen = datetime.fromtimestamp(when, UTC)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, topic_platforms.Unavailable) as exc:
        issue = str(exc) if isinstance(exc, topic_platforms.Unavailable) else "榜单时间或格式异常"
        _mark_hour(db, key, now, False)
        db.execute("UPDATE sources SET checked=?,error=? WHERE key=?", (at, issue, key))
        return
    _mark_hour(db, key, seen, True)
    hour = seen.astimezone(ZONE).strftime("%Y-%m-%dT%H")
    if key == DOUYIN_BOARD:
        # Preserve short-lived changes between hourly checks. The upstream timestamp, never
        # a local read time, identifies each edition. Leave a legacy hourly bucket intact.
        active = db.execute("SELECT value FROM meta WHERE key='douyin_heat_from'").fetchone()
        if active and hour[:10] >= active[0] and not db.execute(
                "SELECT 1 FROM hotlist_snapshots WHERE src=? AND hour=?", (key, hour)).fetchone():
            hour = seen.astimezone(ZONE).strftime("%Y-%m-%dT%H:%M:%S")
    inserted = db.execute("INSERT OR IGNORE INTO hotlist_snapshots VALUES(?,?,?,?)",
                          (key, hour, hour[:10], len(rows))).rowcount
    if inserted:
        _, rule = _rules(db, hour[:10])
        hits = [(key, hour, hour[:10], hash_text(url), rank, label, url)
                for label, url, rank in rows if classify(label, "", rule, key, "external")["relevant"]]
        db.executemany("INSERT OR IGNORE INTO hotlist VALUES(?,?,?,?,?,?,?)", hits)
        if key == DOUYIN_BOARD and hits:
            # The publisher's hot value is an independent observation, never a post count.
            board = next(b for b in payload["boards"] if isinstance(b, dict) and b.get("platform") == "douyin")
            values = {entry["url"]: entry.get("hot") for entry in board["items"][:100]}
            for _, _, _, item, _, _, url in hits:
                value = values.get(url)
                if type(value) is int and 0 <= value < 2**63:
                    db.execute("INSERT OR IGNORE INTO hotlist_values VALUES(?,?,?,?)", (key, hour, item, value))
        db.execute("""UPDATE sources SET seen=COALESCE(seen,0)+?,relevant=COALESCE(relevant,0)+?
                      WHERE key=?""", (len(rows), len(hits), key))
    db.execute("""UPDATE sources SET checked=?,last_ok=MAX(COALESCE(last_ok,''),?),error=NULL
                  WHERE key=?""", (at, now_text(seen), key))


def project_topics(db, now, topic_path):
    changed = set()
    if not topic_path.is_file():
        return changed
    with closing(sqlite3.connect(topic_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as topics:
        topics.row_factory = sqlite3.Row
        snapshot = topics.execute("SELECT body FROM social_cache WHERE key='hot_snapshot'").fetchone()
        if snapshot:
            try:
                payload = json.loads(snapshot[0])
            except (ValueError, TypeError):
                payload = {}
            for key, name in topic_platforms.BOARDS.items():
                _shared_snapshot(db, key, name, payload, now)
        # A usable cached edition can coexist with a failed network check.
        if topics.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='channel_health'").fetchone():
            for key, name in topic_platforms.BOARDS.items():
                receipt = topics.execute("SELECT state,finished FROM channel_health WHERE id=?", (key,)).fetchone()
                if not (receipt and receipt["finished"] and receipt["state"] in {"failed","limited","offline"}):
                    continue
                _source(db, key, name + "热榜 · 第三方快照", topic_platforms.SNAPSHOT,
                        "hotlist", "external", "zh", "中国", now_text(now))
                checked = datetime.fromtimestamp(receipt["finished"], UTC)
                _mark_hour(db, key, checked, False)
                issue = "上游限流" if receipt["state"] == "limited" else "最近一次热榜获取失败"
                db.execute("UPDATE sources SET checked=?,error=? WHERE key=?", (now_text(checked), issue, key))
        # Only public headlines cross the boundary. Never persist the owner's search terms.
        cursor = db.execute("SELECT value FROM meta WHERE key='topic_cursor'").fetchone()
        since = int(cursor[0]) if cursor else 0
        last = int(now.timestamp()) - 3 * topic_news.DAY
        channels = set()
        rows = topics.execute("""SELECT * FROM headlines WHERE seen>=? AND published>=?
                              AND source NOT IN ('archive','hn') ORDER BY seen""", (max(last, since), last))
        for row in rows:
            since = max(since, row["seen"])
            key = row["source"]
            if key not in topic_news.CHANNELS:
                continue
            if any(name.lower() in {"q", "query", "keyword", "search_query"} for name, _
                   in parse_qsl(urlsplit(row["url"]).query)):
                continue
            source = "topic-" + key
            if key not in channels:
                _source(db, source, topic_news.CHANNELS[key], "", "topic", "expanded", "多语言", "", now_text(now))
                channels.add(key)
            seen = datetime.fromtimestamp(row["seen"], UTC)
            inserted, relevant = _observe(db, source=source, cohort="expanded", identity=row["id"], title=row["title"],
                url=row["url"], summary="", publisher=row["publisher"],
                published=now_text(datetime.fromtimestamp(row["published"], UTC)), observed=seen)
            if inserted:
                changed.add(day_of(datetime.fromtimestamp(row["published"], UTC)))
            db.execute("""UPDATE sources SET last_ok=?, checked=?, seen=COALESCE(seen,0)+?,
                          relevant=COALESCE(relevant,0)+? WHERE key=?""",
                       (now_text(seen), now_text(seen), inserted, relevant, source))
        if since:
            db.execute("INSERT OR REPLACE INTO meta VALUES('topic_cursor',?)", (str(since),))
        if topics.execute("SELECT 1 FROM sqlite_master WHERE name='platform_items'").fetchone():
            robot_social.project_topics(db, topics, now, _discussion_relevant)
    return changed


def refresh_topic_results(topic_path, *, path=None, now=None):
    """Project public matches before completion. Regular ticks retry on contention."""
    now = now or datetime.now(UTC)
    if not (path or ROOT / "monitor.db").is_file():
        return
    with connect(path, write=True) as db:
        db.execute("PRAGMA busy_timeout=1200")
        db.execute("BEGIN IMMEDIATE")
        changed = project_topics(db, now, topic_path)
        if changed:
            rebuild_days(db, now, expanded_days=changed)


def blogger_evidence(day, rule, topics):
    """Only project matching, owner-visible works and dated author replies, without archiving text."""
    start = int(datetime.fromisoformat(day).replace(tzinfo=ZONE).timestamp())
    end = start + topic_news.DAY
    items = []
    with topics.open() as db:
        authors = {}
        for row in db.execute("SELECT cfg FROM jobs ORDER BY created DESC LIMIT 150"):
            for author in json.loads(row[0]).get("authors", []):
                authors.setdefault(author["id"], author["name"])
        rows = db.execute("""SELECT author, published, body FROM dy.works WHERE published>=? AND published<?
                             ORDER BY published DESC""", (start - 60 * topic_news.DAY, end))
        for row in rows:
            body = json.loads(row["body"])
            if body.get("withdrawn"):
                continue
            candidates = [(row["published"], "作品", body["text"] if body["verified"] else "")]
            candidates.extend((c["at"], "本人回复", c["text"]) for c in body["comments"] if c["own"])
            for at, kind, text in candidates:
                if not at or not start <= at < end:
                    continue
                title = body["title"] if kind == "作品" else ""
                if classify(title, text, rule, "douyin", "expanded")["relevant"]:
                    items.append(dict(author=authors.get(row["author"], row["author"]), kind=kind,
                                      at=at, title=body["title"], excerpt=text[:180], url=body["url"]))
        return {"online": topic_douyin.online(db, int(datetime.now(UTC).timestamp())),
                "items": sorted(items, key=lambda item: item["at"], reverse=True)[:80], "total": len(items)}



def _collect_feed(feed, prior, now, getter):
    url = source_url(feed, now)
    day = day_of(now)
    robots = prior.get("robot_state") if prior.get("robot_day") == day else None
    if robots is None:
        robots = int(robots_allowed(url, getter=getter))
    if not robots:
        return robots, url, {}, [], [], "robots.txt 禁止采集"
    host = urlsplit(url).hostname
    # Parameters give a new date range for pageviews on each successful run.
    snapshot = feed.channel in robot_platforms.SNAPSHOT_CHANNELS
    conditional = {} if feed.adapter in {"wikimedia", "europe-pmc"} or snapshot else {
        "etag": prior.get("etag") or "", "last_modified": prior.get("modified") or "",
    }
    response = getter(host, url, **conditional)
    if response["status"] == 304:
        if snapshot:
            raise ValueError("platform snapshot was not returned")
        return robots, url, response, [], [], None
    if response["status"] != 200:
        raise ValueError("unexpected HTTP response")
    if feed.adapter == "hn":
        # Check the related item endpoint as well as the ranking endpoint.
        if prior.get("robot_day") != day and not robots_allowed(f"https://{host}/v0/item/1.json", getter=getter):
            return 0, url, response, [], [], "robots.txt 禁止读取榜单详情"
        return robots, url, response, read_hotlist(response["body"], host, getter), [], None
    if feed.adapter == "bluesky":
        return robots, url, response, read_bluesky(response["body"]), [], None
    if feed.adapter == "baidu":
        return robots, url, response, read_baidu_hotlist(response["body"]), [], None
    if feed.adapter == "google-trends":
        return robots, url, response, robot_platforms.read_google_trends(response["body"], feed.geo), [], None
    adapter = robot_platforms.PUBLIC_SNAPSHOT_READERS.get(feed.adapter)
    if adapter:
        return robots, url, response, adapter(response["body"]), [], None
    if feed.channel == "discussion":
        items = robot_social.discussion(feed, response["body"], now)
        return robots, url, response, items, [], None
    if feed.cohort == "external":
        series = parse_series(feed, response["body"], now)
        if not series:
            raise ValueError("external response lacks a complete observation")
        return robots, url, response, [], series, None
    entries = parse_entries(feed, response["body"])
    if feed.key in INDUSTRY_KEYS and feed.adapter in {"rss", "headlines"}:
        response = dict(response, citations=robot_social.feed_links(response["body"]))
    return robots, url, response, entries, [], None


def _ingest_feeds(path, now, getter):
    at = now_text(now)
    with connect(path, write=True) as db:
        for feed in FEEDS:
            _source(db, feed.key, feed.name, feed.url, feed.channel, feed.cohort, feed.language, feed.region, at)
        states = {row["key"]: dict(row) for row in db.execute("SELECT * FROM sources")}
    due = [feed for feed in FEEDS if not states[feed.key]["next_at"] or states[feed.key]["next_at"] <= at]
    if not due:
        return

    # Limit same-host concurrency and parse each URL against the same policy.
    hosts = defaultdict(list)
    for feed in due:
        hosts[urlsplit(feed.url).hostname].append(feed)

    def visit_host(group):
        cache = {}

        def limited(host, url, **kwargs):
            if not url.endswith("/robots.txt"):
                return getter(host, url, **kwargs)
            if host not in cache:
                try:
                    cache[host] = getter(host, url, **kwargs)
                except HTTPError as exc:
                    if exc.code not in (404, 410):
                        raise
                    # Same missing-policy response as the robots_allowed guard.
                    exc.close()
                    cache[host] = exc
            if isinstance(cache[host], HTTPError):
                raise cache[host]
            return cache[host]

        batch = []
        deferred = None
        resume = None
        for feed in group:
            if deferred:
                batch.append((feed, None, deferred, resume))
                continue
            try:
                result = _collect_feed(feed, states[feed.key], now, limited)
                batch.append((feed, result, "", None))
            except HTTPError as error:
                with error:
                    headers = {k.lower(): v for k, v in (error.headers or {}).items()}
                    if error.code in (403, 429):
                        deferred = f"同站 HTTP {error.code}，暂缓请求"
                        waits = [int(headers.get("retry-after", "0"))] if re.fullmatch(
                            r"[0-9]{1,7}", headers.get("retry-after", "")) else []
                        reset = headers.get("x-ratelimit-reset", "")
                        if re.fullmatch(r"[0-9]{10}", reset):
                            waits.append(int(reset) - int(now.timestamp()) + 5)
                        if waits or error.code == 429:
                            resume = now + timedelta(seconds=min(86400, max([900, *waits])))
                    batch.append((feed, None, f"HTTP {error.code}", resume))
            except (OSError, ValueError, TypeError, KeyError, SyntaxError, AttributeError, OverflowError) as error:
                batch.append((feed, None, type(error).__name__, None))
        return batch

    with ThreadPoolExecutor(max_workers=3) as executor:
        results = [item for batch in executor.map(visit_host, hosts.values()) for item in batch]
    with connect(path, write=True) as db:
        for feed, result, failure, resume in results:
            prior = states[feed.key]
            if result:
                robots, url, response, entries, rows, failure = result
                db.execute("UPDATE sources SET robot_day=?,robot_state=? WHERE key=?", (day_of(now), robots, feed.key))
            else:
                url, response, entries, rows = feed.url, {}, [], []
            _mark_hour(db, feed.key, now, not failure)
            seen = related = 0
            if not failure and response["status"] == 200:
                if feed.channel in robot_platforms.SNAPSHOT_CHANNELS:
                    hour = now.astimezone(ZONE).strftime("%Y-%m-%dT%H")
                    _, rule = _rules(db, day_of(now))
                    snapshot_added = db.execute("INSERT OR IGNORE INTO hotlist_snapshots VALUES(?,?,?,?)",
                                                (feed.key, hour, day_of(now), len(entries))).rowcount
                    if snapshot_added:
                        seen = len(entries)
                        for rank, item_id, title, item_url in entries:
                            if classify(title, "", rule, feed.key, feed.cohort)["relevant"]:
                                related += db.execute("INSERT OR IGNORE INTO hotlist VALUES(?,?,?,?,?,?,?)",
                                    (feed.key, hour, day_of(now), item_id, rank, title, item_url)).rowcount
                    entries = []
                if feed.channel == "discussion":
                    related = seen = robot_social.save_posts(db, feed.platform, feed.key, entries, now)
                    entries = []
                cutoff = (INDUSTRY_DAYS if feed.key in INDUSTRY_KEYS else
                          {"ifr": 365, "github": 120, "europe-pmc": 30}.get(feed.adapter, 7))
                publisher = "IEEE Spectrum 全栏目" if feed.key == "spectrum-robot" else feed.name
                if feed.key.startswith("ofweek-"):
                    publisher = "OFweek 机器人网"
                for item in entries:
                    inserted, matched = _observe(db, source=feed.key, cohort=feed.cohort, identity=item.source_item_id,
                        title=item.title, url=item.url, summary=item.summary, publisher=publisher,
                        published=item.published_at, observed=now, cutoff=cutoff)
                    seen += inserted
                    related += matched
                    links = response.get("citations", {}).get(item.url)
                    if links:
                        original = db.execute("SELECT url,title,day FROM observations WHERE src=? AND url=? AND relevant=1",
                                              (feed.key, _safe_url(item.url))).fetchone()
                        if original:
                            robot_social.save_references(db, links, *original, at, feed.key)
                for day, metric, value in rows:
                    db.execute("INSERT OR IGNORE INTO series VALUES(?,?,?,?,?,?)",
                               (feed.key, day, metric, value, at, url))
            failures = prior["failures"] + 1 if failure else 0
            retry = min(1440, max(feed.minutes, 10 * 2 ** min(failures, 7)))
            next_at = now + timedelta(minutes=retry if failure else feed.minutes)
            if resume:
                next_at = max(resume, now + timedelta(minutes=min(1440, 10 * 2 ** min(failures, 7))))
            if not failure and feed.channel in robot_platforms.SNAPSHOT_CHANNELS:
                next_at = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            headers = {k.lower(): v for k, v in response.get("headers", {}).items()}
            db.execute("""UPDATE sources SET checked=?,last_ok=COALESCE(?,last_ok),next_at=?,failures=?,error=?,
                   seen=COALESCE(seen,0)+?,relevant=COALESCE(relevant,0)+?,etag=?,modified=? WHERE key=?""",
                (at, None if failure else at, now_text(next_at),
                 failures, failure, seen, related, headers.get("etag") or prior["etag"],
                 headers.get("last-modified") or prior["modified"], feed.key))


def _groups(rows):
    """Group article variants within a date. Distinct event grouping happens later."""
    groups = []
    links = {}
    titles = {}
    bands = defaultdict(set)
    for row in rows:
        signature = row["signature"]
        pieces = [signature[i:i+32] for i in range(0, len(signature), 32)]
        match_id = links.get(row["article"])
        if match_id is None and signature:
            match_id = titles.get(row["title_hash"])
        if match_id is None and pieces:
            candidates = set().union(*(bands.get((index, key), set()) for index, key in enumerate(pieces)))
            scores = Counter()
            for candidate in sorted(candidates)[:80]:
                other = groups[candidate][0]["signature"]
                if other:
                    score = sum(signature[i:i+8] == other[i:i+8] for i in range(0, len(signature), 8))
                    if score >= 20:
                        scores[candidate] = score
            if scores:
                match_id = max(scores, key=scores.get)
        if match_id is None:
            match_id = len(groups)
            groups.append([])
            for index, key in enumerate(pieces):
                bands[index, key].add(match_id)
        groups[match_id].append(row)
        links[row["article"]] = match_id
        titles[row["title_hash"]] = match_id
    return groups


def _summarize(rows, *, scope):
    groups = _groups(rows)
    related = []
    for group in groups:
        candidates = [r for r in group if r["relevant"]]
        if candidates:
            related.append(next((r for r in candidates if r["stage"] == "verified_release"), candidates[0]))
    events = Counter(row["event_tag"] or row["article"] for row in related)
    tones = Counter(row["tone"] for row in related)
    stages = Counter(row["stage"] for row in related)
    categories, companies, regions = Counter(), Counter(), Counter()
    for row in related:
        categories.update(json.loads(row["categories"]))
        companies.update(json.loads(row["companies"]))
    for group in groups:
        regions.update({row["region"] for row in group if row["relevant"] and row["region"]})
    raw_related = sum(row["relevant"] for row in rows)
    return {
        "scope": scope, "raw": raw_related, "effective": len(related), "events": len(events),
        "spread": len({(row["publisher"] or row["src"], row["article"]) for row in rows if row["relevant"]}),
        "denominator": len(groups) if scope == "fixed" else None,
        "share": round(100 * len(related) / len(groups), 5) if groups and scope == "fixed" else None,
        "positive": tones["positive"], "neutral": tones["neutral"], "negative": tones["negative"],
        "risk": sum(row["event"] == "risk" for row in related), "preprints": stages["preprint"],
        "verified_releases": stages["verified_release"], "commercial_claims": stages["commercial_claim"],
        "verified_industry_reports": stages["verified_industry_report"],
        "expectations": stages["expectation"], "categories": dict(categories), "companies": dict(companies), "regions": dict(regions),
    }


def _coverage(db, day, started, *, minimum=20):
    by_source = defaultdict(list)
    for row in db.execute("SELECT src,hour FROM hourly WHERE day=? AND ok=1", (day,)):
        by_source[row[0]].append(int(row[1][-2:]))
    return (day > day_of(datetime.fromisoformat(started))) and all(
        len(by_source[key]) >= minimum and min(by_source[key]) <= 1 and max(by_source[key]) >= 22
        for key in FIXED_KEYS
    )


def rebuild_days(db, now, *, expanded_days=None):
    today = now.astimezone(ZONE).date()
    started = db.execute("SELECT value FROM meta WHERE key='started'").fetchone()[0]
    earliest = today - timedelta(days=7)
    dates = {(earliest + timedelta(days=i)).isoformat() for i in range(8)}
    # Give dated professional and specialist news archives their own provenance and actual read
    # time. Their coverage never populates the comparable news baseline.
    dates.update(row[0] for row in db.execute("""SELECT DISTINCT o.day FROM observations o
        LEFT JOIN days d ON d.day=o.day AND d.cohort=o.cohort
        WHERE o.cohort IN ('professional','expanded') AND o.day<? AND (d.day IS NULL OR o.seen>d.observed_at)""", (earliest.isoformat(),)))
    for day in sorted(dates if expanded_days is None else expanded_days):
        rows = db.execute("""SELECT o.*, s.region FROM observations o JOIN sources s ON o.src=s.key
            WHERE day=? ORDER BY published,src,identity""", (day,)).fetchall()
        scopes = ("fixed", "expanded", "professional", "search") if expanded_days is None else ("expanded",)
        for scope in scopes:
            group = [r for r in rows if r["cohort"] in ({"fixed", "expanded"} if scope == "expanded" else {scope})]
            received = db.execute("""SELECT 1 FROM hourly h JOIN sources s ON s.key=h.src
                WHERE h.day=? AND h.ok=1 AND s.cohort=? LIMIT 1""", (day, scope)).fetchone()
            if not group and not received:
                continue
            version, _ = _rules(db, day)
            summary = _summarize(group, scope=scope)
            coverage = "complete" if scope == "fixed" and _coverage(db, day, started) and day < today.isoformat() else (
                "live" if day == today.isoformat() else "partial")
            if scope != "fixed" and day < today.isoformat() and received:
                coverage = "observed"
            summary.update(day=day, state=coverage, version=version, sample=FIXED_VERSION if scope == "fixed" else scope)
            payload = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            changed = db.execute("""INSERT INTO days VALUES(?,?,?,?)
                ON CONFLICT(day,cohort) DO UPDATE SET observed_at=excluded.observed_at,payload=excluded.payload
                WHERE days.payload<>excluded.payload""", (day, scope, now_text(now), payload)).rowcount
            if changed:
                db.execute("INSERT OR REPLACE INTO day_versions VALUES(?,?,?,?)", (day, scope, now_text(now), payload))


def backup(path: Path | None, now: datetime):
    target = path or ROOT / "monitor.db"
    directory = target.parent / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    final = directory / (day_of(now) + ".db")
    if final.exists():
        return
    temporary = directory / (final.name + ".tmp")
    with connect(path) as source:
        if source is None:
            return
        dest = sqlite3.connect(temporary)
        try:
            source.backup(dest)
            if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("robot backup validation failed")
        finally:
            dest.close()
    temporary.chmod(0o600)
    temporary.replace(final)
    for old in sorted(directory.glob("????-??-??.db"), reverse=True)[3:]:
        old.unlink()


def tick(*, path=None, now=None, news_path=None, getter=fetch):
    if not POLL_LOCK.acquire(blocking=False):
        return
    try:
        now = now or datetime.now(UTC)
        initialize(path, now=now)
        with connect(path, write=True) as db:
            project_news(db, now, news_path=news_path)
        try:
            topic_path = (news_path or database.DATABASE_PATH).with_name("topic_monitor.db")
            if path is None or news_path is not None:
                with connect(path, write=True) as db:
                    project_topics(db, now, topic_path)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, OverflowError):
            LOG.warning("Topic evidence temporarily unavailable")
        _ingest_feeds(path, now, getter)
        try:
            robot_social.update_accounts(connect, path, ROOT, now, _discussion_relevant)
        except (OSError, sqlite3.Error, ValueError, TypeError):
            LOG.warning("Social account sample deferred")
        with connect(path, write=True) as db:
            rebuild_days(db, now)
            db.execute("INSERT OR REPLACE INTO meta VALUES('last_tick',?)", (now_text(now),))
        try:
            robot_opinion.update(connect, path=path, now=now, getter=getter, relevant=_discussion_relevant)
        except (sqlite3.Error, OSError):
            LOG.exception("robot discussion update failed")
        backup(path, now)
        if path is None:
            from . import robot_gpt
            robot_gpt.backup(now)
    finally:
        POLL_LOCK.release()


def run_monitor(*, stop_event=None):
    stop = stop_event or threading.Event()
    while not stop.is_set():
        try:
            tick()
        except Exception:
            LOG.exception("Robot monitor cycle failed")
        stop.wait(900)


def _scope_heat(day: str, points: dict) -> float | None:
    current = points.get(day)
    if not current or current["state"] != "complete" or current["share"] is None:
        return None
    dates = [(date.fromisoformat(day) - timedelta(days=i)).isoformat() for i in range(1, 29)]
    prior = [points.get(d) for d in dates]
    if any(not p or p["state"] != "complete" or p["denominator"] < 20 or p["share"] is None
           or p["version"] != current["version"] or p["sample"] != current["sample"] for p in prior):
        return None
    base = sum(p["share"] for p in prior) / 28
    if base < 0.1 or current["denominator"] < 20:
        return None
    return round(current["share"] / base * 100, 2)


def _growth(day: str, points: dict, n: int) -> float | None:
    """Compare two equally long, fully observed and compatible windows."""
    d = date.fromisoformat(day)
    rows = [points.get((d - timedelta(days=i)).isoformat()) for i in range(2*n)]
    if not rows[0] or any(not row or row["state"] != "complete"
          or row["version"] != rows[0]["version"] or row["sample"] != rows[0]["sample"] for row in rows):
        return None
    recent = sum(row["effective"] for row in rows[:n])
    base = sum(row["effective"] for row in rows[n:])
    return round(100 * (recent / base - 1), 2) if base >= max(3, n) else None


def _rank_trends(day: str, points: dict, field: str):
    end = date.fromisoformat(day)
    rows = [points.get((end - timedelta(days=n)).isoformat()) for n in range(14)]
    if not rows[0] or any(not row or row["state"] != "complete" or row["version"] != rows[0]["version"]
                          or row["sample"] != rows[0]["sample"] for row in rows):
        return {}
    earlier, latest = Counter(), Counter()
    for row in rows[:7]:
        latest.update(row[field])
    for row in rows[7:]:
        earlier.update(row[field])
    return {key: {"count": count, "growth": round(100*(count / earlier[key] - 1),2) if earlier[key] >= 3 else None}
            for key, count in latest.most_common(20)}


def _activity_series(fixed, snapshots, source_keys, today, *, douyin_from=None):
    """One point per date, using observed proportions in both samples."""
    by_day = defaultdict(dict)
    for row in snapshots:
        if row["src"] == DOUYIN_BOARD and (not douyin_from or row["day"] < douyin_from):
            continue
        if row["src"] in source_keys and row["hours"] > 0 and row["slots"] and row["observations"] is not None:
            by_day[row["day"]][row["src"]] = row

    points = []
    for day in sorted(set(fixed) | set(by_day) | {today}):
        news = fixed.get(day, {})
        denominator = news.get("denominator") or 0
        news_share = news.get("share") if denominator > 0 else None
        platforms = by_day.get(day, {})
        with_douyin = DOUYIN_BOARD in source_keys and bool(douyin_from and day >= douyin_from)
        expected = len(source_keys) - int(DOUYIN_BOARD in source_keys and not with_douyin)
        platform_share = (sum(100 * row["observations"] / row["slots"] for row in platforms.values())
                          / len(platforms) if platforms else None)
        value = round((news_share + platform_share) / 2, 2) if news_share is not None and platform_share is not None else None
        complete = (news.get("state") == "complete" and len(platforms) == expected
                    and all(row["hours"] >= 20 for row in platforms.values()))
        state = ("missing" if value is None else "live" if day == today else "complete" if complete else "partial")
        points.append({"day": day, "value": value, "state": state, "news_share": news_share,
                       "news_count": news.get("effective") if news_share is not None else None,
                       "news_total": denominator if news_share is not None else None,
                       "platform_share": round(platform_share, 4) if platform_share is not None else None,
                       "platform_count": len(platforms), "platform_total": expected,
                       "cohort": "v2" if with_douyin else "v1"})
    return points


def view(days: int, *, path=None, now=None):
    now = now or datetime.now(UTC)
    today = day_of(now)
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    if days not in {0, 7, 20, 30, 90, 182, 365}:
        raise ValueError("不支持的统计范围")
    start = (date.fromisoformat(today) - timedelta(days=days-1)).isoformat() if days else "0001-01-01"
    extended = ((date.fromisoformat(start) - timedelta(days=70)).isoformat() if days else start)
    with connect(path) as db:
        if db is None:
            return {"state": "starting", "today": today}
        metadata = dict(db.execute("SELECT key,value FROM meta").fetchall())
        version, rules = _rules(db, today)
        rule_history = [{"version": row["version"], "effective": row["effective_day"],
                         "data": json.loads(row["data"])} for row in db.execute(
                         "SELECT * FROM rules ORDER BY version DESC LIMIT 10")]
        today_points = {}
        by_scope = defaultdict(dict)
        for row in db.execute("SELECT * FROM days WHERE day>=? ORDER BY day", (extended,)):
            point = {**json.loads(row["payload"]), "as_of": row["observed_at"]}
            by_scope[row["cohort"]][point["day"]] = point
            if point["day"] == today:
                today_points[row["cohort"]] = point
        fixed = by_scope["fixed"]
        for day, point in fixed.items():
            point["heat"] = _scope_heat(day, fixed)
        series = {scope: [point for day, point in values.items() if day >= start]
                  for scope, values in by_scope.items()}
        sources = []
        for row in db.execute("SELECT * FROM sources WHERE key!='efunds-159530' ORDER BY cohort,key"):
            source = {key: row[key] for key in ("key","name","url","channel","cohort","language","region",
                                                "enabled_at","checked","last_ok","next_at","error","seen","relevant")}
            if row["error"] == "暂停":
                source["state"] = "paused"
            elif row["error"]:
                source["state"] = "error"
            elif not row["last_ok"]:
                source["state"] = "pending"
            else:
                overdue = (datetime.fromisoformat(row["next_at"]) + timedelta(minutes=30)
                           if row["next_at"] else datetime.fromisoformat(row["last_ok"]) + timedelta(hours=2))
                source["state"] = "stale" if overdue < now else "ok"
            ratio = db.execute("SELECT COUNT(*) AS total,SUM(ok) AS ok FROM hourly WHERE src=? AND day>=?",
                (row["key"], (date.fromisoformat(today) - timedelta(days=6)).isoformat())).fetchone()
            source["success_rate"] = round(100 * ratio[1] / ratio[0], 1) if ratio[0] else None
            source["unit"] = "最近七天有记录的小时"
            sources.append(source)
        snapshots = db.execute("SELECT 1 FROM sqlite_master WHERE name='hotlist_snapshots' AND type='table'").fetchone()
        hot_details = [dict(row) for row in db.execute("""SELECT h.src,s.name,h.title,h.url,MIN(h.rank) AS best_rank,
            COUNT(DISTINCT substr(h.hour,1,13)) AS hours FROM hotlist h JOIN sources s ON s.key=h.src AND s.channel='hotlist'
            JOIN hotlist_snapshots f ON f.src=h.src AND f.hour=h.hour WHERE h.day=?
            GROUP BY h.src,h.item ORDER BY best_rank LIMIT 12""", (today,))] if snapshots else []
        hot_platforms = []
        if snapshots:
            hot_platforms = [dict(row) for row in db.execute("""WITH checks AS (
                 SELECT h.src,h.day,s.channel AS kind,COUNT(*) AS tries FROM hourly h JOIN sources s ON s.key=h.src
                 WHERE h.day>=? AND s.channel IN (?,?,?) GROUP BY h.src,h.day
             ), editions AS (
                 SELECT src,day,hour,slots,COUNT(*) OVER (PARTITION BY src,substr(hour,1,13)) AS per_hour
                 FROM hotlist_snapshots WHERE day>=?
             ), coverage AS (
                 SELECT src,day,COUNT(DISTINCT substr(hour,1,13)) AS hours,SUM(slots) AS slots,
                        COUNT(*) AS samples,MAX(hour) AS last_sample
                 FROM editions GROUP BY src,day
             ), scores AS (
                 SELECT h.src,h.day,COUNT(*) AS observations,COUNT(DISTINCT h.item) AS topics,
                     MIN(NULLIF(h.rank,0)) AS best_rank,
                     ROUND(SUM(CASE WHEN h.rank>0 THEN 1.0/h.rank/f.per_hour END),4) AS score
                 FROM hotlist h JOIN editions f ON h.src=f.src AND h.hour=f.hour
                 WHERE h.day>=? GROUP BY h.src,h.day
             )
             SELECT c.src,c.day,c.kind,c.tries AS checks,COALESCE(f.hours,0) AS hours,f.samples,f.last_sample,f.slots,
                    CASE WHEN f.hours>0 THEN COALESCE(s.topics,0) END AS topics,
                    CASE WHEN f.hours>0 THEN COALESCE(s.observations,0) END AS observations,
                    CASE WHEN f.hours>0 AND c.kind='hotlist' THEN COALESCE(s.score,0) END AS score,s.best_rank
             FROM checks c LEFT JOIN coverage f ON f.src=c.src AND f.day=c.day
             LEFT JOIN scores s ON s.src=c.src AND s.day=c.day ORDER BY c.day,c.src""",
                 (start, *robot_platforms.SNAPSHOT_CHANNELS, start, start))]
        source_index = {row["key"]: row for row in sources}
        platform_sources = [
            {"key": feed.key, "name": feed.name, "label": feed.platform or feed.name, "url": feed.url,
             "composite": True, "kind": feed.channel, "scope": feed.scope, "region": feed.region,
             **{key: source_index.get(feed.key, {}).get(key) for key in ("checked", "last_ok", "error", "state")}}
            for feed in FEEDS if feed.channel in robot_platforms.SNAPSHOT_CHANNELS]
        douyin_from = metadata.get("douyin_heat_from")
        for key, name in topic_platforms.BOARDS.items():
            douyin = key == DOUYIN_BOARD
            if douyin or key in source_index:
                platform_sources.append(dict(key=key, name=name + "热榜 · 第三方快照",
                    label="抖音热榜" if douyin else name + " · 第三方", url=topic_platforms.SNAPSHOT,
                    composite=douyin, composite_from=douyin_from if douyin else None, kind="hotlist",
                    scope="第三方公开热榜 · 各期实际榜位，非全站发帖量" if douyin else "公开榜单快照 · 补充样本",
                    region="中国", **{field: source_index.get(key, {}).get(field)
                                     for field in ("state", "checked", "last_ok", "error")}))
        order = {"baidu-top": 0, "toutiao-top": 1, DOUYIN_BOARD: 2}
        platform_sources.sort(key=lambda source: order.get(source["key"], 3))
        composite_keys = {source["key"] for source in platform_sources if source["composite"]}
        restricted_sources = [{"key": key, "name": name, "url": url, "reason": reason}
                              for key, name, url, reason in robot_platforms.SOURCES_REQUIRING_ACCESS]
        restricted_sources.extend(robot_social.coverage(db))
        hotlist = {}
        for row in hot_platforms:
            if row["kind"] != "hotlist" or not row["hours"]:
                continue
            point = hotlist.setdefault(row["day"], {"day": row["day"], "observations": 0, "topics": 0,
                                                   "platforms": 0, "best_rank": None, "score": 0, "hours": 0})
            for metric in ("observations", "topics", "score", "hours"):
                point[metric] += row[metric]
            point["platforms"] += 1
            if row["best_rank"] is not None:
                point["best_rank"] = min(point["best_rank"] or row["best_rank"], row["best_rank"])
            if row["hours"] < 20:
                point["partial"] = True
        expected = sum(source["kind"] == "hotlist" for source in platform_sources)
        for point in hotlist.values():
            point["partial"] = point.get("partial", False) or point["platforms"] < expected
            point["score"] = round(point["score"], 4)
        external = [dict(row) for row in db.execute(
            "SELECT * FROM series WHERE src!='efunds-159530' AND day>=? ORDER BY day,src,metric", (start,))]
        local_dates = [day for day in fixed if day < today and fixed[day]["heat"] is not None]
        last = max(local_dates, default=None)
        hot_alert = ({"day": last, "heat": fixed[last]["heat"], "baseline": 100, "threshold": rules["warning"]}
                    if last and fixed[last]["heat"] >= rules["warning"] else None)
        highlights = evidence(today, path=path, now=now, conn=db)["items"][:8]
        last_tick = metadata.get("last_tick")
        state = ("starting" if not last_tick else "stale"
                 if now - datetime.fromisoformat(last_tick) > timedelta(minutes=45) else "ok")
        activity = _activity_series({day: point for day, point in fixed.items() if day >= start},
                                    hot_platforms, composite_keys, today, douyin_from=douyin_from)
        return {"state": state, "today": today, "activity": activity,
                "started": metadata.get("started"), "last_tick": metadata.get("last_tick"),
                "fixed_version": FIXED_VERSION, "fixed_sources": sorted(FIXED_KEYS),
                "version": version, "rules": rules, "rule_history": rule_history,
                "today_points": today_points, "series": series, "external": external, "sources": sources,
                "hotlist": [hotlist[day] for day in sorted(hotlist)], "hot_details": hot_details,
                "hot_platforms": hot_platforms, "opinion": robot_opinion.snapshot(db, start),
                "platform_sources": platform_sources, "restricted_platforms": restricted_sources,
                "youtube_configured": robot_youtube.configured(),
                "highlights": highlights, "heat_alert": hot_alert, "latest_heat": fixed[last] if last else None,
                "growth": {str(n): _growth(yesterday, fixed, n) for n in (1,7,20,30)},
                "rank_trends": {field: _rank_trends(yesterday, fixed, field) for field in ("categories", "companies")}}


def evidence(day: str, *, path=None, now=None, conn=None, offset=0, cohort="all"):
    now = now or datetime.now(UTC)
    d = date.fromisoformat(day)
    if d.isoformat() != day or d > now.astimezone(ZONE).date() or not 0 <= offset <= 10_000:
        raise ValueError("无效的日期或分页")
    if cohort not in {"all", "fixed", "expanded", "professional", "search"}:
        raise ValueError("无效的来源范围")
    counts = dict.fromkeys(("fixed", "expanded", "professional", "search"), 0)
    if conn is None:
        with connect(path) as db:
            if db is None:
                return {"items": [], "total": 0, "offset": offset, "counts": counts}
            db.execute("BEGIN")
            return evidence(day, now=now, conn=db, offset=offset, cohort=cohort)
    counts.update(conn.execute("""SELECT cohort, count(*) FROM observations
        WHERE day=? AND relevant=1 GROUP BY cohort""", (day,)))
    total = sum(counts.values())
    # Match the daily expanded series. Page within the selected scope, not across all sources.
    counts["expanded"] += counts["fixed"]
    items = conn.execute("""SELECT o.src, o.title,o.url,o.published,o.seen,o.cohort,o.publisher,o.categories,
        o.companies,o.tone,o.stage,o.event,o.version,s.name,s.region
        FROM observations o JOIN sources s ON o.src=s.key
        WHERE o.day=? AND o.relevant=1 AND (?='all' OR o.cohort=? OR (?='expanded' AND o.cohort='fixed'))
        ORDER BY o.published DESC,o.src,o.identity LIMIT 80 OFFSET ?""",
        (day, cohort, cohort, cohort, offset)).fetchall()
    return {"items": [{**dict(row), "categories": json.loads(row["categories"]), "companies": json.loads(row["companies"])}
              for row in items], "total": total if cohort == "all" else counts[cohort], "offset": offset, "counts": counts}


def opinion_evidence(day: str, *, path=None, now=None, topics=None):
    now = now or datetime.now(UTC)
    selected = date.fromisoformat(day)
    if selected.isoformat() != day or day > day_of(now):
        raise ValueError("无效的舆情日期")
    with connect(path) as db:
        if db is None:
            return {"day": day, "discussion": [], "ranked": []}
        snapshots = db.execute("SELECT 1 FROM sqlite_master WHERE name='hotlist_snapshots' AND type='table'").fetchone()
        hot = db.execute("""WITH details AS (
                    SELECT h.src,s.name,s.channel AS kind,h.title,h.url,MIN(NULLIF(h.rank,0)) AS best_rank,
                        COUNT(DISTINCT substr(h.hour,1,13)) AS hours FROM hotlist h JOIN sources s ON h.src=s.key
                    JOIN hotlist_snapshots f ON f.src=h.src AND f.hour=h.hour WHERE h.day=?
                    GROUP BY h.src,h.item
                 ), pick AS (
                    SELECT *,ROW_NUMBER() OVER (PARTITION BY src ORDER BY COALESCE(best_rank,999),hours DESC,title) AS entry
                    FROM details
                 )
                 SELECT src,name,kind,title,url,best_rank,hours FROM pick WHERE entry<=10 ORDER BY src,entry""",
            (day,)).fetchall() if snapshots else []
        _, rule = _rules(db, day)
        ranked = [dict(row) for row in hot]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hotlist_values'").fetchone():
            peaks = dict(db.execute("""SELECT item,MAX(heat) FROM hotlist_values
                                      WHERE src=? AND sample>=? AND sample<? GROUP BY item""",
                                    (DOUYIN_BOARD, day, (selected + timedelta(days=1)).isoformat())))
            for row in ranked:
                if row["src"] == DOUYIN_BOARD:
                    row["peak_heat"] = peaks.get(hash_text(row["url"]))
        posts, references, post_counts = robot_social.evidence(db, day)
        result = {"day": day, "discussion": robot_opinion.sources_for_day(db, day), "ranked": ranked,
                  "posts": posts, "references": references, "post_counts": post_counts}
    if topics is not None:
        try:
            result["bloggers"] = blogger_evidence(day, rule, topics)
        except (sqlite3.Error, ValueError, OSError, TypeError, KeyError):
            result["bloggers"] = None
    return result
