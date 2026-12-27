"""Versioned, owner-scoped intake for an independent robotics research channel."""

from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

from . import robot_monitor

UTC = timezone.utc
ZONE = robot_monitor.ZONE
MAX_BODY = 192 * 1024
LEASE = timedelta(hours=1)
RETRY_DELAY = timedelta(minutes=15)
MAX_ATTEMPTS = 3
REPORT_KEYS = {"schema_version", "day", "window", "generated_at", "scope", "sources",
               "articles", "events", "external_stats", "gaps"}
FAILURES = {
    "search_unavailable": "联网搜索暂不可用",
    "sources_unavailable": "目标来源暂不可读取",
    "validation_failed": "报告未通过校验",
    "delivery_failed": "报告回传失败",
    "internal_error": "执行环境异常",
    "lease_expired": "执行超时，未收到报告",
}


class IntakeError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _require(condition, message):
    if not condition:
        raise IntakeError(message)


def _shape(value, keys, name):
    _require(isinstance(value, dict) and value.keys() == keys, f"{name} 字段不符合 v1 格式")
    return value


def _text(value, name, limit=240):
    _require(isinstance(value, str) and 0 < len(value) <= limit
             and bool(value.strip()) and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value),
             f"{name} 必须是有效文本，最多 {limit} 字")
    return value.strip()


def _choice(value, choices, name):
    _require(isinstance(value, str) and value in choices, f"{name} 值不受支持")
    return value


def _items(value, name, limit):
    _require(isinstance(value, list) and len(value) <= limit, f"{name} 最多 {limit} 项")
    return value


def _labels(value, name, limit=12):
    labels = [_text(item, name, 100) for item in _items(value, name, limit)]
    _require(len({item.casefold() for item in labels}) == len(labels), f"{name} 有重复值")
    return sorted(labels, key=str.casefold)


def _date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (TypeError, ValueError):
        pass
    raise IntakeError("日期须使用 YYYY-MM-DD")


