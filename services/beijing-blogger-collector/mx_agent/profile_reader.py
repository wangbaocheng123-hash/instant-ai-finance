"""Read one configured public profile in the existing Beijing browser session."""

from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from queue import Empty
from typing import TextIO
from urllib.parse import urlsplit

from .creator_tracking import profile_uid, stamp
from .downloader_engine.profile_monitor import ProfileVideo


SOCKET_PATH = Path("/run/blogger-profile-reader/works.sock")
CONFIG_PATH = Path("/etc/blogger-profile-reader.json")
MODEL_SOURCE = Path("/opt/model-downloader/current")
RESPONSE_LIMIT = 128 * 1024
MAX_WORKS = 60
SOURCE_PATH = re.compile(r"/(video|note|article)/(\d{15,22})/?")
BROWSER_RELEASE_SECONDS = 18
MIN_SHARED_SCAN_SECONDS = 18
MAX_SHARED_SCAN_SECONDS = 32


class ProfileBrowserBusy(RuntimeError):
    """The authorized browser has no safe window for a new profile read."""


def _decode_works(payload: object, uid: str) -> list[ProfileVideo] | None:
    if not isinstance(payload, dict) or payload.get("profile_uid") != uid:
        return None
    works = payload.get("works")
    if not isinstance(works, list) or not 0 < len(works) <= MAX_WORKS:
        return None
    result = []
    for work in works:
        url = urlsplit(work["url"])
        match = SOURCE_PATH.fullmatch(url.path)
        published = stamp(work["published_at"])
        if (
            url.scheme != "https" or url.netloc not in {"www.douyin.com", "douyin.com"}
            or match is None or match[2] != work["id"] or published is None
        ):
            return None
        path_type, work_id = match.groups()
        result.append(ProfileVideo(
            work_id, f"https://www.douyin.com/{path_type}/{work_id}",
            str(work["title"])[:240], published, "video" if path_type == "video" else "image",
        ))
    return result


def read_works(uid: str) -> list[ProfileVideo] | None:
    try:
        if not SOCKET_PATH.is_socket():
            return None
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(95)
            client.connect(os.fspath(SOCKET_PATH))
            client.sendall(uid.encode("ascii") + b"\n")
            with client.makefile("rb") as response:
                data = response.readline(RESPONSE_LIMIT + 1)
            if len(data) > RESPONSE_LIMIT:
                return None
            payload = json.loads(data)
            if (
                isinstance(payload, dict)
                and payload.get("profile_uid") == uid
                and payload.get("browser_busy") is True
            ):
                raise ProfileBrowserBusy()
            return _decode_works(payload, uid)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _shared_scan_seconds(session: TextIO, worker_pid: str) -> float | None:
    session.seek(0)
    try:
        owner, deadline = session.read(80).split()
        available = float(deadline) - time.time() - BROWSER_RELEASE_SECONDS
    except ValueError:
        return None
    if owner == worker_pid and available >= MIN_SHARED_SCAN_SECONDS:
        return min(available, MAX_SHARED_SCAN_SECONDS)
    return None


def _scan_existing_session(url: str, uid: str) -> list[ProfileVideo] | None:
    import fcntl

    try:
        status = subprocess.run(
            ["systemctl", "show", "-p", "ActiveState", "-p", "MainPID", "model-downloader.service"],
            capture_output=True, text=True, check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    properties = dict(line.split("=", 1) for line in status.stdout.splitlines() if "=" in line)
    state, worker_pid = properties.get("ActiveState"), properties.get("MainPID", "0")
    if state not in {"active", "inactive"}:
        return []

    sys.path.insert(0, str(MODEL_SOURCE))
    try:
        import model_downloader_daemon as model
        from profile_monitor import DownloadCancelled, ProfileScanError, ProfileScanner
    finally:
        sys.path.pop(0)

    def scan(seconds: float | None = None) -> list[ProfileVideo] | None:
        cancel = threading.Event()
        timer = None
        if seconds is not None:
            timer = threading.Timer(seconds, cancel.set)
            timer.daemon = True
            timer.start()
        try:
            for _ in range(1 if seconds is not None else 2):
                with ProfileScanner(model.BROWSER_PROFILE, log=lambda _: None, cancel_event=cancel) as browser:
                    try:
                        _, works = browser.scan(url, timeout=30)
                        landed = urlsplit(browser._evaluate("location.href"))
                        if landed.hostname in {"www.douyin.com", "douyin.com"} and landed.path.rstrip("/") == f"/user/{uid}":
                            return sorted(works, key=lambda work: (work.created_at, work.video_id), reverse=True)[:MAX_WORKS]
                    except (ProfileScanError, DownloadCancelled, Empty, OSError, ValueError):
                        pass
        finally:
            if timer is not None:
                timer.cancel()
        return None if cancel.is_set() else []

    session_path = getattr(model, "PROFILE_SESSION_LOCK", None)
    if session_path is None:
        return scan() if state == "inactive" else []

    with session_path.open("a+", encoding="ascii") as session:
        try:
            fcntl.flock(session.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if state == "inactive":
            return scan()
        seconds = _shared_scan_seconds(session, worker_pid)
        return None if seconds is None else scan(seconds)


def serve() -> None:
    configured_url = json.loads(CONFIG_PATH.read_text())["profile_url"]
    uid = profile_uid(configured_url)
    if not uid:
        raise ValueError("已授权主页配置无效。")
    url = f"https://www.douyin.com/user/{uid}"

    class ProfileRequest(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            self.connection.settimeout(5)
            if self.rfile.readline(242) != uid.encode("ascii") + b"\n":
                return
            works = _scan_existing_session(url, uid)
            payload = {
                "profile_uid": uid,
                "browser_busy": works is None,
                "works": [
                    {"id": work.video_id, "url": work.url, "title": work.title[:240],
                     "published_at": work.created_at.isoformat()}
                    for work in (works or [])
                ],
            }
            try:
                self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

    SOCKET_PATH.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(os.fspath(SOCKET_PATH), ProfileRequest) as reader:
        SOCKET_PATH.chmod(0o660)
        reader.serve_forever()


if __name__ == "__main__":
    serve()
