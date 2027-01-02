"""Offline tests for verified Channels catalogue tasks. No platform or user files."""
from concurrent.futures import Future
import hashlib, hmac, json, sys, tempfile, unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from browser import Job, Bridge, DONE, STOP, PARTIAL, LOGIN, version as helper_version
from core import Desk

OLD=dict(item='60001',published='2025-12-30 17:09',title='旧作品')
NEW=dict(item='18000200030000400005',published='2026-02-18 09:42',title='模拟作品')
BASE='https://channels.weixin.qq.com/web/pages/feed?objectId='
ROW=dict(key='id:exam1',parent='',uid='fake',name='访客',body='请问这是什么木料？')
REPLY=dict(key='id:exam2',parent='id:exam1',uid='fake2',name='读者',body='也想知道')
READ=dict(status='reading',item=NEW['item'],rows=[ROW,REPLY],groups=[],ended=True,total=2,reader=2)

class ChannelsTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d=Desk(Path(folder.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)
        for guard in [patch.object(Job,'start',lambda j,d:setattr(j,'started',True)),
                      patch('browser.subprocess.Popen',side_effect=AssertionError('offline only')),
                      patch('connect.reply',side_effect=AssertionError('no posting'))]:
            guard.start()
            self.addCleanup(guard.stop)

    def begin(self,mode='latest',engine='chrome',platform='wxv'):
        self.d.call('web.notes',dict(platform=platform,mode=mode,engine=engine))
        return self.d.web.jobs[-1]

    def catalog(self,j,notes=(OLD,NEW),**checks):
        p=dict(status='catalog',notes=list(notes),canLatest=True,checks=checks)
        j.accept(self.d,p)
        self.assertFalse(j.bound)
        j.accept(self.d,p)
        return p

    def finish(self,j,event=READ,expected=DONE):
        for _ in range(18):
            if j.finished:break
            j.accept(self.d,event)
        self.assertEqual(j.status,expected,j.reason)

    def test_latest_drawer_dedup_scope_and_state(self):
        j=self.begin()
        self.assertEqual(j.item,'wxv:creator')
        self.catalog(j)
        self.assertEqual(j.state()['note'],NEW)
        self.assertTrue(j.by_date)
        j.accept(self.d,dict(status='bound',item=NEW['item'],title=NEW['title']))
        self.finish(j)
        self.assertEqual((j.stats['main'],j.stats['replies']),(1,1))
        first=self.d.detail(1)
        self.assertEqual(first['vid'],'wxv:'+NEW['item'])
        self.d.call('kb.put',dict(scope=first['scope'],category='木材知识',title='测试',
                                    questions=ROW['body'],answer='模拟用材',enabled=True))
        self.d.call('reply.record',dict(self.d.detail(1),action='done',operator='测试',confirmed=True,content='测试回复状态'))
        self.d.call('save',dict(self.d.detail(2),draft='模拟草稿'))
        self.assertEqual(self.d.listpage(dict(platform='wxv',work='current'))['total'],2)
        self.assertEqual(self.d.selection['noteLabel'],'最新作品')
        self.assertEqual(self.d.listpage(dict(platform='xhs',work='current'))['all'],0)
        self.assertFalse(self.d.selection['noteLabel'])
        repeat=self.begin(engine='edge')
        self.catalog(repeat)
        repeat.accept(self.d,dict(status='bound',item=NEW['item'],link=BASE+NEW['item']))
        self.assertEqual(set(repeat.state()['known']),{'exam1','exam2'})
        known=[dict(key=r['key'],parent=r['parent'],known=True) for r in READ['rows']]
        self.finish(repeat,dict(READ,rows=known))
        self.assertEqual((repeat.stats['added'],repeat.stats['duplicate']),(0,2))
        self.assertEqual(self.d.detail(1)['phase'],'已回复')
        self.assertEqual(self.d.detail(2)['draft'],'模拟草稿')
        self.assertEqual(len(self.d.knowledge()),1)
        newer=dict(item='98765',title='另一作品',published='2026-02-19 08:15')
        more=self.begin()
        self.catalog(more,[NEW,newer])
        more.accept(self.d,dict(status='bound',item=newer['item']))
        self.finish(more,dict(READ,item=newer['item'],rows=[ROW],total=1))
        self.assertEqual(more.stats['added'],1)
        self.assertEqual(self.d.listpage(dict(platform='wxv',work='current'))['total'],1)
        self.assertEqual(self.d.listpage(dict(platform='wxv',work='all'))['total'],3)

    def test_manual_pick_is_snapshot_bound(self):
        j=self.begin('choose')
        self.catalog(j)
        slot=j.view()['notes'][0]['slot']
        self.d.call('web.pick',dict(key=j.key,slot=slot))
        pending=Future()
        j.inbox.put((dict(status='catalog',notes=[OLD,NEW],canLatest=True),pending))
        self.d.call('web.poll',{})
        self.assertEqual(pending.result(timeout=1)['note'],OLD)
        j.accept(self.d,dict(status='bound',item=OLD['item']))
        self.finish(j,dict(READ,item=OLD['item'],total=0,rows=[],empty=True))
        self.d.listpage(dict(platform='wxv',work='current'))
        self.assertEqual(self.d.selection['noteLabel'],'所选作品')
        j=self.begin('choose')
        self.catalog(j)
        j.pick(j.notes[0]['slot'])
        j.accept(self.d,dict(status='catalog',notes=[NEW,OLD],canLatest=True))
        self.assertEqual(j.status,PARTIAL)

    def test_no_guess_when_ambiguous(self):
        for row,checks in [(dict(NEW,published='昨天'),{}),(dict(NEW,published=OLD['published']),{}),
                          (NEW,dict(unfiltered=False)),(NEW,dict(first=False))]:
            j=self.begin()
            self.catalog(j,[OLD,row],**checks)
            self.assertEqual(j.status,'请选择作品')
            self.assertEqual(j.state()['noteIndex'],-1)
            self.d.call('web.stop',dict(key=j.key))
            self.assertEqual(j.status,STOP)

    def test_recent_manual_wait_and_verified_empty(self):
        j=self.begin()
        for step in ('recent','recentCards'):
            j.accept(self.d,dict(status='loading',step=step))
            self.assertIn('最近视频',j.status)
        self.catalog(j,[dict(NEW,source='recent',commentCount=0),dict(OLD,source='recent',commentCount=51)])
        self.assertEqual(j.state()['note'],NEW)
        self.assertEqual(j.view()['commentCount'],0)
        self.assertEqual(j.view()['source'],'recent')
        for _ in range(65):j.accept(self.d,dict(status='awaitWork',step='manual'))
        self.assertIn('评论气泡',j.reason)
        self.assertIsNone(j.total)
        self.assertFalse(j.finished or j.bound)
        j.accept(self.d,dict(status='awaitWork',step='unbound'))
        self.assertIn('作品编号',j.reason)
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        self.finish(j,dict(READ,total=0,rows=[],empty=True))
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_recent_picker_counts_are_hints_only(self):
        j=self.begin('choose')
        base=[dict(NEW,source='recent'),dict(OLD,source='recent',commentCount=0)]
        p=self.catalog(j,base)
        slot=j.notes[1]['slot']
        self.assertNotIn('commentCount',j.view()['notes'][0])
        self.assertEqual(j.view()['notes'][1]['commentCount'],0)
        j.accept(self.d,dict(p,notes=[base[0],dict(base[1],commentCount=3)]))
        self.assertEqual(j.notes[1]['slot'],slot)
        self.assertEqual(j.notes[1]['commentCount'],3)
        j.pick(slot)
        j.accept(self.d,dict(p,notes=[base[0],dict(base[1],commentCount=4)]))
        self.assertEqual(j.view()['commentCount'],4)
        self.assertEqual(j.state()['note'],OLD)
        j.accept(self.d,dict(status='bound',item=OLD['item']))
        self.finish(j,dict(READ,item=OLD['item']),PARTIAL)
        self.assertEqual(j.stats['added'],2)
        self.assertIn('卡片显示 4 条',j.reason)
        self.assertIn('评论区显示 2 条',j.reason)

    def test_recent_invalid_hint_and_changed_source(self):
        j=self.begin('choose')
        values=(False,-1,1.7,'3',None,100000001)
        rows=[dict(NEW,source='recent',item=str(i+1),commentCount=v) for i,v in enumerate(values)]
        p=self.catalog(j,rows)
        self.assertTrue(all('commentCount' not in n for n in j.notes))
        j.pick(j.notes[0]['slot'])
        j.accept(self.d,dict(p,notes=[dict(n,source='other') for n in rows]))
        self.assertEqual(j.status,PARTIAL)
        self.assertFalse(j.bound)

    def test_recent_timeout_never_confirms_card_zero(self):
        for step,hint in [('manual','等待打开评论超时'),('unbound','作品编号'),('recentCards','最近视频')]:
            j=self.begin()
            if step!='recentCards':self.catalog(j,[dict(NEW,source='recent',commentCount=0)])
            for _ in range(220):j.accept(self.d,dict(status='loading' if step=='recentCards' else 'awaitWork',step=step))
            self.assertEqual(j.status,PARTIAL)
            self.assertIn(hint,j.reason)
            self.assertIsNone(j.total)
            self.assertFalse(j.bound)

    def test_conflicts_and_separate_creator_jobs(self):
        a=self.begin(platform='xhs')
        j=self.begin()
        with self.assertRaises(ValueError):self.begin()
        with self.assertRaises(ValueError):self.begin(platform='bili')
        with self.assertRaises(ValueError):self.begin(engine='builtin')
        with self.assertRaises(ValueError):self.d.call('web.start',dict(engine='chrome',selected=['wxv'],text=BASE+NEW['item']))
        self.assertFalse(a.finished or j.finished)

    def test_do_not_count_uncertain_as_complete(self):
        j=self.begin()
        self.catalog(j)
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        self.finish(j,dict(READ,total=3),PARTIAL)
        self.assertEqual(j.stats['added'],2)
        self.assertIn('不一致',j.reason)

    def test_unbound_switch_unavailable_login_or_restriction(self):
        for event in (dict(status='restricted'),dict(status='unbound'),dict(status='noDetail'),
                      dict(status='wrongPage'),dict(status='closed'),dict(status='noCards'),dict(status='error'),
                      dict(status='bound',item=OLD['item']),dict(status='bound',item=NEW['item'],link=BASE+OLD['item']),
                      dict(status='bound',item=NEW['item'],link=BASE+NEW['item']+'&private=ignored'),READ):
            j=self.begin()
            self.catalog(j)
            j.accept(self.d,event)
            self.assertEqual(j.status,PARTIAL)
            self.assertTrue(j.reason)
        j=self.begin()
        j.accept(self.d,dict(status='login'))
        self.assertEqual(j.status,LOGIN)
        self.catalog(j)
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        j.accept(self.d,dict(READ,item=OLD['item']))
        self.assertEqual(j.status,PARTIAL)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_no_public_id_requires_matching_title(self):
        for title,status in [('错的标题',False),(NEW['title'],True)]:
            j=self.begin()
            self.catalog(j,[OLD,dict(NEW,item='')])
            j.accept(self.d,dict(status='bound',title=title,item=NEW['item']))
            self.assertEqual(j.bound,status)
            if status:self.finish(j)

    def test_step_specific_stops_without_comments(self):
        for step,hint in [('management','作品管理入口'),('cards','已发表'),('unbound','作品编号'),('detail','评论区')]:
            j=self.begin()
            if step in ('detail','unbound'):self.catalog(j)
            for _ in range(45):
                j.accept(self.d,dict(status='loading',step=step))
            self.assertEqual(j.status,PARTIAL)
            self.assertIn(hint,j.reason)
            self.assertFalse(j.bound)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_home_wait_is_actionable_and_long_enough(self):
        counts=dict(recent=1,articles=1,dates=4,cards=0,frames=2,openRoots=1,unreadable=1)
        for step,hint in [('management','最近视频'),('recentLabels','最近视频'),
                          ('recentCards','最近视频'),('multipleLists','列表'),('frameUnavailable','内嵌页')]:
            with self.subTest(step=step):
                j=self.begin()
                delay=0
                for _ in range(44):
                    j.accept(self.d,dict(status='loading',step=step,diag=counts))
                    delay+=j.state()['delay']
                self.assertFalse(j.finished)
                self.assertGreaterEqual(delay,120000)
                self.assertIn(hint,j.reason)
                self.assertEqual(j.view()['diag'],counts)
                self.assertEqual(j.view()['diagStep'],step)
                j.accept(self.d,dict(status='loading',step=step))
                self.assertEqual(j.status,PARTIAL)
                self.assertIn(hint,j.reason)
                self.assertEqual(j.view()['diag'],counts)
                self.assertIsNone(j.total)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_diagnostics_are_counts_only_scoped_to_unresolved_creator_job(self):
        j=self.begin('choose')
        raw=dict(recent=True,articles='1',dates=2.5,frames=-1,openRoots=2,cards=0,
                 unreadable=10**14,href='private-link',title='private-title',nested={'item':1})
        j.accept(self.d,dict(status='loading',step='private-data',diag=raw))
        self.assertEqual(j.view()['diag'],dict(openRoots=2,cards=0))
        self.assertNotIn('private',json.dumps(j.view()))
        self.assertNotIn('diag',j.state())
        for malformed in ('private-link',[],{'cards':False},None):
            j.accept(self.d,dict(status='loading',step=[],diag=malformed))
            self.assertNotIn('private',json.dumps(j.view()))
        j.accept(self.d,dict(status='loading',step='management',diag=dict(cards=2)))
        self.catalog(j,[dict(NEW,source='recent')])
        self.assertNotIn('diag',j.view())
        j.pick(j.notes[0]['slot'])
        j.accept(self.d,dict(status='awaitWork',step='manual'))
        self.assertEqual(j.view()['diagStep'],'manual')
        self.assertEqual(j.view()['diag'],dict(cards=2))
        j.accept(self.d,dict(status='bound',item=NEW['item']))
        self.finish(j)
        self.assertNotIn('diag',j.view())
        j=self.begin()
        self.assertNotIn('diag',j.view())
        j.accept(self.d,dict(status='loading',step='management',diag=dict(dates=8)))
        self.d.call('web.stop',dict(key=j.key))
        self.assertNotIn('diag',j.view())
        x=self.begin(platform='xhs')
        x.accept(self.d,dict(status='loading',step='management',diag=dict(dates=8)))
        self.assertNotIn('diag',x.view())

    def test_profile_wait_is_read_only_and_resumes(self):
        j=self.begin()
        for _ in range(4):
            j.accept(self.d,dict(status='loading',step='profileWait',diag={'cards':4,'raw':'private'}))
            self.assertFalse(j.finished)
            self.assertFalse(j.bound)
            self.assertEqual(j.view()['diagStep'],'profileWait')
            self.assertEqual(j.view()['diag'],{'cards':4})
            self.assertIn('视频号 ID',j.reason)
        self.assertEqual(self.d.listpage({})['all'],0)
        self.catalog(j)
        self.assertGreaterEqual(j.index,0)

    def test_versions_and_permissions(self):
        for version in (0,1,2,3,4,5,6,7):
            j=self.begin()
            secret='offline-test'
            b=Bridge(j,secret)
            host=urlsplit(b.address)
            conn=HTTPConnection(host.hostname,host.port,timeout=3)
            try:
                conn.request('GET',host.path)
                page=conn.getresponse().read().decode()
                self.assertIn('若客户端提示助手版本过旧，请关闭此页',page)
                self.assertIn(helper_version(),page)
                self.assertNotIn(secret,page)
                nonce='a'*64
                proof=hmac.new(secret.encode(),('hello:'+b.address+':'+nonce).encode(),hashlib.sha256).hexdigest()
                body=json.dumps(dict(nonce=nonce,proof=proof,sites=1,creator=2,wxvCreator=version))
                conn.request('POST',host.path,body,{'Origin':'chrome-extension://'+'a'*32})
                response=conn.getresponse()
                self.assertEqual(response.status,200 if version==7 else 409)
                if version==7:
                    task=json.loads(json.loads(response.read())['info'])
                    self.assertEqual(task['sites'],{'wxv':'channels.weixin.qq.com'})
                    self.assertTrue(task['spec']['creator'])
                else:
                    j.tick(self.d)
                    self.assertIn('过旧',j.reason)
                    self.assertIn(helper_version(),j.reason)
            finally:
                conn.close()
                b.stop()
                if not j.finished:self.d.call('web.stop',dict(key=j.key))

    def test_management_selection_and_structural_diagnostics(self):
        j=self.begin()
        self.catalog(j,[dict(NEW,source='recent',item='')])
        counts=dict(managerCards=4,matchedCards=1,headers=1,ids=0,commentRows=3,managerCount=5)
        for step,hint in [('managerLoading','评论管理'),('managerSelect','左侧选择'),('managerMode','视频'),
                          ('managerFilter','全部评论'),('managerId','作品编号'),('commentRows','可读评论')]:
            raw=dict(counts,title='private',item=12,href='private',comments=1)
            j.accept(self.d,dict(status='awaitWork',step=step,diag=raw))
            self.assertFalse(j.finished or j.bound)
            self.assertEqual(j.view()['diag'],counts)
            self.assertEqual(j.view()['diagStep'],step)
            self.assertNotIn('managerCount',j.view())
            self.assertIn(hint,j.reason)
        for _ in range(220):j.accept(self.d,dict(status='awaitWork',step='managerId'))
        self.assertEqual(j.status,PARTIAL)
        self.assertIn('作品编号',j.reason)
        self.assertNotIn('不符',j.reason)
        self.assertEqual(j.view()['diag'],counts)
        j=self.begin()
        self.catalog(j)
        j.accept(self.d,dict(status='managerUnsupported',diag=dict(ids=0,managerCount=False)))
        self.assertEqual(j.status,PARTIAL)
        self.assertEqual(j.view()['diag'],dict(ids=0))
        self.assertIn('参数',j.reason)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_blank_manager_panel_and_manual_selection(self):
        j=self.begin()
        self.catalog(j,[dict(NEW,source='recent',item='')])
        for step,hint,clicks in [('managerMatch','发布时间',0),('managerAmbiguous','无法唯一',0),
                                 ('managerOpening','已点击',1),('managerManual','左侧点击',1)]:
            counts=dict(managerCards=3,selectionClicks=clicks,emptyPanel=1)
            j.accept(self.d,dict(status='awaitWork',step=step,diag=dict(counts,title='私有',body='原文')))
            self.assertFalse(j.bound or j.finished)
            self.assertEqual(j.view()['diagStep'],step)
            self.assertEqual(j.view()['diag'],counts)
            self.assertIn(hint,j.reason)
            self.assertNotIn('全部评论',j.reason)
            if step in ('managerManual','managerAmbiguous'):self.assertIn('《模拟作品》',j.reason)
        self.assertEqual(self.d.listpage({})['all'],0)
        j.accept(self.d,dict(status='awaitWork',step='managerManual',diag=dict(managerCards=2,emptyPanel=True,selectionClicks=2)))
        self.assertEqual(j.view()['diag'],dict(managerCards=2))
        j.accept(self.d,dict(status='bound',item=NEW['item'],title=NEW['title']))
        self.assertTrue(j.bound)
        self.assertNotIn('diag',j.view())
        self.finish(j)

    def test_manager_selection_timeout_does_not_claim_filter_or_repeat_click(self):
        j=self.begin()
        self.catalog(j)
        for _ in range(220):
            j.accept(self.d,dict(status='awaitWork',step='managerManual',diag=dict(selectionClicks=1,emptyPanel=1)))
        self.assertEqual(j.status,PARTIAL)
        self.assertEqual(j.view()['diag']['selectionClicks'],1)
        self.assertIn('超时',j.reason)
        self.assertNotIn('全部评论',j.reason)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_manager_count_never_binds_a_work_or_proves_completeness(self):
        j=self.begin()
        self.catalog(j,[dict(NEW,source='recent',commentCount=4)])
        j.accept(self.d,dict(status='bound',item=OLD['item'],managerCount=4))
        self.assertFalse(j.bound)
        self.assertNotIn('managerCount',j.view())
        for card,manager,total,status in [(4,5,2,PARTIAL),(2,5,2,PARTIAL),(2,2,None,PARTIAL),
                                          (2,2,2,DONE),(2,False,2,DONE),(0,0,0,DONE)]:
            j=self.begin()
            self.catalog(j,[dict(NEW,source='recent',commentCount=card)])
            j.accept(self.d,dict(status='bound',item=NEW['item'],managerCount=manager))
            self.assertEqual(j.view().get('managerCount'),manager if type(manager) is int else None)
            self.finish(j,dict(READ,total=total,empty=total==0,rows=[] if total==0 else READ['rows']),status)
            if manager==5:
                self.assertIn('卡片显示 %d 条'%card,j.reason)
                self.assertIn('评论管理显示 5 条',j.reason)
                self.assertIn('评论区显示 2 条',j.reason)
                self.assertNotIn('作品编号',j.reason)
                self.assertEqual(j.stats['added']+j.stats['duplicate'],2)

    def test_bound_manager_without_readable_rows(self):
        j=self.begin()
        self.catalog(j)
        j.accept(self.d,dict(status='bound',item=NEW['item'],managerCount=3))
        for _ in range(32):
            j.accept(self.d,dict(status='loading',step='commentRows',reader=2,diag=dict(commentRows=0)))
        self.assertEqual(j.status,PARTIAL)
        self.assertIn('等待评论内容超时',j.reason)
        self.assertEqual(j.view()['diag'],dict(commentRows=0))
        self.assertEqual(self.d.listpage({})['all'],0)

    def local_start(self,owner='a'*64,note=None,count=2):
        j=self.begin()
        choice=note or dict(NEW,item='',source='recent')
        p=dict(status='catalog',notes=[dict(choice,commentCount=count)],ownerKey=owner,canLatest=True)
        j.accept(self.d,p)
        j.accept(self.d,p)
        self.assertEqual(j.index,0)
        diag=dict(emptyPanel=0,accountFound=1,accountMatch=0,coverMatch=1,matchedCards=1,headers=1,ids=0,managerCount=count)
        j.accept(self.d,dict(status='awaitWork',step='managerLocal',diag=diag))
        payload=dict(status='bound',title=choice['title'],published=choice['published'],item='',link='',localMatch=True,
                     ownerKey=owner,managerCount=count,diag=diag)
        return j,payload

    def local_read(self,j,p,**data):
        j.accept(self.d,p)
        self.assertTrue(j.bound,j.reason)
        self.assertTrue(j.view()['localIdentity'])
        item=j.state()['readItem']
        self.assertRegex(item,r'^local-[0-9a-f]{64}$')
        self.assertEqual(j.spec['canonical'],'')
        event=dict(READ,item=item,localMatch=True,diag=p['diag'])
        event.update(data)
        self.finish(j,event)
        return j.item

    def test_local_manager_preserves_drafts_replies_knowledge_and_incremental_dedup(self):
        j,p=self.local_start()
        first=self.local_read(j,p)
        self.assertTrue(first.startswith('wxv:local-'))
        self.assertNotIn(p['ownerKey'],json.dumps(j.view()))
        self.assertEqual(self.d.listpage(dict(platform='wxv',work='current'))['total'],2)
        self.assertEqual(self.d.detail(1)['vid'],first)
        scope=self.d.detail(1)['scope']
        self.d.call('kb.put',dict(scope=scope,category='木材知识',title='样例知识',questions=ROW['body'],answer='模拟木材',enabled=True))
        self.d.call('reply.record',dict(self.d.detail(1),action='done',operator='样例',confirmed=True,content='模拟确认'))
        self.d.call('save',dict(self.d.detail(2),draft='草稿'))
        j,p=self.local_start(count=3)
        newrow=dict(ROW,key='id:c3',body='新增样例')
        self.assertEqual(self.local_read(j,p,rows=[ROW,REPLY,newrow],total=3),first)
        self.assertEqual((j.stats['added'],j.stats['duplicate']),(1,2))
        self.assertEqual(self.d.detail(1)['phase'],'已回复')
        self.assertEqual(self.d.detail(2)['draft'],'草稿')
        self.assertEqual(self.d.detail(1)['scope'],scope)
        self.assertEqual(len(self.d.knowledge()),1)
        self.assertEqual(self.d.listpage(dict(platform='wxv',work='current'))['total'],3)

    def test_local_account_date_title_isolation(self):
        works=set()
        for owner,n in [('a',NEW),('b',NEW),('a',dict(NEW,published='2026-02-18 09:43')),('a',dict(NEW,title='新样例'))]:
            j,p=self.local_start(owner*64,dict(n,item='',source='recent'))
            works.add(self.local_read(j,p))
            self.assertEqual(j.stats['added'],2)
        self.assertEqual(len(works),4)
        self.assertEqual(len({self.d.detail(i)['scope'] for i in range(1,9)}),4)

    def test_no_unverified_local_bindings(self):
        for change in [dict(item='123'),dict(ownerKey='b'*64),dict(title='不同'),dict(published='2026-02-18 09:44'),
                       dict(link=BASE+'123'),dict(diag={}),dict(localMatch=False)]:
            j,p=self.local_start()
            j.accept(self.d,dict(p,**change))
            self.assertEqual(j.status,PARTIAL)
            self.assertFalse(j.bound)
        for diag in [dict(matchedCards=2),dict(headers=2),dict(ids=1),dict(accountFound=False),dict(coverMatch=0,relatedMatches=1)]:
            j,p=self.local_start()
            p['diag'].update(diag)
            j.accept(self.d,p)
            self.assertFalse(j.bound)
        self.assertEqual(self.d.listpage({})['all'],0)

    def test_local_requires_two_checks_and_continuity(self):
        j,p=self.local_start()
        j.accept(self.d,dict(status='awaitWork',step='managerLoading'))
        j.accept(self.d,p)
        self.assertFalse(j.bound)
        for event in [dict(status='accountChanged'),dict(READ,localMatch=False),dict(READ,localMatch=True,diag={})]:
            j,p=self.local_start()
            j.accept(self.d,p)
            j.accept(self.d,dict(event,item=j.state()['readItem']))
            self.assertEqual(j.status,PARTIAL)
            self.assertEqual(self.d.listpage({})['all'],0)
        j,p=self.local_start()
        j.accept(self.d,dict(status='login'))
        j.accept(self.d,p)
        self.assertEqual(j.status,PARTIAL)
        self.assertFalse(j.bound)

    def test_no_id_missing_owner_or_evidence_exits_with_guidance(self):
        for step in ('managerAccount','managerEvidence'):
            j,p=self.local_start()
            for i in range(10):j.accept(self.d,dict(status='awaitWork',step=step,diag=p['diag']))
            self.assertTrue(j.finished)
            self.assertEqual(j.status,PARTIAL)
            self.assertIn('未导入',j.reason)

    def test_native_id_arrives_late_and_alias_conflict(self):
        local=self.local_read(*self.local_start())
        j,p=self.local_start()
        j.accept(self.d,dict(p,item=NEW['item'],localMatch=False,link=BASE+NEW['item']))
        self.assertEqual(j.item,local)
        self.finish(j)
        self.assertEqual(j.stats['duplicate'],2)
        self.assertEqual(self.local_read(*self.local_start()),local)
        j,p=self.local_start()
        j.accept(self.d,dict(p,item='777',localMatch=False))
        self.assertEqual(j.status,PARTIAL)
        self.assertFalse(j.bound)
        self.assertEqual(self.d.listpage({})['all'],2)

    def test_native_first_local_repeat_uses_same_work(self):
        j,p=self.local_start()
        j.accept(self.d,dict(p,item=NEW['item'],localMatch=False))
        self.finish(j)
        key=j.item
        again,p=self.local_start()
        self.assertEqual(self.local_read(again,p),key)
        self.assertEqual(again.stats['duplicate'],2)

if __name__=='__main__':unittest.main(verbosity=2)
