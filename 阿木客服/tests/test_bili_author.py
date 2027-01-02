"""Synthetic Bilibili comments. No real platform, accounts or posted replies."""
import sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Desk, BILI_AUTHOR_SCHEMA
from browser import Job, work_url

SOURCE='哔哩哔哩浏览器'
VIDEO='bili:BV1234554321'
QUESTION=dict(cid='web-101',uid='1010',name='同名',body='这是什么木头？')
RESPONSE=dict(cid='web-102',uid='2020',name='同名',parent='web-101',body='测试木料')
OWNER=dict(RESPONSE,mine=True,ownerVerified=True)

class BiliAuthorTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.open()

    def open(self):
        self.d=Desk(self.root)
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)

    def add(self,*rows,vid=VIDEO,source=SOURCE):
        return self.d.ingest(rows,dict(item=vid,title='模拟作品',account='哔哩哔哩网页'),source)

    def snapshot(self):
        return {table:[tuple(row) for row in self.d.conn.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                for table in ('comments','history','reply_log','action_kinds','draft_review','knowledge')}

    def check_thread(self):
        page=self.d.listpage(dict(platform='bili',tag='8'))
        self.assertEqual(page['bucket'][8],1)
        self.assertEqual([r['id'] for r in page['items']],[2])
        row=self.d.detail(2)
        self.assertEqual((row['phase'],row['kb'],row['canReply']),('作者回复','skip',False))
        self.assertFalse(row['hasAuthorReply'] or row['inquiry'])
        self.assertEqual(self.d.listpage(dict(state='作者回复'))['total'],1)
        self.assertEqual(self.d.listpage(dict(lane='todo'))['total'],0)
        self.assertEqual(self.d.listpage(dict(lane='done'))['total'],0)
        found=self.d.listpage(dict(platform='bili',lane='verify'))['items']
        self.assertEqual([(r['id'],r['hasAuthorReply']) for r in found],[(1,True)])
        question=self.d.detail(1)
        self.assertEqual(question['proof'],'检测到作者回复')
        self.assertTrue(question['hasAuthorReply'])
        self.assertFalse(question['canReply'])
        self.assertEqual(question['thread'][0]['tags'],'8')
        for r in (question,row):
            with self.assertRaises(ValueError):self.d.call('save',dict(r,draft='禁止重复处理'))

    def test_same_user_preview_uses_each_comments_verified_author_flag(self):
        unverified=dict(RESPONSE,cid='web-103',body='另一条同名留言',parent='')
        self.assertEqual(self.add(QUESTION,RESPONSE,unverified)['added'],3)
        self.assertNotEqual(self.d.detail(3)['related'][0]['tags'],'8')
        self.assertEqual(self.add(OWNER)['duplicate'],1)
        other=self.d.detail(3)['related'][0]
        self.assertEqual((other['id'],other['name'],other['tags']),(2,OWNER['name'],'8'))
        self.assertNotEqual(self.d.detail(2)['related'][0]['tags'],'8')
        self.assertNotEqual(self.d.detail(1)['tags'],'8')

    def test_new_author_in_approximate_thread(self):
        self.assertEqual(self.add(QUESTION,OWNER)['added'],2)
        self.check_thread()
        self.assertEqual(self.add(QUESTION,OWNER)['duplicate'],2)
        self.check_thread()

    def test_repeat_enriches_only_evidence(self):
        self.add(QUESTION,RESPONSE)
        self.assertEqual(self.d.listpage(dict(lane='verify'))['total'],2)
        before=self.snapshot()
        self.assertEqual(self.add(QUESTION,dict(OWNER,likes=29))['duplicate'],2)
        self.check_thread()
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.add(OWNER)['added'],0)
        self.d.conn.executescript(BILI_AUTHOR_SCHEMA)
        self.assertEqual(self.d.conn.execute('SELECT COUNT(*) FROM bili_authors').fetchone()[0],1)
        self.d.conn.close()
        self.open()
        self.check_thread()
        self.assertEqual(before,self.snapshot())
        self.assertIn('作者回复',self.d.export(dict(tag='8')).read_text(encoding='utf-8-sig'))

    def test_late_confirmation_requires_exact_match(self):
        self.add(QUESTION,RESPONSE)
        self.d.listpage({})
        before=self.snapshot()
        counts=lambda:[self.d.conn.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
                       for t in ('batches','intake','arrivals')]
        original=counts()
        args=[VIDEO,RESPONSE['cid'],RESPONSE['uid'],RESPONSE['body'],QUESTION['cid']]
        with self.d.conn:
            for index,value in [(0,'bili:av456'),(1,'web-103'),(2,'1010'),(2,''),(2,'同名'),(3,'其他内容'),(4,'')]:
                attempt=args.copy()
                attempt[index]=value
                self.assertFalse(self.d.mark_bili_author(*attempt))
            self.assertTrue(self.d.mark_bili_author(*args))
            self.assertFalse(self.d.mark_bili_author(*args))
        self.check_thread()
        self.assertEqual(before,self.snapshot())
        self.assertEqual(original,counts())

    def test_no_inference_from_nickname_or_wrong_origin(self):
        self.add(QUESTION,RESPONSE)
        self.add(dict(OWNER,ownerVerified=False))
        self.add(dict(OWNER,ownerVerified='true'))
        self.add(dict(OWNER,mine=False))
        self.add(OWNER,source='文件')
        self.add(OWNER,vid='bili:av777')
        self.assertNotEqual(self.d.detail(2)['tags'],'8')
        self.assertFalse(self.d.detail(1)['hasAuthorReply'])
        self.assertEqual(self.d.listpage(dict(platform='bili',work='all',tag='8'))['total'],1)

    def test_preserve_manual_confirmation(self):
        self.add(QUESTION,RESPONSE)
        self.d.call('reply.record',dict(self.d.detail(2),action='done',operator='模拟处理人',
                    confirmed=True,content='模拟人工记录'))
        old=self.snapshot()
        self.add(OWNER)
        self.assertEqual(self.d.detail(2)['proof'],'人工确认')
        self.assertEqual(old,self.snapshot())

    def test_large_thread_late_owner_and_peer_not_a_receipt(self):
        question=dict(QUESTION,cid='321')
        owner=dict(OWNER,parent='321',cid='1001')
        self.add(question,*(dict(QUESTION,cid=str(350+n),uid=str(530+n),parent='321') for n in range(29)))
        self.add(owner)
        self.add(dict(QUESTION,cid='1002',uid='999',parent='321'))
        self.assertEqual(self.d.listpage(dict(lane='verify'))['total'],31)
        self.assertEqual(self.d.listpage(dict(lane='done'))['total'],0)
        detail=self.d.detail(32)
        self.assertTrue(detail['hasAuthorReply'])
        self.assertEqual(detail['phase'],'待核对')
        self.assertIn('8',[r['tags'] for r in detail['thread']])
        self.assertEqual(detail['thread'][0]['id'],1)

    def job(self):
        job=Job(work_url('https://www.bilibili.com/video/'+VIDEO.split(':')[1]),'chrome')
        job.index_existing(self.d)
        return job

    def test_job_late_profile_updates_evidence_not_totals_or_batches(self):
        job=self.job()
        root=dict(QUESTION,key='fallback-root',parent='')
        reply=dict(RESPONSE,key='fallback-child',parent=root['key'])
        self.assertEqual(job.ingest(self.d,[root,reply]),2)
        self.assertEqual(job.stats['approximate'],2)
        original=self.snapshot()
        stats=job.stats.copy()
        self.assertEqual(self.d.listpage(dict(tag='8'))['total'],0)
        for _ in range(2):
            self.assertEqual(job.ingest(self.d,[root,dict(reply,mine=True,ownerVerified=True)]),0)
            self.assertEqual(job.stats,stats)
            self.assertEqual(self.d.conn.execute('SELECT COUNT(*) FROM batches').fetchone()[0],1)
        self.check_thread()
        self.assertEqual(self.snapshot(),original)

    def test_job_old_id_needs_fresh_author_identity(self):
        root=dict(QUESTION,key='id:101',parent='')
        reply=dict(RESPONSE,key='id:102',parent=root['key'])
        self.assertEqual(self.job().ingest(self.d,[root,reply]),2)
        before=self.snapshot()
        again=self.job()
        self.assertIn('102',again.prior)
        known=dict(key=reply['key'],parent=root['key'],uid=reply['uid'],
                   mine=True,ownerVerified=True,known=True)
        self.assertEqual(again.ingest(self.d,[root,known]),2)
        self.assertEqual(again.stats['duplicate'],2)
        self.assertNotEqual(self.d.detail(2)['tags'],'8')
        final=self.job()
        self.assertEqual(final.ingest(self.d,[root,dict(reply,mine=True,ownerVerified=True)]),2)
        self.assertEqual((final.stats['added'],final.stats['duplicate']),(0,2))
        self.check_thread()
        self.assertEqual(self.snapshot(),before)

if __name__=='__main__':unittest.main()
