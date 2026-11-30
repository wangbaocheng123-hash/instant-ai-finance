"""Discover public Zijin filings; Compass verifies PDFs and owns its buyback ledger.

Only recent disclosure metadata travels across loopback. No investment state,
model requests, inferred trading days or accumulated-money arithmetic here.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request
from zoneinfo import ZoneInfo

from .collectors import Entry, Source
from .database import connect, transaction

SOURCE_LISTINGS = {'zijin-a-disclosures': 'A', 'zijin-h-disclosures': 'H'}
TARGET_PATH = '/api/v1/integrations/instant-ai/buybacks'
TARGET = 'http://127.0.0.1:32180' + TARGET_PATH
DISPATCH_LOCK = threading.Lock()
SHANGHAI = ZoneInfo('Asia/Shanghai')


def _iso(now: datetime) -> str:
    return now.astimezone(UTC).replace(microsecond=0).isoformat()


def listing_url(listing: str) -> str:
    if listing not in {'A', 'H'}:
        raise ValueError('不支持的紫金公告栏目')
    return f'https://www.zjky.cn/investor/{listing}gu.jsp?nowPage=1'


def document_url(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or parsed.netloc != 'www.zjky.cn' or parsed.query or parsed.fragment
            or not re.fullmatch(r'/upload/file/20\d{2}/\d{2}/\d{2}/[a-z0-9]{24,48}\.pdf', parsed.path, re.I)):
        raise ValueError('须使用紫金官网公开公告PDF')
    return value


def parse_disclosures(body: bytes) -> list[Entry]:
    text = body.decode('utf-8')
    if '紫金矿业' not in text:
        raise ValueError('公告目录未通过公司身份核验')
    entries = []
    links = re.findall(r'<a\b[^>]*href="(/upload/file/[^"<>]+\.pdf)"[^>]*title="([^"<>]+)"[^>]*>([\s\S]*?)</a>', text, re.I)
    if not links:
        raise ValueError('公告目录格式已变化，未将空结果当作无回购')
    for href, title, content in links:
        if not re.search(r'回[购購]|翌日披露', title):
            continue
        date = re.search(r'(20\d{2})\s*/\s*(\d{2})\s*/\s*(\d{2})', re.sub(r'<[^>]*>', ' ', content))
        if not date:
            raise ValueError('官网公告缺少明确披露日期')
        published = datetime.fromisoformat('-'.join(date.groups())).replace(tzinfo=SHANGHAI)
        url = document_url('https://www.zjky.cn' + href)
        entries.append(Entry(url, title.strip(), url, '官网只标注披露日期；具体发布时间和实际买入日须分别核验。',
                             published.astimezone(UTC).isoformat(), publisher='紫金矿业', publisher_url='https://www.zjky.cn/'))
    return entries


def enqueue_disclosure(db, source: Source, entry: Entry, *, now: datetime) -> None:
    listing = SOURCE_LISTINGS.get(source.key)
    if listing is None or source.url != listing_url(listing):
        raise ValueError('未核验的紫金公告来源')
    published = datetime.fromisoformat(entry.published_at).astimezone(SHANGHAI).date()
    today = now.astimezone(SHANGHAI).date()
    if not today - timedelta(days=7) <= published <= today:
        return
    expires = datetime.combine(published + timedelta(days=7), datetime.min.time(), SHANGHAI)
    if expires <= now:
        return
    url = document_url(entry.url)
    key = 'zijin-buyback:' + hashlib.sha256(url.encode()).hexdigest()[:40]
    existing = db.execute('SELECT payload_json,source_id FROM zijin_buyback_disclosures WHERE disclosure_key=?', (key,)).fetchone()
    if existing:
        prior = json.loads(existing['payload_json'])
        enabled = db.execute('SELECT enabled FROM sources WHERE id=?', (existing['source_id'],)).fetchone()
        if prior['title'] == entry.title and prior['publishedOn'] == published.isoformat() and enabled and enabled[0]:
            return
    fingerprint = hashlib.sha256(json.dumps([url, entry.title, published.isoformat(), listing], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    candidate = {'key': key, 'fingerprint': fingerprint, 'title': entry.title, 'url': url,
                 'publishedOn': published.isoformat(), 'listing': listing}
    db.execute('''INSERT INTO zijin_buyback_disclosures(disclosure_key,source_id,fingerprint,payload_json,first_seen_at,expires_at)
        VALUES(?,?,?,?,?,?) ON CONFLICT(disclosure_key) DO UPDATE SET
        status=CASE WHEN fingerprint<>excluded.fingerprint THEN 'pending' ELSE status END,
        receipt_json=CASE WHEN fingerprint<>excluded.fingerprint THEN '{}' ELSE receipt_json END,
        last_error=CASE WHEN fingerprint<>excluded.fingerprint THEN '' ELSE last_error END,
        next_attempt_at=CASE WHEN fingerprint<>excluded.fingerprint THEN '' ELSE next_attempt_at END,
        attempts=CASE WHEN fingerprint<>excluded.fingerprint THEN 0 ELSE attempts END,
        fingerprint=excluded.fingerprint,payload_json=excluded.payload_json,source_id=excluded.source_id,
        expires_at=excluded.expires_at''',
        (key, source.id, fingerprint, json.dumps(candidate, ensure_ascii=False), _iso(now),
         _iso(expires)))


def collect_disclosures(*, path: object = None, now: datetime | None = None, collector=None) -> dict[str, Any]:
    from .collectors import collect_source
    from .service import _source_from_row, _source_failure_delay, _source_schedule
    now = now or datetime.now(UTC)
    at = _iso(now)
    with transaction(path) as db:
        db.execute("""UPDATE notification_outbox SET status='dismissed',dismissed_at=?
            WHERE status='pending' AND json_extract(reason_json,'$.buyback_notice_key') IS NOT NULL
            AND json_extract(reason_json,'$.source_key') IN (SELECT key FROM sources WHERE enabled=0)""", (at,))
        sources = db.execute("SELECT * FROM sources WHERE enabled=1 AND kind='zijin_disclosure'").fetchall()
    report = {'checkedAt': at, 'sources': 0, 'found': 0, 'failed': 0}
    for row in sources:
        if row['next_fetch_at'] and row['next_fetch_at'] > at:
            continue
        source = _source_from_row(row)
        try:
            result, entries, _hash, _raw_path = (collector or collect_source)(source)
            with transaction(path) as db:
                for entry in entries:
                    enqueue_disclosure(db, source, entry, now=now)
                next_at = _iso(now + timedelta(seconds=_source_schedule(source)[1]))
                db.execute('''UPDATE sources SET etag=?,last_modified=?,last_success_at=?,last_error=NULL,
                    last_item_count=?,last_attempt_at=?,next_fetch_at=?,failure_count=0,updated_at=? WHERE id=?''',
                    (result.etag, result.last_modified, at, len(entries), at, next_at, at, source.id))
            report['sources'] += 1
            report['found'] += len(entries)
        except Exception as error:
            count = int(row['failure_count'] or 0) + 1
            with transaction(path) as db:
                db.execute('''UPDATE sources SET last_error=?,last_attempt_at=?,next_fetch_at=?,failure_count=?,updated_at=? WHERE id=?''',
                    (type(error).__name__ + ': 官方公告读取待重试', at,
                     _iso(now + timedelta(seconds=_source_failure_delay(source, count, error))), count, at, source.id))
            report['failed'] += 1
    return report


def _post(url: str, payload: dict) -> dict:
    u = urlsplit(url)
    if (u.scheme != 'http' or u.hostname not in {'127.0.0.1', 'localhost', '::1'} or u.username or u.password
            or u.path != TARGET_PATH or u.query or u.fragment):
        raise ValueError('回购资料只能交给本机罗盘专用接口')
    from .future_events import _NoRedirect
    from urllib.request import build_opener
    req = Request(url, data=json.dumps(payload, ensure_ascii=False).encode(), method='POST',
                  headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    with build_opener(_NoRedirect()).open(req, timeout=55) as response:
        raw = response.read(64 * 1024 + 1)
    if len(raw) > 64 * 1024:
        raise ValueError('回购回执超过上限')
    return json.loads(raw)


def _record_receipt(db, row, receipt: dict, now: datetime) -> None:
    if (receipt.get('key') != row['disclosure_key'] or receipt.get('fingerprint') != row['fingerprint']
            or receipt.get('status') not in {'updated', 'unchanged', 'review', 'notice', 'irrelevant'}):
        raise ValueError('罗盘未返回匹配的回购资料回执')
    candidate = json.loads(row['payload_json'])
    if receipt.get('url') != candidate['url'] or receipt.get('publishedOn') != candidate['publishedOn']:
        raise ValueError('回执公告身份不匹配')
    notices = receipt.get('notices', [])
    if not isinstance(notices, list) or len(notices) > 20:
        raise ValueError('回购提醒回执无效')
    source_row = db.execute('SELECT * FROM sources WHERE id=?', (row['source_id'],)).fetchone()
    if source_row and source_row['enabled']:
        from .service import _source_from_row, _upsert_entry
        from .rules import Analysis
        source = _source_from_row(source_row)
        for notice in notices:
            if (not isinstance(notice, dict) or not re.fullmatch('[a-f0-9]{64}', str(notice.get('key', '')))
                    or not isinstance(notice.get('title'), str) or not isinstance(notice.get('body'), str)
                    or len(notice['title']) > 160 or len(notice['body']) > 1800):
                raise ValueError('回购提醒内容无效')
            summary = notice['body'] + f" 官网披露日期：{candidate['publishedOn']}；消息时间为系统核验时间，非原始首次发布时间。"
            entry = Entry(notice['key'], notice['title'], candidate['url'], summary, None,
                          publisher='紫金矿业', publisher_url='https://www.zjky.cn/')
            identity = 'zijin-buyback-notice:' + notice['key']
            _upsert_entry(db, source, entry, notice['key'], '', 'application/json', 200,
                          canonical_identity=identity, observed_at=_iso(now),
                          analysis_override=Analysis(['紫金矿业', '黄金', '铜/有色'], ['紫金矿业'],
                                                     '回购公告待核验' if receipt['status'] == 'review' else '公司回购披露', 92))
            canonical = hashlib.sha256(identity.encode()).hexdigest()
            item = db.execute('SELECT id FROM items WHERE canonical_key=?', (canonical,)).fetchone()
            for n in db.execute('SELECT id,reason_json FROM notification_outbox WHERE item_id=?', (item[0],)).fetchall():
                reason = json.loads(n['reason_json'])
                reason.update(buyback_notice_key=notice['key'], buyback_body=notice['body'], buyback_status=receipt['status'])
                db.execute('UPDATE notification_outbox SET reason_json=? WHERE id=?', (json.dumps(reason, ensure_ascii=False), n['id']))
    db.execute("UPDATE zijin_buyback_disclosures SET status='delivered',receipt_json=?,attempts=0,last_error='' WHERE disclosure_key=? AND fingerprint=?",
               (json.dumps(receipt, ensure_ascii=False), row['disclosure_key'], row['fingerprint']))


def dispatch_disclosures(*, path: object = None, now: datetime | None = None, assignment_fetcher=None, sender=None,
                         target_url: str = TARGET) -> dict[str, Any]:
    from .watch_events import _fetch_payload, DEFAULT_COMPASS_EVENTS_URL
    now = now or datetime.now(UTC)
    at = _iso(now)
    result = {'state': 'idle', 'delivered': 0, 'failed': 0}
    if not DISPATCH_LOCK.acquire(blocking=False):
        return {**result, 'state': 'running'}
    try:
        with transaction(path) as db:
            db.execute('DELETE FROM zijin_buyback_disclosures WHERE expires_at<=?', (at,))
            if not db.execute('SELECT 1 FROM zijin_buyback_disclosures LIMIT 1').fetchone():
                return result
        try:
            assignment = (assignment_fetcher or _fetch_payload)(DEFAULT_COMPASS_EVENTS_URL).get('zijinBuybackIngestion', {})
            if assignment.get('contractVersion') != 1 or not assignment.get('deliveryToken'):
                return {**result, 'state': 'waiting_receiver'}
        except Exception:
            return {**result, 'state': 'waiting_receiver'}
        with transaction(path) as db:
            for row in db.execute('SELECT * FROM zijin_buyback_disclosures').fetchall():
                receipt = assignment.get('receipts', {}).get(row['disclosure_key'])
                if receipt and receipt.get('fingerprint') == row['fingerprint']:
                    next_check = datetime.fromisoformat(str(receipt.get('nextCheckAt', '')).replace('Z', '+00:00'))
                    stored = json.loads(row['receipt_json'] or '{}')
                    if next_check > now or receipt.get('checkedAt') != stored.get('checkedAt'):
                        _record_receipt(db, row, receipt, now)
                    if next_check <= now and row['status'] == 'delivered':
                        db.execute("UPDATE zijin_buyback_disclosures SET status='pending' WHERE disclosure_key=?", (row['disclosure_key'],))
                elif row['status'] == 'delivered' and assignment.get('inventoryComplete') is True:
                    db.execute("UPDATE zijin_buyback_disclosures SET status='pending',next_attempt_at='' WHERE disclosure_key=?", (row['disclosure_key'],))
            pending = db.execute("SELECT d.* FROM zijin_buyback_disclosures d JOIN sources s ON s.id=d.source_id WHERE s.enabled=1 AND d.status IN ('pending','failed') AND (d.next_attempt_at='' OR d.next_attempt_at<=?) ORDER BY json_extract(d.payload_json,'$.publishedOn'),first_seen_at LIMIT 12", (at,)).fetchall()
        for row in pending:
            try:
                response = (sender or _post)(target_url, {'contractVersion': 1, 'sourceSystem': 'instant-ai',
                    'deliveryToken': assignment['deliveryToken'], 'candidate': json.loads(row['payload_json'])})
                if response.get('ok') is not True:
                    raise ValueError('罗盘未确认回购资料')
                with transaction(path) as db:
                    _record_receipt(db, row, response.get('receipt', {}), now)
                result['delivered'] += 1
            except Exception as error:
                attempts = row['attempts'] + 1
                with transaction(path) as db:
                    db.execute("UPDATE zijin_buyback_disclosures SET status='failed',attempts=?,next_attempt_at=?,last_error=? WHERE disclosure_key=? AND fingerprint=?",
                        (attempts, _iso(now + timedelta(seconds=min(1800, 30 * 2 ** min(attempts, 6)))),
                         type(error).__name__ + ': 交接未确认，自动重试', row['disclosure_key'], row['fingerprint']))
                result['failed'] += 1
        return {**result, 'state': 'retrying' if result['failed'] else 'connected'}
    finally:
        DISPATCH_LOCK.release()


def buyback_snapshot(*, path: object = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    with connect(path) as db:
        sources = []
        for row in db.execute("SELECT * FROM sources WHERE kind='zijin_disclosure'"):
            last = datetime.fromisoformat(row['last_success_at']) if row['last_success_at'] else None
            state = 'disabled' if not row['enabled'] else 'error' if row['last_error'] else 'pending' if not last else 'stale' if now - last > timedelta(minutes=20) else 'ok'
            sources.append({'key': row['key'], 'name': row['name'], 'state': state, 'lastSuccessAt': row['last_success_at'] or ''})
        signals = []
        for row in db.execute('SELECT * FROM zijin_buyback_disclosures WHERE expires_at>? ORDER BY first_seen_at DESC LIMIT 30', (_iso(now),)):
            candidate = json.loads(row['payload_json'])
            receipt = json.loads(row['receipt_json'] or '{}')
            if receipt.get('status') == 'irrelevant':
                continue
            signals.append({**candidate, 'detectedAt': row['first_seen_at'], 'status': row['status'],
                'verification': receipt.get('status', 'pending'), 'summary': receipt.get('summary', ''),
                'pipelineStatus': '罗盘更新待重试' if row['status'] == 'failed' else '已更新罗盘回购计划' if receipt.get('status') == 'updated'
                    else '公告待核验，原台账保留' if receipt.get('status') == 'review' else '已核对，未重复计数' if row['status'] == 'delivered' else '等待罗盘核验公告'})
    return {'sources': sources, 'signals': signals, 'intervalSeconds': 300}
