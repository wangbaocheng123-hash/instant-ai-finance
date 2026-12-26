#!/usr/bin/env python3
"""Claim, deliver or report failure for an Instant AI independent robotics task."""

import argparse
import json
from pathlib import Path
import re
import stat
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

TOKEN_PATH = Path.home() / ".config" / "instant-ai" / "robot-gpt-token"
MAX_BODY = 192 * 1024
RETRYABLE = {429, 500, 502, 503, 504}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fd, code, message, headers, new_url):
        return None


def send(url, token, data):
    document = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    if len(document) > MAX_BODY:
        raise ValueError("请求超过 192 KiB")
    request = Request(url, data=document, headers={"Authorization": f"Bearer {token}",
                       "Content-Type": "application/json"})
    opener = build_opener(NoRedirect())
    for attempt in range(4):
        retry = 2 ** attempt
        try:
            with opener.open(request, timeout=25) as response:
                return json.load(response)
        except HTTPError as error:
            with error:
                if error.code not in RETRYABLE or attempt == 3:
                    # Errors from the local protocol contain validation messages. Never echo arbitrary proxy bodies.
                    message = ""
                    if error.code in {400, 409, 413} and error.headers.get_content_type() == "application/json":
                        try:
                            message = json.loads(error.read(4096)).get("error", "")
                        except (ValueError, AttributeError):
                            pass
                    raise ValueError(f"回传请求失败 HTTP {error.code}" + (f" · {message}" if message else "")) from None
                delay = error.headers.get("Retry-After", "")
                if delay.isdigit() and len(delay) <= 6:
                    retry = max(retry, min(int(delay), 30))
        except (URLError, TimeoutError):
            if attempt == 3:
                raise ValueError("暂时无法连接即时 AI") from None
        time.sleep(retry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="https://grandpaamu.com")
    parser.add_argument("--token-file", type=Path, default=TOKEN_PATH)
    commands = parser.add_subparsers(dest="action", required=True)
    claim = commands.add_parser("claim")
    claim.add_argument("--day")
    submit = commands.add_parser("submit")
    submit.add_argument("--claim", type=Path, required=True)
    submit.add_argument("--report", type=Path, required=True)
    fail = commands.add_parser("fail")
    fail.add_argument("--claim", type=Path, required=True)
    fail.add_argument("--reason", required=True, choices=["search_unavailable", "sources_unavailable",
                      "validation_failed", "delivery_failed", "internal_error"])
    args = parser.parse_args()
    try:
        url = urlsplit(args.endpoint)
        port = url.port
        if (url.username or url.password or url.path not in {"", "/"} or url.query or url.fragment
                or not ((url.scheme == "https" and url.hostname == "grandpaamu.com" and port in {None, 443})
                        or (url.scheme == "http" and url.hostname == "127.0.0.1" and port is not None))):
            raise ValueError("仅允许即时 AI 正式 HTTPS 域名或本机回环验收地址")
        mode = args.token_file.stat().st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            raise ValueError("令牌须保存在权限为 0600 的私有文件")
        with args.token_file.open(encoding="ascii") as handle:
            token = handle.read(160).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token):
            raise ValueError("令牌格式无效")
        payload = {"action": args.action}
        if args.action == "claim" and args.day:
            payload["day"] = args.day
        if args.action != "claim":
            lease = json.loads(args.claim.read_text(encoding="utf-8"))
            if lease.get("state") != "claimed":
                raise ValueError("请使用成功领取的任务回执")
            payload["run_id"] = lease["run_id"]
        if args.action == "submit":
            report = json.loads(args.report.read_text(encoding="utf-8"))
            if report.get("day") != lease["day"]:
                raise ValueError("报告日期与领取回执不一致")
            payload.update(report=report, base_revision=lease["base_revision"])
        if args.action == "fail":
            payload.update(day=lease["day"], reason=args.reason)
        result = send(args.endpoint.rstrip("/") + "/api/robots/gpt/worker", token, payload)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, AttributeError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
