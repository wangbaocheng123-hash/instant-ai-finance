"""Timing rules for opted-in automatic collection on the Beijing collector."""

import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BEIJING_TIME = ZoneInfo("Asia/Shanghai")
VIDEO_INTERVAL_MINUTES = 10
MIN_VIDEO_INTERVAL_MINUTES = 3
MAX_VIDEO_INTERVAL_MINUTES = 1440
COMMENT_WINDOW_HOURS = 48
YOUNG_HOURS = 24
YOUNG_COMMENT_MINUTES = 15
MATURE_COMMENT_MINUTES = 60
COMMENT_SLICE_SECONDS = 35
COMMENT_LIMIT = 10_000
COMMENT_RETRY_MINUTES = 2
VIDEO_GUARD_SECONDS = 8


def profile_uid(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in {"douyin.com", "www.douyin.com"}
                or parsed.username or parsed.password or parsed.port not in {None, 443}):
            return ""
    except ValueError:
        return ""
    match = re.fullmatch(r"/user/([A-Za-z0-9_-]{1,240})/?", parsed.path)
    return match[1] if match else ""


def stamp(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=BEIJING_TIME)


def next_video_scan(started_at: object, stored_deadline: object, interval_minutes: int) -> datetime | None:
    started = stamp(started_at)
    if started is None:
        return stamp(stored_deadline)
    return started + timedelta(minutes=interval_minutes)


def comment_due_at(published: datetime, last_success: datetime | None, now: datetime) -> datetime | None:
    age = now - published
    if not timedelta(0) <= age < timedelta(hours=COMMENT_WINDOW_HOURS):
        return None
    if last_success is None:
        return published
    interval = YOUNG_COMMENT_MINUTES if age < timedelta(hours=YOUNG_HOURS) else MATURE_COMMENT_MINUTES
    return last_success + timedelta(minutes=interval)


def comment_budget(now: datetime, published: datetime, next_scan: datetime) -> float:
    expires = published + timedelta(hours=COMMENT_WINDOW_HOURS)
    deadline = min(next_scan - timedelta(seconds=VIDEO_GUARD_SECONDS), expires)
    remaining = (deadline - now).total_seconds()
    return min(COMMENT_SLICE_SECONDS, remaining) if remaining >= 12 else 0
