"""Offline creator-note discovery. No browser profile, website or live database."""
import sys, tempfile, unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from browser import DONE, LOGIN, PARTIAL, STOP, Bridge, Job
from core import Desk

OLD=dict(title='置顶的旧笔记',published='2026-11-10 12:00',item='a'*24)
NEW=dict(title='新笔记',published='2026-11-12 12:00',item='b'*24)
ROW=dict(key='id:q1',parent='',uid='sample',name='测试木友',body='这是什么木头？')
READ=dict(status='reading',item=NEW['item'],rows=[ROW],groups=[],ended=True,total=1)
XHS=dict(selected=['xhs'],engine='chrome',text='https://www.xiaohongshu.com/explore/'+NEW['item'])


class CreatorTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Desk(Path(tmp.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)
        for guard in (patch.object(Job,'start',lambda j,d:setattr(j,'started',True)),
                      patch('browser.subprocess.Popen',side_effect=AssertionError('offline only')),
                      patch('connect.reply',side_effect=AssertionError('no sending'))):
            guard.start()
            self.addCleanup(guard.stop)

    def begin(self,mode='latest',engine='chrome'):
        views=self.d.call('web.notes',dict(mode=mode,engine=engine))
        job=self.d.web.jobs[-1]
        self.assertEqual(views[-1]['key'],job.key)
        return job

    def catalog(self,j,notes=(OLD,NEW),latest=True):
        for _ in range(2):j.accept(self.d,dict(status='catalog',notes=list(notes),canLatest=latest))

    def finish(self,j,event):
        for _ in range(10):
            if j.finished:break
            j.accept(self.d,event)
        self.assertEqual(j.status,DONE,j.reason)

    def test_latest_repeat_preserves_inquiry_draft_and_knowledge(self):
        j=self.begin()
        packet=dict(status='catalog',notes=[OLD,NEW],canLatest=True)
        j.accept(self.d,packet)
        self.assertEqual(j.state()['noteIndex'],-1)
        j.accept(self.d,packet)
        self.assertEqual(j.state()['noteIndex'],1)
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        self.finish(j,READ)
        first=self.d.detail(1)
        self.assertEqual(first['vid'],'xhs:'+NEW['item'])
        self.d.call('kb.put',dict(scope=first['scope'],category='木材知识',title='用料',
                                    questions=ROW['body'],answer='模拟用材',enabled=True))
        self.d.call('save',dict(self.d.detail(1),draft='模拟草稿'))
        again=self.begin(engine='edge')
        self.catalog(again)
        again.accept(self.d,dict(status='bound',item=NEW['item']))
        self.assertIn('q1',again.state()['known'])
        known=dict(key='id:q1',parent='',uid='sample',known=True)
        self.finish(again,dict(READ,rows=[known]))
        self.assertEqual((again.stats['added'],again.stats['duplicate']),(0,1))
        self.assertEqual(self.d.listpage(dict(platform='xhs',lane='todo'))['total'],1)
        self.assertEqual((self.d.detail(1)['draft'],self.d.detail(1)['kb']),('模拟草稿','match'))

    def test_unknown_time_tie_and_unverified_order_require_manual_pick(self):
        for note,can in [(dict(OLD,published=''),False),(dict(OLD,published=NEW['published']),True),(OLD,False)]:
            j=self.begin()
            self.catalog(j,[note,NEW],can)
            self.assertEqual(j.state()['noteIndex'],-1)
            self.assertEqual(len(j.view()['notes']),2)
            self.d.call('web.stop',dict(key=j.key))

    def test_choose_rejects_stale_slot_after_list_changes(self):
        j=self.begin('choose')
        self.catalog(j)
        stale=next(n['slot'] for n in j.view()['notes'] if n['item']==OLD['item'])
        self.catalog(j,[NEW,dict(OLD,item='c'*24)])
        with self.assertRaises(ValueError):self.d.call('web.pick',dict(key=j.key,slot=stale))
        self.assertEqual(j.state()['noteIndex'],-1)
        pick=next(n['slot'] for n in j.view()['notes'] if n['item']==NEW['item'])
        self.d.call('web.pick',dict(key=j.key,slot=pick))
        self.assertEqual(j.state()['noteIndex'],0)
        ack=Future()
        j.inbox.put((dict(status='catalog',notes=[NEW,dict(OLD,item='c'*24)],canLatest=True),ack))
        self.d.call('web.poll',{})
        self.assertFalse(ack.result(timeout=1)['done'])
        self.assertEqual(ack.result()['note'],NEW)
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        self.finish(j,READ)

    def test_reordered_between_click_and_poll_cannot_open_wrong_note(self):
        j=self.begin('choose')
        self.catalog(j)
        self.d.call('web.pick',dict(key=j.key,slot=j.view()['notes'][0]['slot']))
        j.accept(self.d,dict(status='catalog',notes=[NEW,OLD],canLatest=True))
        self.assertEqual(j.status,PARTIAL)
        self.assertFalse(j.bound)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_refuse_unbound_switched_or_conflicting_note(self):
        for packets in [[READ],[dict(status='bound',item=OLD['item'])],
                        [dict(status='bound',item=NEW['item']),dict(READ,item=OLD['item'])]]:
            j=self.begin()
            self.catalog(j)
            for event in packets:j.accept(self.d,event)
            self.assertEqual(j.status,PARTIAL)
            self.assertEqual(self.d.listpage({})['all'],0)

    def test_wait_cancel_old_helper_and_failure(self):
        j=self.begin()
        for phase in ('access','login'):
            j.accept(self.d,dict(READ,status=phase))
            self.assertFalse(j.finished or j.seen)
        self.assertEqual(j.status,LOGIN)
        self.d.call('web.stop',dict(key=j.key))
        self.assertEqual(j.status,STOP)
        for status in ('legacy','closed'):
            j=self.begin()
            j.accept(self.d,dict(status=status))
            self.assertEqual(j.status,PARTIAL)
            self.assertTrue(j.reason)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_distinct_creator_failures_before_binding(self):
        for phase,part in [('noCards','卡片'),('noCover','封面'),('noJump','未打开笔记详情'),
                           ('changed','列表发生变化'),('mismatch','不符'),('unreadable','无法读取笔记详情'),
                           ('wrongPage','笔记管理'),('uncertain','选择已打开的笔记'),('other','离开')]:
            with self.subTest(phase=phase):
                j=self.begin()
                if phase not in ('noCards','wrongPage'):
                    self.catalog(j)
                    self.assertEqual(j.view()['title'],NEW['title'])
                j.accept(self.d,dict(READ,status=phase))
                self.assertEqual(j.status,PARTIAL)
                self.assertIn(part,j.reason)
                self.assertFalse(j.bound or j.seen)
                self.assertEqual(self.d.listpage({})['all'],0)

    def test_cover_opens_verified_detail_with_login_and_timeout(self):
        for timeout in (True,False):
            j=self.begin()
            self.catalog(j,[OLD,dict(NEW,item='')])
            for phase in ('opening','login','awaitNote'):
                j.accept(self.d,dict(status=phase))
                self.assertFalse(j.finished or j.bound or j.seen)
            self.assertIn('详情',j.status)
            self.assertFalse(j.reason)
            if timeout:
                for _ in range(45):j.accept(self.d,dict(status='awaitNote'))
                self.assertEqual(j.status,PARTIAL)
                self.assertIn('无法读取笔记详情',j.reason)
                self.assertEqual(self.d.listpage({})['all'],0)
            else:
                j.accept(self.d,dict(status='bound',item=NEW['item'],title=NEW['title']))
                self.finish(j,READ)
                self.assertEqual(self.d.detail(1)['vid'],'xhs:'+NEW['item'])

    def test_cover_wait_then_verify_and_resume_or_cancel(self):
        for cancel in (True, False):
            j=self.begin()
            self.catalog(j,[OLD,dict(NEW,item='')])
            for _ in range(60):
                j.accept(self.d,dict(status='waitCover'))
            self.assertFalse(j.finished or j.bound)
            self.assertIn('封面',j.reason)
            self.assertEqual(self.d.listpage({})['all'],0)
            if cancel:
                self.d.call('web.stop',dict(key=j.key))
                self.assertTrue(j.finished)
            else:
                j.accept(self.d,dict(status='bound',item=NEW['item'],title=NEW['title']))
                self.assertFalse(j.reason)
                self.finish(j,READ)
                self.assertEqual(self.d.listpage({})['all'],1)

    def test_creator_requires_cover_aware_helper(self):
        import hmac, json, secrets
        from http.client import HTTPConnection
        from urllib.parse import urlsplit
        for generation in (1,2):
            j=self.begin()
            secret=secrets.token_hex(32)
            bridge=Bridge(j,secret)
            url=urlsplit(bridge.address)
            client=HTTPConnection(url.hostname,url.port,timeout=3)
            try:
                nonce=secrets.token_hex(32)
                message='hello:'+bridge.address+':'+nonce
                proof=hmac.new(secret.encode(),message.encode(),'sha256').hexdigest()
                body=json.dumps(dict(nonce=nonce,proof=proof,sites=1,creator=generation))
                client.request('POST',url.path,body,{'Origin':'chrome-extension://'+'a'*32})
                response=client.getresponse()
                self.assertEqual(response.status,409 if generation==1 else 200)
                if generation==1:
                    j.tick(self.d)
                    self.assertEqual(j.status,PARTIAL)
                    self.assertIn('重新加载',j.reason)
                else:
                    self.assertTrue(json.loads(json.loads(response.read())['info'])['spec']['creator'])
                    self.assertFalse(j.finished)
                    self.d.call('web.stop',dict(key=j.key))
            finally:
                client.close()
                bridge.stop()

    def test_conflicts_are_scoped_to_xhs(self):
        with self.assertRaises(ValueError):self.begin(engine='builtin')
        j=self.begin()
        with self.assertRaises(ValueError):self.begin('choose')
        with self.assertRaises(ValueError):self.d.call('web.start',XHS)
        self.d.call('web.start',dict(engine='chrome',selected=['dy'],text='https://www.douyin.com/video/1234567'))
        other=self.d.web.jobs[-1]
        self.assertTrue(other.started and j.started)
        self.d.call('web.stop',dict(key=j.key))
        self.assertFalse(other.finished)
        self.d.call('web.start',XHS)
        with self.assertRaises(ValueError):self.begin()


if __name__=='__main__':unittest.main(verbosity=2)
