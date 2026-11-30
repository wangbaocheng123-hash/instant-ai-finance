from __future__ import annotations

import json
import tempfile
import threading
import os
import shutil
import socket
import subprocess
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import urlopen, Request
from urllib.error import HTTPError

from instant_ai.collectors import Entry, FetchResult
from instant_ai.database import connect, initialize, seed_sources, transaction
from instant_ai.service import _source_from_row, _select_due_source_rows, dispatch_web_push_notifications
from instant_ai.zijin_buybacks import (parse_disclosures, enqueue_disclosure, collect_disclosures,
    dispatch_disclosures, buyback_snapshot, document_url, _post)

NOW = datetime(2026, 12, 1, 1, tzinfo=UTC)
URL = 'https://www.zjky.cn/upload/file/2026/11/30/' + 'a' * 32 + '.pdf'
HTML = ('紫金矿业 <a href="' + URL.split('www.zjky.cn')[1] + '" title="（H股）翌日披露报表"><span>2026 / 11 / 30</span></a>').encode()


class ZijinBuybackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'news.db'
        initialize(self.path); seed_sources(self.path)
        with connect(self.path) as db:
            self.source = _source_from_row(db.execute("SELECT * FROM sources WHERE key='zijin-h-disclosures'").fetchone())

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, entries=None):
        with transaction(self.path) as db:
            for entry in entries or parse_disclosures(HTML):
                enqueue_disclosure(db, self.source, entry, now=NOW)
        with connect(self.path) as db:
            return dict(db.execute('SELECT * FROM zijin_buyback_disclosures').fetchone())

    def receipt(self, row, *, notice='a' * 64, status='updated'):
        c = json.loads(row['payload_json'])
        return {**c, 'status': status, 'summary': '合成例：已核验实际回购并更新台账。',
                'notices': [{'key': notice, 'title': '紫金矿业实际回购更新', 'body': '合成例：2026-11-30买入100股，1250.00元。'}],
                'checkedAt': NOW.isoformat(), 'nextCheckAt': (NOW + timedelta(hours=6)).isoformat()}

    def assignment(self, receipts=None):
        return lambda _url: {'zijinBuybackIngestion': {'contractVersion': 1, 'deliveryToken': 'synthetic-token',
            'inventoryComplete': True, 'receipts': receipts or {}}}

    def test_official_index_retains_disclosure_date_separate_from_execution(self):
        entry = parse_disclosures(HTML)[0]
        self.assertEqual(entry.title, '（H股）翌日披露报表')
        self.assertEqual(entry.published_at, '2026-11-29T16:00:00+00:00')
        self.assertIn('具体发布时间和实际买入日须分别核验', entry.summary)
        self.assertEqual(parse_disclosures(HTML.replace(b'11 / 30', b'11 / 29'))[0].published_at, '2026-11-28T16:00:00+00:00', 'Use listed date, not upload path')
        with self.assertRaises(ValueError): parse_disclosures(b'<html>unrelated</html>')
        for url in [URL+'?token=x', URL.replace('www.zjky.cn', '127.0.0.1'), URL.replace('https:', 'http:'), URL.replace('www.zjky.cn','www.zjky.cn.evil.test')]:
            with self.assertRaises(ValueError): document_url(url)

    def test_recent_only_deduped_outbox_has_no_numbers_or_model_fields(self):
        self.add(); self.add()
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM zijin_buyback_disclosures').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM items').fetchone()[0], 0, 'Generic next-day heading is not an actual buyback')
            payload=db.execute('SELECT payload_json FROM zijin_buyback_disclosures').fetchone()[0]
            self.assertNotIn('amount',payload);self.assertNotIn('position',payload)
        old=Entry(URL+'x','旧回购公告',URL,'','2026-11-01T00:00:00+00:00')
        with transaction(self.path) as db:enqueue_disclosure(db,self.source,old,now=NOW)
        initialize(self.path)
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM zijin_buyback_disclosures').fetchone()[0],1)

    def test_both_sources_are_independent_owner_switchable_and_not_news_polled(self):
        with connect(self.path) as db:rows=db.execute("SELECT * FROM sources WHERE kind='zijin_disclosure'").fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(_select_due_source_rows(rows,NOW),([],2))
        collector=Mock(return_value=(FetchResult(200,'text/html',HTML,None,None),parse_disclosures(HTML),'a'*64,''))
        self.assertEqual(collect_disclosures(path=self.path,now=NOW,collector=collector)['sources'],2)
        self.assertEqual(collect_disclosures(path=self.path,now=NOW,collector=collector)['sources'],0)
        self.assertEqual(collector.call_count,2)
        with transaction(self.path) as db:db.execute("UPDATE sources SET enabled=0 WHERE kind='zijin_disclosure'")
        self.assertEqual(collect_disclosures(path=self.path,now=NOW+timedelta(hours=1),collector=collector)['sources'],0)

    def test_receipt_creates_gold_and_zijin_news_and_existing_phone_queue_once(self):
        row=self.add();receipt=self.receipt(row)
        with transaction(self.path) as db:
            db.execute("INSERT INTO web_push_subscriptions(id,endpoint,p256dh,auth_secret,created_at,updated_at) VALUES('phone','https://web.push.apple.com/synthetic','public','auth',?,?)",(NOW.isoformat(),NOW.isoformat()))
        sender=Mock(return_value={'ok':True,'receipt':receipt})
        self.assertEqual(dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=sender)['delivered'],1)
        for _ in range(2):dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment({row['disclosure_key']:receipt}),sender=sender)
        self.assertEqual(sender.call_count,1)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM items').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM notification_outbox').fetchone()[0],2)
            self.assertIn('黄金',json.loads(db.execute('SELECT topics_json FROM items').fetchone()[0]))
            self.assertIsNone(db.execute('SELECT published_at FROM items').fetchone()[0], 'Do not invent a precise original publication time')
        phone=Mock(available=True);phone.send.return_value=Mock(ok=True,status=201,expired=False,error='')
        dispatch_web_push_notifications(self.path,sender=phone)
        dispatch_web_push_notifications(self.path,sender=phone)
        self.assertEqual(phone.send.call_count,1)
        self.assertIn('1250.00',phone.send.call_args.args[1]['body'])
        self.assertTrue(phone.send.call_args.args[1]['tag'].startswith('instant-ai-buyback-'))

    def test_mismatched_receipt_and_transient_failure_retry_without_false_completion(self):
        row=self.add();receipt=self.receipt(row);receipt['fingerprint']='b'*64
        sender=Mock(return_value={'ok':True,'receipt':receipt})
        result=dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=sender)
        self.assertEqual(result['failed'],1)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT status FROM zijin_buyback_disclosures').fetchone()[0],'failed')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM notification_outbox').fetchone()[0],0)
        dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=sender)
        self.assertEqual(sender.call_count,1,'Backoff must be honored')
        self.assertEqual(dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=lambda _: {})['state'],'waiting_receiver')

    def test_revised_heading_cannot_display_an_old_receipt_as_current_verification(self):
        row=self.add()
        dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=lambda *_:{'ok':True,'receipt':self.receipt(row)})
        revised=parse_disclosures(HTML)[0]
        revised=Entry(revised.source_item_id,'翌日披露报表（修订）',revised.url,revised.summary,'2026-11-30T16:00:00+00:00')
        self.add([revised])
        signal=buyback_snapshot(path=self.path,now=NOW)['signals'][0]
        self.assertEqual(signal['status'],'pending')
        self.assertEqual(signal['verification'],'pending')
        self.assertNotIn('已更新',signal['pipelineStatus'])
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT expires_at FROM zijin_buyback_disclosures').fetchone()[0],'2026-12-07T16:00:00+00:00')

    def test_receiver_restore_and_lost_ack_repair_do_not_repeat_notifications(self):
        row=self.add();receipt=self.receipt(row);sender=Mock(return_value={'ok':True,'receipt':receipt})
        dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment({row['disclosure_key']:receipt}),sender=sender)
        self.assertEqual(sender.call_count,0,'Inventory can acknowledge a lost reply')
        dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=sender)
        self.assertEqual(sender.call_count,1,'A complete receiver inventory repairs a restored ledger')
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM notification_outbox').fetchone()[0],1)

    def test_expired_recheck_receipt_does_not_reset_failed_attempt_backoff(self):
        row=self.add();receipt=self.receipt(row)
        with transaction(self.path) as db:db.execute("UPDATE zijin_buyback_disclosures SET status='failed',receipt_json=?,attempts=3,next_attempt_at=?",(json.dumps(receipt),(NOW+timedelta(hours=8)).isoformat()))
        later=NOW+timedelta(hours=7);sender=Mock(side_effect=OSError('synthetic'))
        dispatch_disclosures(path=self.path,now=later,assignment_fetcher=self.assignment({row['disclosure_key']:receipt}),sender=sender)
        self.assertEqual(sender.call_count,0)
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT attempts FROM zijin_buyback_disclosures').fetchone()[0],3)

    def test_paused_source_cancels_pending_push_and_errors_show_in_snapshot(self):
        row=self.add();dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=self.assignment(),sender=lambda *_:{'ok':True,'receipt':self.receipt(row,status='review')})
        with transaction(self.path) as db:db.execute('UPDATE sources SET enabled=0 WHERE id=?',(self.source.id,))
        collect_disclosures(path=self.path,now=NOW,collector=Mock())
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT status FROM notification_outbox').fetchone()[0],'dismissed')
        snapshot=buyback_snapshot(path=self.path,now=NOW)
        self.assertEqual(snapshot['signals'][0]['verification'],'review')
        self.assertIn('待核验',snapshot['signals'][0]['pipelineStatus'])
        self.assertTrue(any(s['state']=='disabled' for s in snapshot['sources']))
        with self.assertRaises(ValueError):_post('https://example.com'+ '/api/v1/integrations/instant-ai/buybacks',{})

    def test_collection_failure_isolated_and_expired_disclosures_are_pruned(self):
        self.add();collector=Mock(side_effect=OSError('https://user:secret@host/ should never leak'))
        self.assertEqual(collect_disclosures(path=self.path,now=NOW,collector=collector)['failed'],2)
        snap=buyback_snapshot(path=self.path,now=NOW)
        self.assertTrue(all(s['state']=='error' for s in snap['sources']))
        with connect(self.path) as db:self.assertNotIn('secret',db.execute('SELECT last_error FROM sources WHERE id=?',(self.source.id,)).fetchone()[0])
        dispatch_disclosures(path=self.path,now=NOW+timedelta(days=8),assignment_fetcher=Mock())
        with connect(self.path) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM zijin_buyback_disclosures').fetchone()[0],0)

    @unittest.skipUnless(os.environ.get('COMPASS_SOURCE_ROOT'), 'Set COMPASS_SOURCE_ROOT for cross-service acceptance')
    def test_python_real_http_to_node_receipts_ledger_and_restart(self):
        root=Path(os.environ['COMPASS_SOURCE_ROOT']).resolve()
        data=Path(self.tmp.name)/'compass';data.mkdir()
        seed=data/'seed.json'
        seed.write_text(json.dumps({'version':1,'symbol':'601899.SH','coverageStart':'2022-01-01','asOf':'2026-11-30','plans':[
            {'approvedOn':'2026-11-19','minimumCents':100000,'maximumCents':500000,'priceLimitCents':2000,'plannedEndMonth':'2027-11',
             'approval':{'url':URL,'publishedOn':'2026-11-19','page':1},'changes':[],'result':None,'trades':[]}]}))
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        env={**os.environ,'TIME_COMPASS_DATA_DIR':str(data),'NODE_ENV':'test'}
        process=None
        def get(route):
            with urlopen(base+route,timeout=3) as response:return json.load(response)
        def start():
            nonlocal process
            process=subprocess.Popen([shutil.which('node'),str(Path(__file__).with_name('buyback_http_fixture.mjs')),str(root),str(data),str(seed),str(port)],
                env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for _ in range(80):
                try:
                    get('/api/v1/watch-events');return
                except OSError:time.sleep(.1)
            self.fail('Isolated buyback bridge did not start')
        def stop():
            if process and process.poll() is None:process.terminate();process.wait(timeout=5)
        try:
            start();row=self.add()
            call=Mock(side_effect=lambda _url,payload:_post(base+'/api/v1/integrations/instant-ai/buybacks',payload))
            result=dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=lambda _:get('/api/v1/watch-events'),sender=call)
            self.assertEqual(result['delivered'],1)
            view=get('/view');self.assertEqual(view['plans'][0]['amountCents'],125000);self.assertEqual(view['plans'][0]['dayCount'],1)
            dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=lambda _:get('/api/v1/watch-events'),sender=call)
            self.assertEqual(call.call_count,1)
            req=Request(base+'/api/v1/integrations/instant-ai/buybacks',data=b'{}',headers={'X-Forwarded-For':'203.0.113.1'},method='POST')
            with self.assertRaises(HTTPError) as error:urlopen(req,timeout=3)
            self.assertEqual(error.exception.code,403)
            stop();start()
            dispatch_disclosures(path=self.path,now=NOW,assignment_fetcher=lambda _:get('/api/v1/watch-events'),sender=call)
            self.assertEqual(call.call_count,1,'Restart must retain the verified receipt')
            self.assertEqual(get('/view')['plans'][0]['amountCents'],125000)
            with connect(self.path) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM notification_outbox').fetchone()[0],1)
            self.assertFalse((data/'时变罗盘数据.json').exists(),'Do not create or write investment state')
        finally:stop()


if __name__ == '__main__': unittest.main()
