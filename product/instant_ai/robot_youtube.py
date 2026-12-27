"""Bounded, authenticated owner view of official YouTube channel metadata."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import stat
import threading
from time import monotonic
from urllib.parse import urlencode

from .rules import clean_text

HOST = "www.googleapis.com"
CHANNELS = {
    "UC7vVhkEfw4nOGp8TyDk7RcQ": "Boston Dynamics",
    "UCsMbp4V8oxzHCMdOUP-3oWw": "Unitree Robotics",
}
LIMIT = 5
MAX_RESPONSE_BYTES = 384 * 1024
KEY_FORMAT = re.compile(r"[A-Za-z0-9_-]{24,130}")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{20,70}")
LOCK = threading.Lock()
CACHED = None


def _key():
    filename = os.environ.get("INSTANT_AI_ROBOT_YOUTUBE_KEY_FILE")
    if not filename:
        return None
    try:
        path = Path(filename)
        mode = path.stat().st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            return None
        with path.open(encoding="ascii") as handle:
            token = handle.read(160).strip()
        return token if KEY_FORMAT.fullmatch(token) else None
    except (OSError, UnicodeError):
        return None


def configured():
    return _key() is not None


class ServiceError(ValueError):
    pass


def _request(resource, params, key):
    connection = HTTPSConnection(HOST, timeout=7)
    try:
        connection.request("GET", "/youtube/v3/" + resource + "?" + urlencode(params),
                           headers={"X-Goog-Api-Key": key, "Accept": "application/json"})
        response = connection.getresponse()
        if response.status in {401, 403}:
            raise ServiceError("YouTube API 授权、项目配额或服务限制。")
        if response.status == 429:
            raise ServiceError("YouTube API 暂时限速。")
        if response.status != 200:
            raise ServiceError("YouTube 官方接口暂不可读。")
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ServiceError("YouTube 官方响应超过读取上限。")
        return json.loads(body)
    finally:
        connection.close()


def _channel(id, name):
    return {"id": id, "name": name, "url": f"https://www.youtube.com/channel/{id}", "videos": []}


def _catalog(key, requester):
    requested = ",".join(CHANNELS)
    available = requester("channels", {"part": "contentDetails", "id": requested,
        "fields": "items(id,contentDetails/relatedPlaylists/uploads)"}, key)["items"]
    playlists = {}
    for row in available:
        identity = row["id"]
        if identity not in CHANNELS:
            continue
        playlist = row["contentDetails"]["relatedPlaylists"]["uploads"]
        if not PLAYLIST_ID.fullmatch(playlist):
            raise ValueError("invalid uploads playlist")
        playlists[identity] = playlist
    if not playlists:
        raise ServiceError("YouTube 暂未返回已配置频道的公开发布列表。")

    def uploaded(playlist):
        rows = requester("playlistItems", {"part": "contentDetails", "playlistId": playlist,
                         "maxResults": LIMIT, "fields": "items(contentDetails/videoId)"}, key)["items"]
        if not isinstance(rows, list) or len(rows) > LIMIT:
            raise ValueError("invalid recent videos list")
        return list(dict.fromkeys(video for row in rows if VIDEO_ID.fullmatch(video := row["contentDetails"]["videoId"])))

    with ThreadPoolExecutor(max_workers=len(playlists)) as pool:
        uploads = dict(zip(playlists, pool.map(uploaded, playlists.values())))
    videos = {}
    ids = list(dict.fromkeys(identity for rows in uploads.values() for identity in rows))
    if ids:
        records = requester("videos", {"part": "snippet,statistics", "id": ",".join(ids),
            "fields": "items(id,snippet(channelId,title,publishedAt),statistics(viewCount,likeCount,commentCount))"}, key)["items"]
        if not isinstance(records, list) or len(records) > len(ids):
            raise ValueError("invalid video metadata response")
        for record in records:
            identity, snippet = record["id"], record["snippet"]
            channel = snippet["channelId"]
            if identity not in uploads.get(channel, []):
                continue
            title = clean_text(snippet["title"])[:280]
            published = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00"))
            if not title or published.tzinfo is None:
                continue
            item = {"title": title, "published": published.astimezone(UTC).isoformat(),
                    "url": f"https://www.youtube.com/watch?v={identity}"}
            for metric in ("viewCount", "likeCount", "commentCount"):
                value = record.get("statistics", {}).get(metric)
                item[metric] = value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,24}", value) else None
            videos[identity] = item

    result = []
    for identity, name in CHANNELS.items():
        channel = _channel(identity, name)
        channel["available"] = identity in uploads
        channel["videos"] = [videos[video] for video in uploads.get(identity, []) if video in videos]
        result.append(channel)
    return result


def _expire(cache):
    global CACHED
    with LOCK:
        if CACHED is cache:
            CACHED = None


def receipt():
    """Use only a fresh response from an owner-initiated read. Do not spend API quota."""
    key = _key()
    if not key:
        return dict(state="auth", note="等待配置官方频道读取授权")
    cached = CACHED
    if not cached or cached[1] <= monotonic() or cached[0] != sha256(key.encode()).digest():
        return dict(state="idle", note="按需读取，暂无有效期内的检查记录")
    last = cached[2]
    checked = int(datetime.fromisoformat(last["checked"]).timestamp())
    state = "failed" if last["state"] == "error" else last["state"]
    return dict(state=state, attempted=checked, success=checked if state == "ok" else None,
                note={"ok": "最近一次按需读取成功", "partial": "部分频道不可读"}.get(state, "频道读取失败"))


def view(*, requester=None):
    global CACHED
    key = _key()
    default = [_channel(id, name) for id, name in CHANNELS.items()]
    if not key:
        if LOCK.acquire(blocking=False):
            try:
                CACHED = None
            finally:
                LOCK.release()
        return {"state": "needs_key", "checked": None, "channels": default,
                "message": "等待配置 YouTube Data API 服务端凭据。"}
    fingerprint = sha256(key.encode()).digest()
    clock = monotonic()
    if not LOCK.acquire(blocking=False):
        return {"state": "busy", "checked": None, "channels": default, "message": "正在读取官方频道，请稍后再看。"}
    try:
        if CACHED and CACHED[0] == fingerprint and CACHED[1] > clock:
            return CACHED[2]
        checked = datetime.now(UTC).isoformat()
        try:
            channels = _catalog(key, requester or _request)
            state = "ok" if all(channel["available"] for channel in channels) else "partial"
            summary = {"state": state, "checked": checked, "channels": channels,
                       "message": None if state == "ok" else "部分频道本次不可读。"}
            ttl = 600
        except (OSError, ValueError, KeyError, TypeError, AttributeError, HTTPException) as error:
            summary = {"state": "error", "checked": checked, "channels": default,
                       "message": str(error) if isinstance(error, ServiceError) else "YouTube 频道暂不可读。"}
            ttl = 180
        CACHED = (fingerprint, monotonic() + ttl, summary)
        expiry = threading.Timer(ttl, _expire, args=(CACHED,))
        expiry.daemon = True
        expiry.start()
        return summary
    finally:
        LOCK.release()