def _moment(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None and "T" in value:
            return parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        pass
    raise IntakeError("时间须使用带时区的 ISO 8601 格式")


def _day_bounds(day):
    start = datetime.combine(day, time(), ZONE)
    return start, start + timedelta(days=1)


def _report_day(value, now):
    day = _date(value)
    today = now.astimezone(ZONE).date()
    _require(today - timedelta(days=366) <= day < today, "仅接收最近 366 个已结束的北京时间自然日")
    return day


def _link(value):
    value = _text(value, "来源网址", 1600)
    canonical = robot_monitor._safe_url(value)
    _require(bool(canonical) and value.startswith("https://"), "来源须为无凭据的公开 HTTPS 链接")
    host = urlsplit(value).hostname
    try:
        address = ip_address(host)
    except ValueError:
        _require(not host.rstrip(".").endswith((".local", ".localhost", ".internal", ".test", ".example"))
                 and not re.fullmatch(r"[0-9.]+", host), "来源须使用公开域名")
    else:
        _require(address.is_global, "来源须使用公网地址")
    return canonical


def validate(value, now):
    data = _shape(value, REPORT_KEYS, "报告")
    _require(type(data["schema_version"]) is int and data["schema_version"] == 1, "仅支持报告 v1")
    day = _report_day(data["day"], now)
    start, end = _day_bounds(day)
    window = _shape(data["window"], {"start", "end"}, "统计区间")
    _require(_moment(window["start"]) == start and _moment(window["end"]) == end,
             "统计区间须为目标北京时间完整自然日，右端不含")
    generated = _moment(data["generated_at"])
    _require(end <= generated <= now + timedelta(minutes=5), "生成时间须在统计日结束后且不能超前")

    scope = _shape(data["scope"], {"state", "sample", "method", "regions", "languages", "confidence"}, "监测范围")
    scope = {
        "state": _choice(scope["state"], {"complete", "partial", "unavailable"}, "样本覆盖"),
        "sample": _text(scope["sample"], "样本口径"),
        "method": _text(scope["method"], "统计方法", 800),
        "regions": _labels(scope["regions"], "地区"),
        "languages": _labels(scope["languages"], "语言"),
        "confidence": _text(scope["confidence"], "可信度说明", 500),
    }
    gaps = _labels(data["gaps"], "数据缺口", 40)
    _require(scope["state"] == "complete" or gaps, "覆盖不完整时必须说明数据缺口")

    sources = {}
    urls = set()
    for proposed in _items(data["sources"], "来源", 200):
        src = _shape(proposed, {"id", "title", "url", "kind", "published_at"}, "来源")
        key = _text(src["id"], "来源 ID", 60)
        url = _link(src["url"])
        _require(key not in sources and url not in urls, "来源 ID 或规范化网址重复")
        published = src["published_at"]
        if published is not None:
            if isinstance(published, str) and len(published) == 10:
                _require(_date(published) <= now.astimezone(ZONE).date(), "来源发布日期不能在未来")
            else:
                instant = _moment(published)
                _require(instant <= now + timedelta(minutes=5), "来源发布时间不能在未来")
                published = instant.astimezone(ZONE).isoformat()
        urls.add(url)
        sources[key] = {"id": key, "url": url, "title": _text(src["title"], "来源标题"),
                        "kind": _choice(src["kind"], {"primary", "media", "research", "dataset"}, "来源类型"),
                        "published_at": published}

    articles = {}
    for proposed in _items(data["articles"], "逐条样本", 200):
        a = _shape(proposed, {"source_id", "cohort", "relevant", "tone", "categories", "companies"}, "样本条目")
        key = _text(a["source_id"], "条目来源 ID", 60)
        _require(key in sources and key not in articles and type(a["relevant"]) is bool, "条目须引用唯一真实来源")
        published = sources[key]["published_at"]
        _require(published and (published == day.isoformat() if len(published) == 10
                                else start <= _moment(published) < end), "样本条目须有属于该日的发布时间")
        cohort = _choice(a["cohort"], {"fixed", "discovery"}, "条目样本归属")
        tone = _choice(a["tone"], {"positive", "neutral", "negative", "unknown"}, "情绪")
        categories = _labels(a["categories"], "细分产业")
        companies = _labels(a["companies"], "企业")
        _require(a["relevant"] or not (categories or companies or tone != "unknown"), "无关条目只用于样本分母")
        articles[key] = {"source_id": key, "cohort": cohort, "relevant": a["relevant"], "tone": tone,
                         "categories": categories, "companies": companies}
    _require(scope["state"] != "complete" or any(a["cohort"] == "fixed" for a in articles.values()),
             "完整覆盖须提交可复核的固定样本分母")
    _require(scope["state"] != "unavailable" or not articles, "不可用报告不能提交新闻样本")

    events = {}
    event_titles = set()
    for proposed in _items(data["events"], "事件", 60):
        e = _shape(proposed, {"id", "title", "kind", "status", "summary", "source_ids"}, "事件")
        key = _text(e["id"], "事件 ID", 60)
        title = _text(e["title"], "事件标题")
        signature, _ = robot_monitor._title_signature(title)
        links = _labels(e["source_ids"], "事件来源 ID")
        _require(key not in events and signature not in event_titles, "同一报告有重复事件")
        _require(links and all(i in sources for i in links) and any(articles.get(i, {}).get("relevant") for i in links),
                 "事件须关联本日相关报道，其他日期材料可作为补充证据")
        kind = _choice(e["kind"], {"technology", "commercial", "risk", "other"}, "事件类别")
        status = _choice(e["status"], {"confirmed", "announced", "unverified"}, "证据状态")
        if kind in {"technology", "commercial"} and status == "confirmed":
            _require(any(sources[i]["kind"] in {"primary", "research"} for i in links),
                     "确认的技术或商业进展须附第一方或原始研究证据")
        event_titles.add(signature)
        events[key] = {"id": key, "title": title, "kind": kind, "status": status,
                       "summary": _text(e["summary"], "事件摘要", 600), "source_ids": links}

    external = {}
    for proposed in _items(data["external_stats"], "第三方统计", 40):
        item = _shape(proposed, {"metric", "unit", "value", "source_id", "scope", "reason"}, "第三方统计项")
        metric = _text(item["metric"], "指标名", 100)
        unit = _text(item["unit"], "指标单位", 50)
        basis = _text(item["scope"], "第三方指标口径", 300)
        key = (metric.casefold(), unit.casefold(), basis.casefold())
        number = item["value"]
        if number is None:
            _text(item["reason"], "空值原因")
        else:
            _require(type(number) in {int, float} and abs(number) <= 1e15 and item["reason"] is None,
                     "第三方数值无效")
        source_id = item["source_id"]
        _require((source_id is None and number is None)
                 or (isinstance(source_id, str) and source_id in sources), "第三方数值须注明来源")
        _require(key not in external, "第三方统计项重复")
        external[key] = {"metric": metric, "unit": unit, "scope": basis, "value": number,
                         "source_id": source_id, "reason": item["reason"]}

    return {"schema_version": 1, "day": day.isoformat(),
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "generated_at": generated.isoformat(), "scope": scope,
            "sources": [sources[key] for key in sorted(sources)],
            "articles": [articles[key] for key in sorted(articles)],
            "events": [events[key] for key in sorted(events)],
            "external_stats": [external[key] for key in sorted(external)], "gaps": gaps}


@contextmanager
def connect(write=False):
    path = robot_monitor.ROOT / "gpt-monitor.db"
    if not write and not path.is_file():
        yield None
        return
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path if write else path.resolve().as_uri() + "?mode=ro", uri=not write, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        if write:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS gpt_reports (
                    day TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL,
                    received TEXT NOT NULL, body TEXT NOT NULL, sample TEXT NOT NULL,
                    coverage TEXT NOT NULL, PRIMARY KEY(day, revision)
                );
                CREATE TABLE IF NOT EXISTS gpt_jobs (
                    day TEXT PRIMARY KEY, state TEXT NOT NULL, attempts INTEGER NOT NULL,
                    updated TEXT NOT NULL, run_id TEXT, error TEXT, manual INTEGER NOT NULL
                );
            """)
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("BEGIN")
        try:
            yield db
        except BaseException:
            db.rollback()
            raise
        else:
            if write:
                db.commit()


def authorized(header):
    filename = os.environ.get("INSTANT_AI_ROBOT_GPT_TOKEN_FILE")
    supplied = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43,128})", header or "")
    if not filename or not supplied:
        return False
    try:
        path = Path(filename)
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            return False
        with path.open(encoding="ascii") as handle:
            wanted = handle.read(160).strip()
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{43,128}", wanted)
                    and compare_digest(wanted, supplied[1]))
    except (OSError, UnicodeError):
        return False


def _job(db, day):
    return db.execute("SELECT * FROM gpt_jobs WHERE day=?", (day,)).fetchone() if db else None


def _latest(db, day):
    return db.execute("SELECT * FROM gpt_reports WHERE day=? ORDER BY revision DESC LIMIT 1", (day,)).fetchone()


def _put_job(db, day, state, attempts, now, run_id=None, error=None, manual=0):
    db.execute("""INSERT INTO gpt_jobs VALUES (?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT(day) DO UPDATE SET state=excluded.state, attempts=excluded.attempts,
                  updated=excluded.updated,run_id=excluded.run_id,error=excluded.error,manual=excluded.manual""",
               (day, state, attempts, now.isoformat(), run_id, error, manual))


def _active(row, now):
    return row and row["state"] == "running" and _moment(row["updated"]) + LEASE > now


def _target(now):
    local = now.astimezone(ZONE)
    return (local.date() - timedelta(days=1)).isoformat(), local.hour >= 8


def queue(day, now):
    day = _report_day(day, now).isoformat()
    with connect(write=True) as db:
        row = _job(db, day)
        if _active(row, now):
            raise IntakeError("该日期已有任务正在执行", 409)
        _put_job(db, day, "queued", 0, now, manual=1)
        return {"day": day, "state": "queued"}


def _claim(db, requested, now):
    target, due = _target(now)
    if requested is None:
        pending = db.execute("""SELECT day FROM gpt_jobs WHERE manual=1 AND day>=?
            AND attempts<? AND (state='queued' OR (state='failed' AND updated<=?)
                                 OR (state='running' AND updated<=?))
            ORDER BY CASE WHEN state='queued' THEN 0 ELSE 1 END,updated LIMIT 1""",
            ((now.astimezone(ZONE).date() - timedelta(days=366)).isoformat(), MAX_ATTEMPTS,
             (now - RETRY_DELAY).isoformat(), (now - LEASE).isoformat())).fetchone()
        if not pending and not due:
            return {"state": "not_due", "day": target}
        requested = pending["day"] if pending else target
    day = _report_day(requested, now).isoformat()
    row = _job(db, day)
    latest = _latest(db, day)
    if _active(row, now):
        return {"state": "busy", "day": day}
    if row and row["state"] == "failed" and _moment(row["updated"]) + RETRY_DELAY > now:
        return {"state": "retry_later", "day": day}
    if latest and (not row or row["state"] == "delivered"):
        return {"state": "already_delivered", "day": day}
    attempts = row["attempts"] if row else 0
    if attempts >= MAX_ATTEMPTS:
        if row["state"] == "running":
            _put_job(db, day, "failed", attempts, now, error="lease_expired", manual=row["manual"])
        return {"state": "attempts_exhausted", "day": day}
    run_id = uuid4().hex
    _put_job(db, day, "running", attempts + 1, now, run_id, manual=row["manual"] if row else 0)
    return {"state": "claimed", "day": day, "run_id": run_id,
            "base_revision": latest["revision"] if latest else 0, "lease_seconds": int(LEASE.total_seconds())}


def _receipt(day, revision, received, duplicate):
    return {"state": "delivered", "day": day, "revision": revision,
            "received_at": received, "duplicate": duplicate}


def _submit(db, report, base_revision, now, run_id, worker):
    day = report["day"]
    _require(type(base_revision) is int and base_revision >= 0, "缺少有效的 base_revision")
    # A regenerated timestamp alone does not create another revision.
    digest = sha256(_dump({k: v for k, v in report.items() if k != "generated_at"}).encode()).hexdigest()
    row = _job(db, day)
    latest = _latest(db, day)
    own_run = _active(row, now) and row["run_id"] == run_id
    if latest and latest["digest"] == digest:
        if own_run or (not worker and (not row or row["state"] != "running")):
            unavailable = report["scope"]["state"] == "unavailable"
            _put_job(db, day, "failed" if unavailable else "delivered", row["attempts"] if row else 0,
                     now, error="sources_unavailable" if unavailable else None,
                     manual=row["manual"] if row and unavailable else 0)
        return _receipt(day, latest["revision"], latest["received"], True)
    # A delayed network retry can receive its original receipt without reverting a newer revision.
    if base_revision < (latest["revision"] if latest else 0):
        previous = db.execute("SELECT revision, received FROM gpt_reports WHERE day=? AND revision=? AND digest=?",
                              (day, base_revision + 1, digest)).fetchone()
        if previous:
            receipt = _receipt(day, previous["revision"], previous["received"], True)
            return {**receipt, "superseded": True} if previous["revision"] != latest["revision"] else receipt
    if (worker and not own_run) or (not worker and _active(row, now)):
        raise IntakeError("任务未领取、已经到期或正由另一个执行器处理", 409)
    revision = latest["revision"] if latest else 0
    if revision != base_revision:
        raise IntakeError("报告版本已更新，请重新读取并核对后提交", 409)
    db.execute("""INSERT INTO gpt_reports (day, revision, digest, received, body, sample, coverage)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
               (day, revision + 1, digest, now.isoformat(), _dump(report), _dump(_sample(report)), report["scope"]["state"]))
    retry = report["scope"]["state"] == "unavailable"
    _put_job(db, day, "failed" if retry else "delivered", row["attempts"] if row else 0,
             now, error="sources_unavailable" if retry else None, manual=row["manual"] if retry and row else 0)
    return _receipt(day, revision + 1, now.isoformat(), False)


def dispatch(payload, worker=False, now=None):
    now = (now or datetime.now(UTC)).astimezone(UTC)
    _require(isinstance(payload, dict), "请求必须为 JSON 对象")
    action = _choice(payload.get("action"), {"claim", "submit", "fail"} if worker else {"queue", "submit"}, "操作")
    if action == "queue":
        _shape(payload, {"action", "day"}, "排队请求")
        return queue(payload["day"], now)
    if action == "claim":
        _require(payload.keys() <= {"action", "day"}, "领取任务字段无效")
        with connect(write=True) as db:
            return _claim(db, payload.get("day"), now)
    if action == "submit":
        _shape(payload, {"action", "report", "base_revision", "run_id"} if worker else
               {"action", "report", "base_revision"}, "提交请求")
        report = validate(payload["report"], now)
        with connect(write=True) as db:
            return _submit(db, report, payload["base_revision"], now, payload.get("run_id"), worker)
    _shape(payload, {"action", "day", "run_id", "reason"}, "失败回报")
    day = _report_day(payload["day"], now).isoformat()
    reason = _choice(payload["reason"], FAILURES, "失败原因")
    with connect(write=True) as db:
        row = _job(db, day)
        if not _active(row, now) or row["run_id"] != payload["run_id"]:
            raise IntakeError("任务未领取或已经到期", 409)
        _put_job(db, day, "failed", row["attempts"], now, error=reason, manual=row["manual"])
        return {"state": "failed", "day": day}


def _sample(report):
    scope = report["scope"]
    over = [a for a in report["articles"] if a["relevant"]]
    observed = len(report["articles"])
    fixed = [a for a in report["articles"] if a["cohort"] == "fixed"]
    denominator = len(fixed)
    return {
        "state": scope["state"], "sample": scope["sample"],
        "basis": [scope["sample"], scope["method"], scope["regions"], scope["languages"]],
        "news_count": len(over) if observed else None, "sample_count": denominator or None,
        "observed_count": observed or None,
        "event_count": sum(e["status"] != "unverified" for e in report["events"]) if observed else None,
        "tones": dict(Counter(a["tone"] for a in over)) if observed else None,
        "categories": sorted(Counter(k for a in over for k in a["categories"]).items(), key=lambda x: (-x[1], x[0])),
        "companies": sorted(Counter(k for a in over for k in a["companies"]).items(), key=lambda x: (-x[1], x[0])),
        "share": 100 * sum(a["relevant"] for a in fixed) / denominator
                 if denominator and scope["state"] == "complete" else None,
    }


def _metric(value=None, reason=None):
    return {"value": value, "reason": reason}


def _derive(day, samples):
    sample = samples.get(day)
    if not sample or sample["state"] != "complete":
        gap = "缺少完整、可比的固定样本"
        return {key: _metric(reason=gap) for key in ("heat", "day_change", "week_change")}

    def compare(span, heat=False):
        previous = [samples.get((date.fromisoformat(day) - timedelta(days=index)).isoformat())
                    for index in range(1, span + 1)]
        if any(not item or item["state"] != "complete" or item["basis"] != sample["basis"] for item in previous):
            return _metric(reason=f"缺少此前连续 {span} 个同口径完整自然日")
        base = sum(item["share"] for item in previous) / span if heat else previous[-1]["share"]
        if base < 0.1:
            return _metric(reason="参照关注占比低于 0.1%，比值不稳定")
        relative = 100 * sample["share"] / base
        return _metric(round(relative if heat else relative - 100, 2))

    return {"heat": compare(28, True), "day_change": compare(1), "week_change": compare(7)}


def _job_status(row, now, due):
    if not row:
        return {"state": "missing" if due else "not_due", "updated": None, "message": None}
    state = row["state"]
    error = row["error"]
    if state == "running" and not _active(row, now):
        state, error = "failed", "lease_expired"
    return {"state": state, "updated": row["updated"], "message": FAILURES.get(error), "attempts": row["attempts"]}


def _cross(report, now):
    by_id = {s["id"]: s for s in report["sources"]}
    gpt = {by_id[a["source_id"]]["url"]: by_id[a["source_id"]] for a in report["articles"] if a["relevant"]}
    own = {}
    with robot_monitor.connect() as db:
        page = robot_monitor.evidence(report["day"], now=now, conn=db) if db else {"items": [], "total": 0}
        total = page["total"]
        for offset in range(0, min(total, 10080), 80):
            items = page["items"] if offset == 0 else robot_monitor.evidence(
                report["day"], now=now, conn=db, offset=offset)["items"]
            for item in items:
                item_url = robot_monitor._safe_url(item["url"]) if item["url"] else None
                if item_url:
                    own[item_url] = {"url": item_url, "title": item["title"]}
    both = sorted(gpt.keys() & own.keys())
    both_set = set(both)
    gpt_only = sorted(gpt.keys() - both_set)
    own_only = sorted(own.keys() - both_set)
    own_titles = {robot_monitor._title_signature(item["title"])[0] for item in own.values()}
    # Equal headlines on separate domains are candidates for editorial review.
    same_title = [url for url in gpt_only if robot_monitor._title_signature(gpt[url]["title"])[0] in own_titles]
    events_with_shared_source = [event["id"] for event in report["events"]
                                 if any(by_id[key]["url"] in both_set for key in event["source_ids"])]
    return {"events_with_shared_source": events_with_shared_source, "shared_urls": len(both), "gpt_only_urls": len(gpt_only), "own_only_urls": len(own_only),
            "same_title_candidates": len(same_title), "autonomous_observations": total,
            "truncated": total > 10080, "shared": [gpt[url] for url in both[:20]],
            "candidates": [gpt[url] for url in same_title[:20]],
            "gpt_only": [gpt[url] for url in gpt_only[:20]], "own_only": [own[url] for url in own_only[:20]]}


def _schedule():
    """Read the existing timer without creating jobs or requiring elevated privileges."""
    default = {"state": "unknown", "next": None}
    if not Path("/run/systemd/system").is_dir():
        return default
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "instant-ai-robot-gpt.timer", "-p", "LoadState",
             "-p", "ActiveState", "-p", "UnitFileState", "-p", "NextElapseUSecRealtime"],
            capture_output=True, text=True, timeout=2, env={**os.environ, "TZ": "UTC", "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return default
    if result.returncode:
        return default
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if fields.get("LoadState") == "not-found":
        return {"state": "inactive", "next": None}
    if fields.get("LoadState") != "loaded":
        return default
    if fields.get("ActiveState") != "active":
        return {"state": "inactive", "next": None}
    next_run = None
    try:
        next_run = datetime.strptime(fields.get("NextElapseUSecRealtime", ""), "%a %Y-%m-%d %H:%M:%S %Z")
        next_run = next_run.replace(tzinfo=UTC).isoformat()
    except ValueError:
        pass
    enabled = fields.get("UnitFileState") in {"enabled", "enabled-runtime"}
    return {"state": "enabled" if enabled else "active", "next": next_run}


def view(days=30, focus=None, revision=None, now=None):
    now = (now or datetime.now(UTC)).astimezone(UTC)
    _require(type(days) is int and 1 <= days <= 1460, "历史范围无效")
    _require(revision is None or (focus is not None and type(revision) is int and revision > 0), "报告版本无效")
    target, due = _target(now)
    if focus:
        _require(_date(focus) <= date.fromisoformat(target), "仅查询已结束的北京时间自然日")
    first_day = date.fromisoformat(target) - timedelta(days=days - 1)
    with connect() as db:
        latest = db.execute("""SELECT day, revision, received FROM gpt_reports
            WHERE coverage!='unavailable' ORDER BY day DESC,revision DESC LIMIT 1""").fetchone() if db else None
        focus = focus or (latest["day"] if latest else target)
        first = date.fromordinal(max(1, min(first_day, date.fromisoformat(focus)).toordinal() - 28))
        report_rows = db.execute("""SELECT r.day,r.revision,r.received,r.sample FROM gpt_reports r WHERE r.day>=? AND revision=(
            SELECT max(revision) FROM gpt_reports v WHERE v.day=r.day AND v.coverage!='unavailable')
            ORDER BY day""", (first.isoformat(),)).fetchall() if db else []
        versions = db.execute("""SELECT revision,received,coverage AS state FROM gpt_reports
            WHERE day=? ORDER BY revision DESC""", (focus,)).fetchall() if db else []
        current_revision = versions[0]["revision"] if versions else 0
        effective_revision = next((row["revision"] for row in versions if row["state"] != "unavailable"), current_revision)
        selected = db.execute("SELECT revision,body FROM gpt_reports WHERE day=? AND revision=?",
                              (focus, revision or effective_revision)).fetchone() if db else None
        if revision and not selected:
            raise IntakeError("未找到指定版本", 404)
        target_status = _job_status(_job(db, target), now, due)
        day_status = _job_status(_job(db, focus), now, focus <= target and (focus < target or due))

    samples = {row["day"]: json.loads(row["sample"]) for row in report_rows}
    points = []
    for row in report_rows:
        day = row["day"]
        if day < first_day.isoformat():
            continue
        item = samples[day]
        heat = _derive(day, samples)["heat"]
        points.append({"day": day, "state": item["state"], "news_count": item["news_count"],
                       "event_count": item["event_count"], "heat": heat["value"], "heat_reason": heat["reason"],
                       "received": row["received"], "revision": row["revision"]})
    report = json.loads(selected["body"]) if selected else None
    metrics = None
    if report:
        sample = _sample(report)
        del sample["basis"]
        metrics = {**sample, **_derive(focus, {**samples, focus: _sample(report)}),
                   "count_reason": None if sample["observed_count"] else "未取得可逐条追溯的新闻样本",
                   "share_reason": None if sample["share"] is not None else "缺少固定范围的完整样本分母"}
    cross = None
    cross_unavailable = False
    if report:
        try:
            cross = _cross(report, now)
        except (sqlite3.DatabaseError, ValueError):
            cross_unavailable = True
    return {"target": target, "target_status": target_status, "status": day_status, "day": focus, "days": days,
            "schedule": _schedule(),
            "latest": dict(latest) if latest else None, "selected": report, "metrics": metrics, "points": points,
            "versions": [dict(row) for row in versions], "revision": selected["revision"] if selected else None,
            "current_revision": current_revision,
            "cross": cross, "cross_unavailable": cross_unavailable}


def backup(now):
    filename = robot_monitor.ROOT / "gpt-monitor.db"
    if not filename.is_file():
        return
    folder = robot_monitor.ROOT / "gpt-backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    name = folder / (now.astimezone(ZONE).date().isoformat() + ".db")
    if name.exists():
        return
    temporary = folder / f".{uuid4().hex}.db"
    try:
        with connect() as db, closing(sqlite3.connect(temporary)) as dest:
            db.backup(dest)
        temporary.replace(name)
        for expired in sorted(folder.glob("????-??-??.db"), reverse=True)[14:]:
            expired.unlink(missing_ok=True)
    finally:
        temporary.unlink(missing_ok=True)
