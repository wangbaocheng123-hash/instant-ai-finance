import sys, tempfile, unittest, json, hmac, hashlib, threading, http.client
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).absolute().parents[1]/'app'))
from core import Desk
from intent import classify
from browser import Job, work_url, parse_works, Bridge, LOGIN, DONE, PARTIAL, prepare

D='https://www.douyin.com/video/12345678901'
X='https://www.xiaohongshu.com/explore/'+'ab'*12
def row(i,parent='',body='想订一个',**kw):
    return dict(key='id:'+str(i),parent='id:'+str(parent) if parent else '',body=body,name='木友',uid='test',**kw)

class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.desk=Desk(Path(self.temp.name))
        self.j=Job(work_url(D),'builtin')
    def tearDown(self):
        self.desk.web.close()
        self.desk.conn.close()
        self.temp.cleanup()

    def test_links(self):
        modal='https://www.douyin.com/user/self?modal_id=12345678901'
        self.assertEqual(work_url(modal)['canonical'],D)
        self.assertEqual(len(parse_works(D+'\n'+X+'?xsec_token=fake'+'\n'+modal,['dy','xhs'])),2)
        self.assertEqual(parse_works(D+'\n'+X,['dy'])[0]['canonical'],D)
        for url in ('file:///x','https://www.douyin.com.evil.invalid/video/123456',
                    'https://evil@www.douyin.com/video/123456',X+'/junk',D+'\\junk',
                    'http://127.0.0.1/video/123456','https://www.douyin.com/user/self'):
            with self.assertRaises(ValueError):work_url(url)
        with self.assertRaises(ValueError):parse_works(D,['xhs'])

    def test_read_resume(self):
        event=dict(status='reading',groups=[],rows=[row(1),row(2,1,'好的',mine=True)],total=2)
        self.j.accept(self.desk,dict(event,status='login'))
        self.assertEqual(self.j.status,LOGIN)
        self.assertFalse(self.j.finished)
        for _ in range(4):self.j.accept(self.desk,event)
        self.assertEqual(self.j.status,DONE)
        self.assertEqual(self.j.stats['main'],1)
        self.assertEqual(self.j.stats['replies'],1)
        self.assertEqual(self.desk.detail(1)['thread'][0]['body'],'好的')
        review=self.desk.detail(1)
        self.assertEqual((review['phase'],review['proof']),('待核对','检测到作者回复'))
        self.assertFalse(review['canReply'])
        self.assertEqual(self.desk.listpage({'lane':'done'})['total'],0)
        self.assertEqual(self.desk.listpage({'lane':'verify'})['total'],1)
        self.assertFalse(self.desk.detail(1)['ready'])
        with self.assertRaises(ValueError):
            self.desk.call('save',dict(self.desk.detail(1),draft='不能改待核对草稿'))
        new=Job(work_url(D),'builtin')
        new.accept(self.desk,event)
        self.assertEqual(new.stats['duplicate'],2)
        self.assertEqual(self.desk.detail(1)['draft'],'')
        self.assertEqual(self.desk.detail(1)['phase'],'待核对')
        self.assertFalse(self.desk.detail(1)['canReply'])
        self.assertEqual(len(self.desk.detail(1)['log']),1)

    def test_other_site(self):
        self.j.ingest(self.desk,[row(1)])
        j=Job(work_url(X+'?xsec_token=hidden&other=1'),'builtin')
        j.ingest(self.desk,[row(1)])
        self.assertEqual(self.desk.get(2)['url'],X)
        self.assertNotIn('hidden',json.dumps(j.view()))
        self.assertEqual(self.desk.detail(2)['related'],[])
        self.assertEqual(len(self.desk.listpage({})['videos']),2)
        self.assertNotIn(b'hidden',self.desk.db.read_bytes())

    def test_partial_and_orphan(self):
        for _ in range(15):
            if self.j.finished:break
            self.j.accept(self.desk,dict(status='reading',groups=[],rows=[row(1),row(2,99)],total=2,ended=True))
        self.assertEqual(self.j.status,PARTIAL)
        self.assertEqual(self.desk.listpage({})['all'],1)
        j=Job(work_url(D),'builtin')
        j.accept(self.desk,dict(status='other',rows=[row(5)]))
        self.assertTrue(j.finished)
        self.assertEqual(self.desk.listpage({})['all'],1)

    def test_all_groups_after_249(self):
        # Only three replies are initially visible. The first three controls
        # fail twice, and a large thread needs several "more" clicks.
        rows=[row(i) for i in range(1,247)]+[row(247+i,4+i) for i in range(3)]
        size=[32,12]+[3]*15+[2]*3
        remaining={'id:'+str(i):n for i,n in enumerate(size,1)}
        tries={}
        with patch('browser.time.monotonic') as clock:
            for tick in range(160):
                clock.return_value=tick
                groups=list(remaining)
                if tick%2:groups.reverse()
                target=self.j.state()['target']
                event=dict(status='reading',rows=rows,groups=groups,more=len(groups),total=344,ended=True)
                if target in groups:
                    event['attempt']=target
                self.j.accept(self.desk,event)
                if tick==0:
                    self.assertEqual(len(self.j.seen),249)
                    self.assertFalse(self.j.finished)
                if self.j.finished:break
                if target not in groups:continue
                tries[target]=tries.get(target,0)+1
                parent=int(target[3:])
                if parent<=3 and tries[target]<=2:continue
                for _ in range(min(2 if tries[target]==1 else 5,remaining[target])):
                    rows.append(row(len(rows)+1,parent))
                    remaining[target]-=1
                if not remaining[target]:del remaining[target]
        self.assertEqual(remaining,{})
        self.assertEqual(len(tries),20)
        self.assertGreater(tries['id:1'],6)
        self.assertEqual(self.j.status,DONE)
        self.assertEqual((self.j.stats['main'],self.j.stats['replies']),(246,98))
        self.assertEqual(self.j.turn.left,0)
        again=Job(work_url(D),'chrome')
        again.accept(self.desk,dict(status='reading',rows=rows[:249],total=344,groups=['id:1']))
        self.assertEqual(again.stats['duplicate'],249)
        self.assertEqual(again.stats['replies'],3)
        self.assertFalse(again.finished)

    def test_wait_for_missing_button_and_pause(self):
        event=dict(status='reading',rows=[row(1)],total=2,groups=['id:1'],ended=True)
        with patch('browser.time.monotonic') as clock:
            clock.return_value=1
            self.j.accept(self.desk,event)
            self.j.accept(self.desk,dict(event,attempt='id:1'))
            event['groups']=[]
            self.j.accept(self.desk,dict(status='minimized'))
            self.assertEqual(self.j.status,'浏览器已最小化')
            clock.return_value=10
            self.j.accept(self.desk,dict(status='retry'))
            self.assertIsNone(self.j.paused_at)
            self.j.accept(self.desk,event)
            self.assertEqual(self.j.turn.left,1)
            event['rows'].append(row(2,1))
            for _ in range(4):self.j.accept(self.desk,event)
        self.assertEqual(self.j.turn.confirmed,1)
        self.assertEqual(self.j.status,DONE)

    def test_no_false_complete(self):
        event=dict(status='reading',rows=[row(1)],total=1,groups=['id:1'],ended=True)
        self.j.started=True
        self.desk.web.jobs=[self.j]
        with patch('browser.time.monotonic') as clock:
            for n in range(25):
                clock.return_value=n
                state=self.j.state()
                packet=dict(event)
                if state['target'] and not state['cooldown']:packet['attempt']='id:1'
                self.j.accept(self.desk,packet)
        self.assertFalse(self.j.finished)
        self.assertTrue(self.j.view()['retry'])
        self.assertEqual(self.j.turn.attempts['id:1'],3)
        self.desk.call('web.retry',dict(key=self.j.key))
        self.j.accept(self.desk,event)
        self.assertEqual(self.j.state()['target'],'id:1')
        self.j.accept(self.desk,dict(event,attempt='id:1'))
        for _ in range(4):
            self.j.accept(self.desk,dict(event,rows=[row(1),row(2,1)],groups=[],total=2))
        self.assertEqual(self.j.status,DONE)

    def test_legacy_worker(self):
        for packet in (dict(status='loading'),dict(status='reading',rows=[row(1)])):
            j=Job(work_url(D),'chrome')
            j.accept(self.desk,packet)
            self.assertEqual(j.status,PARTIAL)
            self.assertIn('重新加载',j.reason)
            self.assertFalse(j.seen)

    def test_total_gap(self):
        for _ in range(25):
            self.j.accept(self.desk,dict(status='reading',rows=[row(1)],total=2,groups=[],ended=True))
            if self.j.finished:break
        self.assertEqual(self.j.turn.rechecks,2)
        self.assertEqual(self.j.status,PARTIAL)

    def test_parallel(self):
        def start(j,desk):j.started=True
        with patch.object(Job,'start',start):
            opt=dict(engine='builtin',selected=['dy','xhs'],text=D+'\n'+D+'5\n'+X)
            data=self.desk.call('web.start',opt)
            self.assertEqual([True,False,True],[j.started for j in self.desk.web.jobs])
            with self.assertRaises(ValueError):self.desk.call('web.start',opt)
            self.desk.call('web.stop',dict(key=data[0]['key']))
            self.assertTrue(self.desk.web.jobs[1].started)
            self.assertFalse(self.desk.web.jobs[2].finished)

    def test_demo_locked(self):
        fake=Desk(self.desk.root,True)
        try:
            with self.assertRaises(ValueError):fake.call('web.start',dict(engine='chrome',text=D,selected=['dy']))
        finally:fake.conn.close()

    def test_bulk(self):
        events=[row(i) for i in range(1,245)]+[row(245+i,1+i) for i in range(98)]
        for n in [20,150,342,342,342,342]:
            self.j.accept(self.desk,dict(status='reading',groups=[],rows=events[:n],total=342))
        self.assertEqual(self.j.status,DONE)
        self.assertEqual(self.j.stats['added'],342)
        self.assertEqual(self.j.stats['replies'],98)
        self.assertEqual(self.desk.listpage({})['all'],342)

    def test_shopping(self):
        for s in ('请发下下单链接','有购买链接吗','有链接吗','我想要一件','再来两套'):
            self.assertIn(0,classify(s)[0])
        for s in ('两块木头的链接工艺','再来观看','下次回头再来研究','这种结构为什么不会链接','再买个工具干什么'):
            self.assertNotIn(0,classify(s)[0])
        self.assertIn(1,classify('可以按照尺寸订制吗')[0])

    def test_local_bridge(self):
        folder,secret=prepare(self.desk)
        self.assertEqual(secret,prepare(self.desk)[1])
        self.assertNotIn('cookies',json.loads((folder/'manifest.json').read_text('utf8'))['permissions'])
        bridge=Bridge(self.j,secret)
        self.j.server=bridge
        self.j.started=True
        target=urlsplit(bridge.address)
        def send(payload,key='',origin='chrome-extension://'+'b'*32):
            conn=http.client.HTTPConnection(target.hostname,target.port,timeout=4)
            try:
                conn.request('POST',target.path,json.dumps(payload),{'Origin':origin,'X-Amu':key})
                r=conn.getresponse()
                return r.status,r.read()
            finally:conn.close()
        try:
            self.assertEqual(send({},origin='https://example.org')[0],403)
            self.assertEqual(send({'nonce':'1'*64,'proof':'wrong'})[0],403)
            nonce='a'*64
            sign=lambda txt:hmac.new(secret.encode(),txt.encode(),hashlib.sha256).hexdigest()
            body=dict(nonce=nonce,proof=sign('hello:'+bridge.address+':'+nonce))
            hello=json.loads(send(body)[1])
            self.assertEqual(hello['proof'],sign(nonce+':'+hello['info']))
            self.assertEqual(send(body)[0],403)
            self.assertEqual(send({},'wrong')[0],403)
            session=json.loads(hello['info'])['session']
            ret=[]
            thread=threading.Thread(target=lambda:ret.append(send(dict(status='reading',groups=[],rows=[row(1)],total=2),session)))
            thread.start()
            packet=self.j.inbox.get(timeout=3);self.j.inbox.put(packet)
            self.j.tick(self.desk)
            thread.join()
            self.assertEqual(ret[0][0],200)
            self.assertEqual(self.j.stats['added'],1)
        finally:bridge.stop()

if __name__=='__main__':unittest.main(verbosity=2)
