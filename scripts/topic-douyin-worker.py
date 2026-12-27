"""One bounded poll against the owner-approved profile reader or authorized export.
Run on a collector with the existing Beijing signing environment. Never logs the payload.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import time
from urllib.parse import urlsplit
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "product"))
sys.path.insert(0, str(ROOT / "services/beijing-blogger-collector"))
from instant_ai.blogger_ingest import sign_manifest

PATH = "/api/topics/worker"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(base, payload):
    if base != "https://grandpaamu.com" and not (urlsplit(base).hostname == "127.0.0.1"
            and base == f"http://127.0.0.1:{urlsplit(base).port}"):
        raise ValueError("仅支持正式服务或回环联调")
    body = json.dumps(payload, ensure_ascii=False).encode()
    auth = sign_manifest(bytes.fromhex(os.environ["INSTANT_AI_BLOGGER_HMAC_SECRET_HEX"]), body,
                         node_id=os.environ["INSTANT_AI_BLOGGER_NODE_ID"],
                         key_id=os.environ["INSTANT_AI_BLOGGER_KEY_ID"], timestamp=int(time.time()),
                         nonce=secrets.token_hex(20), path=PATH)
    req = urllib.request.Request(base+PATH, body, headers={"Content-Type":"application/json", **auth.as_headers()})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=25) as res:
        return json.load(res)


def collect(job, config):
    from datetime import datetime, UTC
    author = job["author_id"]
    spec = config[author]
    if "export" in spec:
        # Locally authorized incremental JSON. Only the server-issued job/lease is returned.
        batch = json.loads(Path(spec["export"]).read_text(encoding="utf-8-sig"))
        if batch["author_id"] != author:
            raise ValueError("账号不匹配")
        return {k: batch[k] for k in ("works","status","checked_from","checked_until","next_cursor","error") if k in batch}
    from mx_agent.profile_reader import read_works
    from mx_agent.creator_tracking import profile_uid
    uid = profile_uid(spec["profile"])
    if not uid:
        raise ValueError("主页不在授权范围")
    works = read_works(uid)
    if not works:
        raise ValueError("未取得可核实的主页数据")
    end = datetime.fromisoformat(job["window_end"])
    start = datetime.fromisoformat(job["window_start"])
    now = datetime.now(UTC)
    rows = [dict(work_id=w.video_id, title=w.title, published_at=w.created_at.isoformat(),
                 collected_at=now.isoformat(), version=1, url=w.url, text_status="missing")
            for w in works if start <= w.created_at < end]
    return dict(works=rows, checked_from=min(w.created_at for w in works).isoformat(), checked_until=now.isoformat(),
                status="partial", next_cursor=max(w.video_id for w in works), error="仅主页可见作品，未确认完整覆盖")


def poll(base, config):
    job = post(base, {"action":"claim"})["job"]
    if job is None:
        return {"idle": True}
    try:
        batch = collect(job,config)
    except Exception:
        batch = dict(status="failed", error="未授权此账号、资料不可用或主页检查失败", next_cursor=job["cursor"])
    return post(base, dict(batch, action="submit", author_id=job["author_id"], job_id=job["job_id"], lease=job["lease"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="https://grandpaamu.com")
    parser.add_argument("--accounts", type=Path, required=True)
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    while True:
        try:
            result = poll(args.base,json.loads(args.accounts.read_text(encoding="utf-8-sig")))
            print("空闲" if result.get("idle") else f"回执 {result['status']}，确认 {sum(i['ok'] for i in result['items'])} 条")
        except Exception as exc:
            print("采集失败", type(exc).__name__, file=sys.stderr)
            if not args.loop:
                sys.exit(1)
        if not args.loop:
            break
        time.sleep(60)
