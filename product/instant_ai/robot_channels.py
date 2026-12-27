"""Read-only channel receipts for the owner dashboard. Never fetch upstream data here."""
from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime, timedelta
import json
import sqlite3

from . import robot_opinion, robot_platforms, robot_social, robot_youtube
from .topic_platforms import BOARDS
from .robot_sources import FEEDS
from .topic_news import stamp


def _time(value):
    return stamp(value) if value else None


def _schedule(row, now):
    # The robot scheduler polls every 15 minutes. Use the same grace as /api/robots.
    due = row.get("due")
    if row["state"] in ("ok", "idle") and (
            (due and now > due + 1800) or
            (not due and row.get("success") and now > row["success"] + 7200)):
        row.update(state="stale", note="超过更新时限，尚未收到新回执", waiting=due or row["success"] + 7200)
    return row


def _issue(error):
    if error.startswith("同站 HTTP"):
        return ("limited" if "429" in error else "restricted"), "同站请求受限，本渠道本轮暂缓"
    if error == "暂停":
        return "paused", "来源已停用"
    if "429" in error or "限流" in error:
        return "limited", "上游限流，等待重试"
    if "robots.txt" in error:
        return "restricted", "站点规则不允许采集"
    if "403" in error or "401" in error:
        return "restricted", "来源限制访问" + next((" · HTTP " + k for k in ("401", "403") if k in error), "")
    if "Timeout" in error or "timed out" in error:
        return "failed", "上游连接超时"
    code = next((s for s in ("404", "500", "502", "503", "504") if "HTTP " + s in error), "")
    if code:
        return "failed", "上游未返回可用数据 · HTTP " + code
    return "failed", "读取或解析失败"


def _feed(stored, now):
    row = dict(id="robot:" + stored["key"], name=stored["name"], group="机器人", kind=stored["channel"],
               state="idle", note="等待首次采集")
    row.update(attempted=_time(stored["checked"]), success=_time(stored["last_ok"]),
               due=_time(stored["next_at"]), failures=stored["failures"])
    if stored["error"]:
        row["state"], row["note"] = _issue(stored["error"])
    elif row["success"]:
        row.update(state="ok", note="最近一轮读取成功")
    if row["state"] == "paused":
        row["due"] = None
    return _schedule(row, now)


def _social(db, now):
    for info in robot_social.coverage(db):
        row = dict(id="social:" + info["key"], name=info["name"], group="社交平台",
                   state="auth", note=info["reason"], attempted=_time(info["checked"]),
                   success=_time(info["last_ok"]), due=info["next_at"])
        if info["status"] in ("授权提供", "授权账号") and row["success"]:
            row["state"] = "ok"
        elif info["status"] == "授权、数据或访问异常":
            row["state"] = "failed"
        elif info["status"] == "未配置" and row["success"]:
            row.update(state="paused", note="授权采样已停止 · " + row["note"], due=None)
        yield _schedule(row, now)


def _discussions(db, now):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='opinion_days'").fetchone()
    today = datetime.fromtimestamp(now, robot_opinion.ZONE).date()
    for platform in (*robot_opinion.PLATFORMS, robot_opinion.FORUM):
        key = platform.key
        row = dict(id="discussion:" + key, name=platform.title, group="社区讨论", state="idle",
                   note="等待本日采集")
        if exists:
            # Historical fills have independent schedules. Never report a backfill as a live check.
            result = db.execute("""SELECT day,checked,observed,next_at,failures,issue,state FROM opinion_days
                WHERE source=? AND version=? AND day BETWEEN ? AND ? ORDER BY day DESC LIMIT 1""",
                (key, robot_opinion.QUERY_VERSION, (today-timedelta(days=1)).isoformat(), today.isoformat())).fetchone()
            if result:
                row.update(success=_time(result["observed"]))
                if result["day"] == today.isoformat():
                    row.update(attempted=_time(result["checked"]), failures=result["failures"],
                               due=_time(result["next_at"]))
                    if result["failures"]:
                        row["state"], row["note"] = _issue(result["issue"] or "")
                    elif result["issue"]:
                        row.update(state="partial", note="分页或配额受限，仅收到部分样本")
                    elif row["success"]:
                        row.update(state="ok", note="最近一轮读取成功 · 社区抽样")
            blocked = db.execute("SELECT value FROM meta WHERE key=?", ("opinion-rate:" + key,)).fetchone()
            if blocked and stamp(blocked[0]) > now:
                row.update(state="limited", due=stamp(blocked[0]), note="社区请求受限，暂缓检查")
            if platform == robot_opinion.FORUM:
                raw = db.execute("SELECT value FROM meta WHERE key='ros-forum'").fetchone()
                forum = json.loads(raw[0]) if raw else {}
                if forum.get("head_checked"):
                    row.update(attempted=forum["head_checked"], success=forum.get("head_ok"),
                               due=max(forum.get("next_head", 0), forum.get("retry", 0)), failures=None)
                    if forum.get("head_issue"):
                        row["state"], row["note"] = _issue(forum["head_issue"])
                    else:
                        row.update(state="ok", note="最新页面读取成功 · 社区抽样")
        yield _schedule(row, now)


