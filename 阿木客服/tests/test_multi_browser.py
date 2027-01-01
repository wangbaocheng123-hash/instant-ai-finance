"""Four-site browser workflow, without a browser process or any platform traffic."""
import json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from browser import DONE, LOGIN, PARTIAL, Job, parse_works, work_url
from core import Desk
from formats import work_link

WORK='1234567890123456'
DY='https://www.douyin.com/video/'+WORK
XHS='https://www.xiaohongshu.com/explore/'+WORK
WX='https://channels.weixin.qq.com/web/pages/feed?objectId='+WORK
BILI='https://www.bilibili.com/video/BV1xx411c7mD'
SITES={'dy':DY,'xhs':XHS,'wxv':WX,'bili':BILI}

def row(n):
    return dict(key='id:'+str(n),parent='',uid='example',name='测试用户',body='这是什么木材？')

def start(job,desk):
    job.started=True
    job.index_existing(desk)


class MultiBrowserTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d=Desk(Path(temp.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)
        stub=patch.object(Job,'start',start)
        stub.start()
        self.addCleanup(stub.stop)

    def test_detail_links(self):
        for site,url in SITES.items():
            spec=work_url(url+('&' if '?' in url else '?')+'tracking=private#example')
            self.assertEqual((spec['platform'],spec['canonical'],spec['url']),(site,url,url))
            self.assertEqual(work_link(url),(site,spec['item'],url))
        self.assertEqual(work_url(BILI.replace('www.','m.'))['url'],BILI)
        shared=XHS.replace('/explore/','/user/profile/test/')+'?xsec_token=fixture&extra=discard'
        specs=parse_works('\n'.join([shared,XHS,WX,WX.replace('objectId','feedId')]),['xhs','wxv'])
        self.assertEqual([s['canonical'] for s in specs],[XHS,WX])
        self.assertEqual(specs[0]['url'],XHS+'?xsec_token=fixture')
        for link in [DY+'?modal_id=999999',XHS+'/extra',BILI.replace('.com','.com.invalid'),
                     'https://b23.tv/example',WX+'&feedId=42',WX+'&objectId=42',WX.replace(WORK,'')]:
            with self.subTest(link=link),self.assertRaises(ValueError):work_url(link)

    def test_tabs_selected_only(self):
        self.d.call('web.tabs',dict(engine='chrome',selected=['xhs','bili']))
        tab=self.d.web.jobs[0]
        works=[dict(url=s,title='示例') for s in
               (DY,WX,XHS+'?xsec_token=fixture',XHS,BILI+'?p=3','https://www.bilibili.com/')]
        tab.accept(self.d,dict(status='tabs',works=works))
        self.assertEqual([(r['platform'],r['url']) for r in tab.view()['works']],[('xhs',XHS),('bili',BILI)])
        self.assertNotIn('fixture',json.dumps(tab.view()))
        for selection in [[],['all'],['wxv','other'],'dy']:
            with self.assertRaises(ValueError):self.d.call('web.tabs',dict(engine='edge',selected=selection))

    def test_queue_and_engine(self):
        for url in (BILI,WX):
            with self.assertRaises(ValueError):
                self.d.call('web.start',dict(engine='builtin',selected=list(SITES),text=DY+'\n'+url))
        self.assertFalse(self.d.web.jobs)
        self.d.call('web.start',dict(engine='chrome',selected=list(SITES),
                    text='\n'.join([XHS,XHS+'1',BILI,WX,DY])))
        jobs=self.d.web.jobs
        self.assertTrue(jobs[0].started and not jobs[1].started and jobs[2].started)
        with self.assertRaises(ValueError):
            self.d.call('web.start',dict(engine='edge',selected=['xhs'],text=XHS))
        for j in jobs:
            live=[t.platform for t in jobs if t.started and not t.finished]
            self.assertEqual(len(live),len(set(live)))
            self.assertTrue(j.started)
            self.d.call('web.stop',dict(key=j.key))
        self.assertFalse(self.d.web.busy())

    def test_repeat_and_isolation(self):
        for url in SITES.values():
            j=Job(work_url(url),'chrome')
            self.assertEqual(j.ingest(self.d,[row(1),row(2)]),2)
        self.assertEqual(len({self.d.detail(i)['scope'] for i in (1,3,5,7)}),4)
        for site in SITES:self.assertEqual(self.d.listpage(dict(platform=site))['all'],2)
        self.d.call('save',dict(self.d.detail(5),draft='模拟草稿'))
        self.d.call('reply.record',dict(self.d.detail(7),action='done',operator='测试',confirmed=True,content='已核对'))
        self.d.call('kb.put',dict(scope=self.d.detail(5)['scope'],title='用材',category='木材知识',
                    questions='这是什么木材？',answer='模拟答案',enabled=True))
        for url in (WX,BILI):
            j=Job(work_url(url),'edge')
            j.index_existing(self.d)
            self.assertEqual(set(j.state()['known']),{'1','2'})
            j.ingest(self.d,[dict(key='id:1',parent='',uid='example',known=True),row(2),row(3)])
            self.assertEqual((j.stats['added'],j.stats['duplicate'],j.stats['skipped']),(1,2,0))
        self.assertEqual(self.d.detail(5)['draft'],'模拟草稿')
        self.assertEqual(self.d.detail(5)['kb'],'match')
        self.assertNotEqual(self.d.detail(7)['kb'],'match')
        self.assertEqual(self.d.detail(7)['phase'],'已回复')
        self.assertFalse(self.d.detail(7)['canReply'])

    def test_wait_resume_and_reconcile(self):
        for total,status in [(None,PARTIAL),(2,PARTIAL),(1,DONE)]:
            j=Job(work_url(BILI),'chrome')
            event=dict(status='reading',rows=[row(1)],groups=[],total=1,ended=True)
            for phase in ('access','login'):
                j.accept(self.d,dict(event,status=phase))
                self.assertFalse(j.seen or j.finished)
                self.assertEqual(j.status,LOGIN if phase=='login' else '等待平台授权')
            j.accept(self.d,event)
            self.assertIsNone(j.paused_at)
            for _ in range(20):
                if j.finished:break
                j.accept(self.d,dict(event,total=total))
            self.assertTrue(j.finished)
            self.assertEqual(j.status,status)
            self.assertEqual(j.view()['total'],total)


if __name__=='__main__':unittest.main(verbosity=2)
