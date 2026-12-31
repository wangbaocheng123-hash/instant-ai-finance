"""Synthetic accounts only. Run the normal startup, polling and SQLite pipeline."""
from pathlib import Path
import hashlib,hmac,http.client,json,sys,tempfile,unittest
from urllib.parse import urlsplit
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import browser
from core import Desk
from browser import DONE, PARTIAL, STOP, LOGIN

OWNER='sample.account'
FIRST='https://www.douyin.com/video/123450001'
SECOND='https://www.douyin.com/video/123450002'
PIN='https://www.douyin.com/video/123450003'
NEW='https://www.douyin.com/video/123450004'
def card(url,pin=False):return dict(url=url,pin=pin,title='示例 '+url[-1])
def row(id,parent='',mine=False):
    return dict(key='id:'+str(id),parent='id:'+str(parent) if parent else '',
                name='示例',uid='test',body='回复' if parent else '什么木头？',mine=mine)

class LatestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.clock=patch('browser.time.time',return_value=1800000000).start()
        patch('browser.executable',return_value='test').start()
        self.launch=patch('browser.subprocess.Popen').start()
        self.send=patch('connect.reply',side_effect=AssertionError('no sending')).start()
        self.d=Desk(self.root)
        self.cfg=dict(owner=OWNER,engine='chrome',enabled=True)
        self.call('latest.config',self.cfg)
    def tearDown(self):
        self.d.web.close()
        self.d.conn.close()
        self.tmp.cleanup()
        patch.stopall()
        self.send.assert_not_called()
    def call(self,op,p=None):return self.d.call(op,p or {})
    def restart(self,crash=False):
        if crash:self.j.server.stop()
        else:self.d.web.close()
        self.d.conn.close()
        self.d=Desk(self.root)
        return self.call('latest.startup')
    def begin(self,manual=False):
        res=self.call('latest.manual' if manual else 'latest.startup')
        self.assertTrue(res['jobs'])
        self.j=self.d.web.jobs[-1]
        self.assertTrue(self.j.started)
        self.assertEqual(self.j.state()['route']['url'],browser.HOME)
    def emit(self,**packet):
        self.assertFalse(self.j.finished)
        self.j.inbox.put((dict(packet,reader=3),None))
        return self.call('web.poll')[-1]
    def home(self,cards=None,owner=OWNER):
        p=dict(status='profile',name='测试作者',owner=owner,candidates=cards or [card(PIN,True),card(FIRST),card(SECOND)])
        self.emit(**p);self.emit(**p)
    def stamp(self,url,when,name='测试作者'):
        self.assertEqual(self.j.state()['route']['url'],url)
        self.emit(status='publication',name=name,url=url,published=when)
    def select(self,latest=FIRST):
        self.home([card(PIN,True),card(latest),card(SECOND)])
        self.stamp(PIN,'2020-01-01 01:02')
        self.stamp(latest,'2025-02-22 12:00')
        self.stamp(SECOND,'2024-12-11 13:00')
        self.assertEqual(self.j.state()['route']['url'],latest)
        self.assertEqual(self.j.step,'read')
    def read(self,records,total,**kw):
        p=dict(status='reading',url=self.j.url,ownerName=self.j.name,published=self.j.published,
               rows=records,total=total,ended=True,groups=[])
        p.update(kw)
        return self.emit(**p)
    def collect(self,records,total,**kw):
        for _ in range(17):
            res=self.read(records,total,**kw)
            if res['finished']:return res
        self.fail('did not reach terminal status')
    def test_cold_start_24h_and_manual(self):
        self.begin();self.select()
        a=self.collect([row(1),row(2,1)],2)
        self.assertEqual((a['status'],a['main'],a['replies'],a['added']),(DONE,1,1,2))
        self.assertEqual(self.launch.call_count,1)
        self.clock.return_value+=86399
        data=self.restart()
        self.assertEqual(data['jobs'],[])
        self.assertEqual(data['recent'][0]['added'],2)
        self.assertTrue(data['verifiedAt'])
        self.clock.return_value+=1
        self.assertEqual(self.call('latest.startup')['jobs'],[])
        self.restart()
        self.j=self.d.web.jobs[-1]
        self.select()
        a=self.collect([row(1),row(2,1)],2)
        self.assertEqual((a['status'],a['added'],a['duplicate']),(DONE,0,2))
        self.assertFalse(self.restart()['jobs'])
        self.begin(True);self.select(NEW)
        a=self.collect([row(1)],1)
        self.assertEqual((a['url'],a['added'],self.d.listpage({})['all']),(NEW,1,3))
    def test_replies_and_knowledge_unchanged(self):
        self.begin();self.select();self.collect([row(1),row(2)],2)
        r=self.d.detail(1)
        self.call('save',dict(r,draft='我的草稿'))
        self.call('state',dict(self.d.detail(2),state='已回复',draft='原有回复'))
        self.call('kb.put',dict(title='用材',category='木材知识',questions='什么木头？',
                   answer='示例用材',enabled=True,scope=r['scope']))
        old=self.call('kb.list')['entries']
        self.begin(True);self.select()
        p=self.collect([row(1),row(2),row(3,1,True)],3)
        self.assertEqual((p['duplicate'],p['added']),(2,1))
        self.assertEqual(self.d.detail(1)['state'],'待回复')
        self.assertEqual(self.d.detail(1)['draft'],'我的草稿')
        self.assertEqual(self.d.detail(2)['state'],'已回复')
        self.assertEqual(self.d.detail(2)['draft'],'原有回复')
        self.assertEqual(self.call('kb.list')['entries'],old)
    def test_latest_itself_is_pinned(self):
        self.begin();self.home()
        self.stamp(PIN,'2026-01-01 12:00')
        self.stamp(FIRST,'2025-01-01 11:00')
        self.stamp(SECOND,'2024-01-01 11:00')
        self.assertEqual(self.j.url,PIN)
        self.assertEqual(self.collect([],0,empty=True)['status'],DONE)
    def test_bad_source_and_ambiguous_time(self):
        self.begin();self.home()
        self.stamp(PIN,'2026-02-01 00:01')
        self.stamp(FIRST,'2026-02-01 00:01')
        self.stamp(SECOND,'2025-03-01 19:01')
        self.assertEqual(self.j.status,PARTIAL)
        self.begin(True);self.home();self.stamp(PIN,'2026-02-01 10:30','另一位作者')
        self.assertEqual(self.j.status,PARTIAL)
        self.begin(True);self.home();self.stamp(PIN,'昨天')
        self.assertEqual(self.j.status,PARTIAL)
        self.begin(True);self.select()
        self.read([row(1)],1,url=NEW)
        self.assertEqual(self.j.status,PARTIAL)
        self.assertEqual(self.d.listpage({})['all'],0)
    def test_mismatch_and_missing_total(self):
        for count in (None,3,0):
            self.begin(True);self.select()
            data=self.collect([row(1)],count)
            self.assertEqual(data['status'],PARTIAL)
            self.assertTrue(data['reason'])
            self.assertFalse(self.call('latest.status')['verifiedAt'])
        self.assertTrue(self.restart()['jobs'])
    def test_persisted_parent_mismatch(self):
        self.begin();self.select()
        self.read([row(1),row(2,1)],2)
        with self.d.conn:
            self.d.conn.execute("UPDATE comments SET parent='' WHERE parent<>''")
        bad=self.collect([row(1),row(2,1)],2)
        self.assertEqual(bad['status'],PARTIAL)
        self.assertIn('回复归属',bad['reason'])
        self.assertFalse(self.call('latest.status')['verifiedAt'])
    def test_login_and_wrong_account_wait(self):
        self.begin()
        for _ in range(35):self.emit(status='login')
        self.assertEqual(self.j.status,LOGIN)
        self.home(owner='other')
        self.assertEqual(self.j.status,'等待切换账号')
        self.assertEqual(self.j.step,'home')
        self.select();self.emit(status='login',rows=[row(2)])
        self.assertEqual(self.d.listpage({})['all'],0)
        self.assertEqual(self.collect([row(1)],1)['status'],DONE)
    def test_interruption_resume_and_stop(self):
        self.begin();self.select();self.read([row(1)],2)
        self.assertEqual(self.j.stats['added'],1)
        record=self.restart(True)
        self.assertEqual(record['recent'][1]['status'],'已中断')
        self.assertEqual(record['recent'][1]['added'],1)
        self.j=self.d.web.jobs[-1];self.select()
        r=self.collect([row(1),row(2)],2)
        self.assertEqual((r['status'],r['duplicate'],r['added']),(DONE,1,1))
        prev=self.call('latest.status')['verifiedAt']
        self.clock.return_value+=100
        self.begin(True)
        self.call('web.stop',dict(key=self.j.key))
        self.assertEqual(self.j.status,STOP)
        self.assertEqual(self.call('latest.status')['verifiedAt'],prev)
    def test_offline_and_double_click(self):
        self.begin()
        with self.assertRaises(ValueError):self.call('latest.manual')
        with self.assertRaises(ValueError):self.call('web.start',dict(text=FIRST,selected=['dy'],engine='chrome'))
        self.j.last-=46
        self.assertEqual(self.call('web.poll')[-1]['status'],'等待连接')
        self.begin(True)
        self.emit(status='closed')
        self.assertEqual(self.j.status,PARTIAL)
        self.assertFalse(self.call('latest.status')['verifiedAt'])
    def test_no_account_demo_disabled(self):
        self.call('latest.config',dict(self.cfg,enabled=False))
        self.assertFalse(self.call('latest.startup')['jobs'])
        self.begin(True);self.emit(status='unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            other=Desk(Path(tmp));demo=Desk(Path(tmp),True)
            try:
                self.assertFalse(other.call('latest.startup',{})['jobs'])
                with self.assertRaises(ValueError):other.call('latest.manual',{})
                with self.assertRaises(ValueError):demo.call('latest.startup',{})
            finally:other.conn.close();demo.conn.close()
    def test_legacy_handshake_and_reconnect(self):
        for new in (False,True):
            self.begin(True)
            key=browser.prepare(self.d)[1]
            target=urlsplit(self.j.server.address)
            nonce='1'*64
            proof=hmac.new(key.encode(),('hello:'+self.j.server.address+':'+nonce).encode(),hashlib.sha256).hexdigest()
            c=http.client.HTTPConnection(target.hostname,target.port,timeout=3)
            c.request('POST',target.path,json.dumps(dict(nonce=nonce,proof=proof,latest=int(new))),{'Origin':'chrome-extension://'+'a'*32})
            res=c.getresponse();body=res.read();c.close()
            if new:
                self.assertEqual(res.status,200)
                self.assertTrue(json.loads(json.loads(body)['info'])['spec']['latest'])
            else:
                self.assertEqual(res.status,409)
                self.assertEqual(self.call('web.poll')[-1]['status'],'等待更新助手')
if __name__=='__main__':unittest.main(verbosity=2)