def _gpt(path, now):
    # Read the receipt only. The full GPT view also loads report bodies and cross-checks articles.
    from . import robot_gpt
    at = datetime.fromtimestamp(now, UTC)
    target, due = robot_gpt._target(at)
    item = dict(id="robot-gpt", name="GPT 全球产业日报", group="机器人", state="waiting",
                note=target + (" · 等待日报回传" if due else " · 北京时间 08:00 后可领取"))
    if not path.is_file():
        return item
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            status = robot_gpt._job_status(robot_gpt._job(db, target), at, due)
            last = db.execute("""SELECT received,coverage FROM gpt_reports WHERE coverage!='unavailable'
                                 ORDER BY day DESC,revision DESC LIMIT 1""").fetchone()
            item.update(success=_time(last["received"]) if last else None, attempted=_time(status["updated"]))
            if status["state"] == "delivered" and last:
                partial = last["coverage"] == "partial"
                item.update(state="partial" if partial else "ok",
                            note=target + (" · 已收到部分样本" if partial else " · 日报已收到"))
            elif status["state"] in ("failed","queued","running"):
                item.update(state=status["state"], note=target + " · " + (status["message"] or
                    {"failed":"回传失败","queued":"等待领取","running":"正在生成日报"}[status["state"]]))
    except (sqlite3.Error, ValueError, OSError):
        item.update(state="failed", note="无法读取日报状态")
    return item


def rows(path, now):
    shared = {}
    # Weibo's direct route and the three shared boards already have network receipts.
    items = [dict(id="direct:" + key, name=name, group="社交平台", state="setup", note=reason)
             for key, name, _, reason in robot_platforms.SOURCES_REQUIRING_ACCESS if key != "weibo"]
    items.append(_gpt(path.with_name("gpt-monitor.db"), now))
    items.append(dict(id="youtube-official", name="YouTube 官方频道", group="社交平台",
                      **robot_youtube.receipt()))

    def complete(unavailable=False):
        # Keep the source directory visible during startup or a database outage.
        names = ([("robot:" + feed.key, feed.name, "机器人") for feed in FEEDS]
                 + [("social:" + k, name, "社交平台") for k, name in robot_social.NAMES.items()]
                 + [("discussion:" + p.key, p.title, "社区讨论") for p in (*robot_opinion.PLATFORMS, robot_opinion.FORUM)])
        present = {r["id"] for r in items}
        for key, name, group in names:
            if key not in present:
                items.append(dict(id=key, name=name, group=group, state="unknown" if unavailable else "idle",
                                  note="来源状态暂不可读" if unavailable else "等待首次采集"))
        return items, shared

    if not path.is_file():
        return complete()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            # Shared sources have their own network health. Preserve projection timestamps separately.
            for source in db.execute("SELECT key,channel,last_ok FROM sources WHERE channel IN ('topic','hotlist')"):
                name = source["key"]
                if source["last_ok"] and (source["channel"] == "topic" or name in BOARDS):
                    shared[name.removeprefix("topic-")] = stamp(source["last_ok"])
            stored = db.execute("""SELECT key,name,channel,checked,last_ok,next_at,failures,error
                         FROM sources WHERE channel NOT IN ('instant-ai','topic','fund')
                         AND key!='efunds-159530' ORDER BY name""")
            items.extend(_feed(r, now) for r in stored if r["key"] not in BOARDS)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
                items.extend(_social(db, now))
                items.extend(_discussions(db, now))
    except (sqlite3.Error, ValueError, OSError, TypeError, KeyError):
        items.append(dict(id="robot", name="机器人来源目录", group="机器人",
                          state="failed", note="暂时无法读取来源状态"))
        return complete(unavailable=True)
    return complete()
