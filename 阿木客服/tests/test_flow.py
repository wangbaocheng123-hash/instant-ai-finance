"""No external requests. Test acquisition and reply safety with synthetic rows."""
import tempfile, sys, unittest, json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Desk
from browser import Job, work_url

WORK='https://www.douyin.com/video/123450001'

def row(k,body='什么木头？',parent='',**extra):
    return dict(cid=str(k),body=body,name='示例',uid=str(k),parent=str(parent),**extra)

class FlowTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.root=Path(self.dir.name)
        self.d=Desk(self.root)
        self.cfg=dict(account='抖音网页',item='dy:123450001',url=WORK)
        self.offline=patch('connect.reply',side_effect=AssertionError('unexpected publish')).start()

    def tearDown(self):
        self.d.web.close()
        self.d.conn.close()
        self.dir.cleanup()
        patch.stopall()
        self.offline.assert_not_called()

    def count(self,lane):return self.d.listpage(dict(lane=lane))['total']

    def record(self,r,action,**p):
        return self.d.call('reply.record',dict(r,action=action,operator='测试客服',**p))

    def add(self,*rows,run=None):
        return self.d.ingest(rows,self.cfg,'抖音浏览器',run=run)

    def restart(self):
        self.d.conn.close()
        self.d=Desk(self.root)

    def test_new_across_batches(self):
        self.add(row(1,'这个多少钱？'),row(2,'真好看'),run='first')
        self.add(row(3,'能帮我做一个吗'),row(4),row(5,'谢谢',mine=True),run='first')
        self.assertEqual([self.count(k) for k in ['fresh','ask','buy','custom','chat','todo']],[5,3,1,1,1,3])
        self.restart()
        self.assertEqual(self.count('ask'),3)
        self.add(row(1,'这个多少钱？'),row(6,'太好了！'))
        self.assertEqual([self.count(k) for k in ['fresh','ask','todo']],[1,0,3])
        self.add(row(6,'太好了！'))
        self.assertEqual(self.count('fresh'),0)
        self.assertEqual(self.count('todo'),3)
        self.assertEqual(self.d.listpage(dict(lane='todo',tag='1'))['total'],1)

    def test_question_language_and_rhetorical_replies(self):
        self.add(row(1,'不用这么麻烦'),row(2,'这是什么木头'),row(3,'这图纸怎么用？'),
                 row(4,'这么做没什么关系'),row(5,'这个有链接吗？'),row(6,'能定制吗？多少钱？'))
        self.assertEqual(self.count('ask'),4)
        self.assertEqual(self.count('buy'),2)
        self.assertEqual(self.count('custom'),1)
        self.assertEqual(self.count('chat'),2)
        self.d.call('tag',dict(self.d.detail(2),tags=[6]))
        self.assertEqual(self.count('todo'),3)

    def test_purchase_not_confused_with_purchase_history(self):
        self.add(row(1,'能买到同款吗？'),row(2,'上周买的东西还没发货'))
        self.assertEqual(self.count('buy'),1)
        self.assertEqual(self.d.get(2)['tags'],'2')
        self.assertEqual(self.count('ask'),2)

    def test_two_desks_cannot_claim_one_reply(self):
        self.add(row(1))
        r=self.d.call('save',dict(self.d.detail(1),draft='示例'))
        ok=self.d.call('kb.approve',r)
        second=Desk(self.root)
        try:
            self.assertEqual(second.listpage(dict(lane='todo'))['total'],1)
            self.record(ok,'claim')
            with self.assertRaises(ValueError):
                second.call('reply.record',dict(ok,action='claim',operator='另一位'))
            self.assertEqual(second.listpage(dict(lane='todo'))['total'],0)
        finally:second.conn.close()

    def test_read_only_duplicates_and_new_reply(self):
        self.add(row(1,likes=2))
        self.d.call('save',dict(self.d.detail(1),draft='请稍候'))
        old=self.d.get(1)
        res=self.d.ingest([row(1,likes=800),row(2,parent=1)],dict(self.cfg,title='新标题'))
        self.assertEqual((res['added'],res['duplicate']),(1,1))
        self.assertEqual(self.d.get(1),old)
        self.assertEqual(self.count('ask'),1)
        self.assertEqual(self.count('todo'),2)
        self.assertEqual(self.d.detail(2)['parent'],'1')
        self.assertEqual(self.d.listpage(dict(state='已生成草稿'))['total'],1)

    def test_skip_payload_and_verify_thread(self):
        self.add(row(1))
        job=Job(work_url(WORK),'chrome')
        job.index_existing(self.d)
        self.assertEqual(job.state()['known'],['1'])
        job.ingest(self.d,[dict(key='id:1',known=True,parent='',uid='1'),
            dict(key='id:2',name='乙',uid='2',parent='id:1',body='多少钱？')])
        self.assertEqual((job.stats['duplicate'],job.stats['added'],job.stats['replies']),(1,1,1))
        self.assertEqual(self.d.get(2)['parent'],'1')
        job.ingest(self.d,[dict(key='id:9',known=True,parent='',uid='9')])
        self.assertEqual(job.invalid,1)

    def test_late_author_reply_preserves_original(self):
        self.add(row(1))
        old=self.d.get(1)
        self.add(row(2,'示例解答',1,mine=True))
        self.assertEqual(self.d.get(1),old)
        self.assertEqual(self.count('done'),0)
        self.assertEqual(self.count('verify'),1)
        self.assertEqual(self.d.detail(1)['proof'],'检测到作者回复')
        self.assertEqual(self.count('todo'),0)
        self.assertEqual(self.d.detail(1)['log'][0]['content'],'示例解答')
        self.add(row(2,'示例解答',1,mine=True))
        self.assertEqual(len(self.d.detail(1)['log']),1)
        self.assertFalse(self.d.detail(1)['canReply'])
        self.assertEqual(self.d.call('batch',{}),0)
        second=dict(self.cfg,item='dy:123450002',url='https://www.douyin.com/video/123450002')
        self.assertEqual(self.d.ingest([row(1)],second)['added'],1)
        self.assertEqual(self.count('todo'),1)

    def test_ambiguous_thread_and_ids(self):
        self.add(row(1),row(2,parent=1),row(3,'示例回复',1,mine=True))
        self.assertEqual(self.count('verify'),2)
        self.assertEqual(self.count('done'),0)
        self.add(row('web-fallback'))
        self.assertEqual(self.count('verify'),3)
        self.add(row(5))
        self.assertEqual(self.add(row(5,'不同的原文'))['skipped'],1)
        self.assertEqual(self.d.detail(5)['phase'],'待核对')
        self.assertEqual(self.count('todo'),0)

    def test_claim_confirm_guard_and_notes(self):
        self.add(row(1))
        initial=self.d.detail(1)
        r=self.d.call('save',dict(initial,draft='示例答复'))
        with self.assertRaises(ValueError):self.record(r,'claim')
        ok=self.d.call('kb.approve',r)
        locked=self.record(ok,'claim',note='已接手')
        self.assertEqual(locked['phase'],'回复中')
        self.assertFalse(locked['ready'])
        self.assertEqual((self.count('busy'),self.count('todo')),(1,0))
        with self.assertRaises(ValueError):self.record(ok,'claim')
        self.restart()
        for op in ('kb.copy','kb.generate','send','state','save'):
            with self.assertRaises(ValueError):self.d.call(op,dict(ok,state='待回复',confirm='1'))
        uncertain=self.record(self.d.detail(1),'uncertain',note='浏览器中断')
        self.assertEqual(uncertain['phase'],'待核对')
        with self.assertRaises(ValueError):self.record(uncertain,'done',content='示例')
        with self.assertRaises(ValueError):self.record(uncertain,'release',confirmed=True,note='')
        done=self.record(uncertain,'done',content='平台核实正文',confirmed=True,note='原作品已确认')
        self.assertEqual(self.count('done'),1)
        self.assertEqual(done['proof'],'人工确认')
        self.assertEqual(self.count('verify'),0)
        self.assertEqual(done['log'][0]['content'],'平台核实正文')
        self.assertTrue(done['log'][0]['ts'])
        with self.assertRaises(ValueError):self.record(done,'release',note='不应允许',confirmed=True)
        final=self.record(done,'note',note='后续备注')
        self.assertEqual(final['phase'],'已回复')
        self.assertEqual(final['log'][1]['operator'],'测试客服')
        self.assertEqual(self.add(row(1,likes=50))['duplicate'],1)
        self.assertEqual(self.d.detail(1)['log'],final['log'])

    def test_cannot_replay_approved_copy(self):
        self.add(row(1))
        r=self.d.call('save',dict(self.d.detail(1),draft='已审核答复'))
        ok=self.d.call('kb.approve',r)
        self.assertEqual(self.d.call('kb.copy',ok),ok['draft'])
        with self.assertRaises(ValueError):self.d.call('kb.copy',ok)
        released=self.record(self.d.detail(1),'release',confirmed=True,note='原作品无此回复')
        self.assertEqual(released['phase'],'已生成草稿')
        with self.assertRaises(ValueError):self.d.call('kb.copy',ok)
        self.assertEqual(self.count('todo'),1)

    def test_no_reply_and_batch(self):
        self.add(row(1))
        skipped=self.record(self.d.detail(1),'skip',note='已线下处理')
        self.assertEqual(self.count('todo'),0)
        self.assertEqual(self.d.listpage(dict(state='无需回复'))['total'],1)
        self.assertEqual(self.d.call('batch',{}),0)
        with self.assertRaises(ValueError):self.record(skipped,'claim')
        with self.assertRaises(ValueError):self.record(skipped,'release')
        self.record(skipped,'release',note='已核实未回复',confirmed=True)
        self.assertEqual(self.count('todo'),1)

    def test_legacy_last_run_only_when_unambiguous(self):
        self.add(row(1))
        self.d.call('latest.status',{})
        db=self.d.conn
        stamp=self.d.get(1)['received']
        last=dict(startedAt=stamp,finishedAt=stamp,item=self.cfg['item'],published='2025-03-01 08:11',added=1)
        with db:
            db.execute("DELETE FROM arrivals")
            db.execute("DELETE FROM intake")
            db.execute("INSERT INTO latest_runs VALUES('fixture','demo',1,0,?)",(json.dumps(last),))
        self.restart()
        self.assertEqual(self.count('fresh'),1)
        with self.d.conn:
            self.d.conn.execute("UPDATE latest_runs SET report=?",(json.dumps(dict(last,added=2)),))
        self.restart()
        self.assertEqual(self.count('fresh'),0)
        self.assertEqual(self.count('todo'),1)

if __name__=='__main__':unittest.main(verbosity=2)
