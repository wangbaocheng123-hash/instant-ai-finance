"""Read one configured public profile in the existing Beijing browser session."""

from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import subprocess
import sys
from pathlib import Path
from queue import Empty
from urllib.parse import urlsplit

from .creator_tracking import profile_uid, stamp
from .downloader_engine.profile_monitor import ProfileVideo


SOCKET_PATH = Path("/run/blogger-profile-reader/works.sock")
CONFIG_PATH = Path("/etc/blogger-profile-reader.json")
MODEL_SOURCE = Path("/opt/model-downloader/current")
RESPONSE_LIMIT = 128 * 1024
MAX_WORKS = 60
SOURCE_PATH = re.compile(r"/(video|note|article)/(\d{15,22})/?")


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
            return _decode_works(json.loads(data), uid)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _scan_existing_session(url: str, uid: str) -> list[ProfileVideo]:
    status = subprocess.run(
        ["systemctl", "is-active", "model-downloader.service"],
        capture_output=True, text=True, timeout=5,
    )
    if status.stdout.strip() != "inactive":
        return []
    sys.path.insert(0, str(MODEL_SOURCE))
    try:
        from model_downloader_daemon import BROWSER_PROFILE
        from profile_monitor import ProfileScanError, ProfileScanner
    finally:
        sys.path.pop(0)
    for _ in range(2):
        browser = ProfileScanner(BROWSER_PROFILE, log=lambda _: None)
        try:
            _, works = browser.scan(url, timeout=30)
            landed = urlsplit(browser._evaluate("location.href"))
            if landed.hostname in {"www.douyin.com", "douyin.com"} and landed.path.rstrip("/") == f"/user/{uid}":
                return sorted(works, key=lambda work: (work.created_at, work.video_id), reverse=True)[:MAX_WORKS]
        except (ProfileScanError, Empty, OSError, ValueError):
            pass
        finally:
            browser.close()
    return []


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
                "works": [
                    {"id": work.video_id, "url": work.url, "title": work.title[:240],
                     "published_at": work.created_at.isoformat()}
                    for work in works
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
