"""Knowledge and draft regression tests. All work IDs and messages are synthetic."""
import sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Desk
from intent import WOOD_KIND, question_key

class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d=Desk(Path(folder.name))
        self.addCleanup(self.d.conn.close)
        self.call=self.d.call
        self.work='dy:12345678901'
        for key,account in [(self.work,'a'),('dy:12345678902','a'),(self.work,'b'),('xhs:12345678901','a')]:
            self.d.ingest([dict(body='这是什么木头？',cid='one')],dict(item=key,account=account,title='相同标题'))
        self.scope=self.d.detail(1)['scope']
        self.form=dict(title='本集木料',category='木材知识',scope=self.scope,questions='那是什么木料？',answer='这块是示例木料。',enabled=True)

    def put(self,**kw):
        return self.call('kb.put',dict(self.form,**kw))

    def choose(self,choice):
        return self.d.listpage({'knowledge':choice})['total']

    def test_aliases(self):
        for x in ('请问爷爷这是什么木头？','这红色的是什么木头啊','那是什么木材','这是哪种树种','什么木料，油性这么好',
                  '爷爷用的是什么木材呀？','这个是什么材质','这种木头叫什么名字','用的是啥木头'):
            self.assertEqual(question_key(x),WOOD_KIND,x)
        for x in ('木头真好','上一集是什么木头','手柄是什么木头？','这是什么木头，多少钱？',
                  '是什么木头做的，哪里能买','这木头什么价','你用的不是这种木头吗','木料为什么会裂'):
            self.assertNotEqual(question_key(x),WOOD_KIND,x)

    def test_isolation_and_unidentified(self):
        self.d.ingest([dict(body='什么木头？')],dict(title='相同标题',account='a'))
        self.assertFalse(self.d.detail(5)['scope'])
        self.assertEqual(self.choose('wood'),5)
        self.assertFalse(self.d.detail(1)['suggestion'])
        self.assertEqual(self.call('kb.preview',self.form)['total'],1)
        key=self.put()
        self.assertEqual(self.choose('match'),1)
        self.assertEqual(self.choose('entry:'+str(key)),1)
        self.assertEqual(self.choose('missing'),4)
        for i in (2,3,4,5):
            self.assertFalse(self.d.detail(i)['suggestion'])
            with self.assertRaises(ValueError):self.call('kb.generate',self.d.detail(i))
        for s in ('*','','unknown'):
            with self.assertRaises(ValueError):self.put(scope=s)

    def test_confirmed_only_and_conflict(self):
        key=self.put(enabled=False)
        self.assertEqual(self.choose('match'),0)
        self.put(id=key,revision=1)
        self.assertEqual(self.choose('match'),1)
        with self.assertRaises(ValueError):self.put(id=key,revision=1)
        self.put(answer='另一种答案。')
        self.assertEqual(self.choose('conflict'),1)
        self.assertFalse(self.d.detail(1)['suggestion'])
        self.assertEqual(self.call('kb.plan',{})['count'],0)
        with self.assertRaises(ValueError):self.call('kb.generate',self.d.detail(1))
        self.call('kb.delete',dict(id=key,revision=2))
        self.assertEqual(self.d.detail(1)['suggestion'],'另一种答案。')

    def test_general_and_specific(self):
        for w in (self.work,'dy:12345678902'):
            self.d.ingest([dict(body='请问如何保养木头？',cid='two')],dict(item=w,account='a'))
        self.put(scope='*',questions='怎么保养木材？'+'\n木料保养方法',answer='通用答复')
        self.put(questions='怎样保养木料？',answer='本集答复')
        self.assertEqual(self.d.detail(5)['suggestion'],'本集答复')
        self.assertEqual(self.d.detail(6)['suggestion'],'通用答复')

    def test_batch_respects_filters_and_drafts(self):
        self.d.ingest([dict(body='这是什么木材？',cid=str(i),mine=(i==3)) for i in range(4)],dict(item=self.work,account='a'))
        self.put()
        self.call('save',dict(self.d.detail(5),draft='保留手写草稿'))
        self.call('state',dict(self.d.detail(6),state='已回复'))
        self.assertEqual(self.d.detail(8)['kb'],'skip')
        self.assertEqual(self.call('kb.plan',dict(video='dy:12345678902'))['count'],0)
        self.assertEqual(self.call('kb.plan',dict(q='A00007'))['count'],1)
        plan=self.call('kb.plan',{})
        self.assertEqual(plan['count'],2)
        with patch('connect.reply') as post:
            self.assertEqual(self.call('kb.batch',dict(token=plan['token'])),2)
            with self.assertRaises(ValueError):self.call('kb.batch',dict(token=plan['token']))
            post.assert_not_called()
        self.assertEqual(self.choose('generated'),2)
        self.assertEqual(self.choose('review'),3)
        self.assertEqual(self.call('kb.plan',{})['count'],0)
        self.assertEqual(self.d.get(5)['draft'],'保留手写草稿')
        self.assertEqual(self.d.get(6)['state'],'已回复')
        self.assertEqual(self.d.get(8)['draft'],'')

    def test_edit_requires_review(self):
        key=self.put()
        original=self.call('kb.generate',self.d.detail(1))
        self.assertEqual(original['draft'],self.form['answer'])
        with self.assertRaises(ValueError):self.call('kb.generate',original)
        checked=self.call('kb.approve',original)
        self.assertTrue(checked['approved'])
        self.assertEqual(self.choose('approved'),1)
        self.put(id=key,revision=1,answer='修订的答案')
        self.assertEqual(self.choose('stale'),1)
        self.assertEqual(self.choose('approved'),0)
        self.assertEqual(self.d.get(1)['draft'],original['draft'])
        with self.assertRaises(ValueError):self.call('kb.copy',self.d.detail(1))
        with self.assertRaises(ValueError):self.call('kb.approve',checked)
        new=self.call('kb.generate',dict(self.d.detail(1),replace=True))
        self.assertEqual(new['draft'],'修订的答案')
        with self.assertRaises(ValueError):self.call('kb.copy',new)
        self.call('kb.approve',new)
        self.call('save',dict(new,draft='人工修改'))
        self.assertFalse(self.d.detail(1)['approved'])
        self.call('kb.delete',dict(id=key,revision=2))
        self.assertTrue(self.d.detail(1)['stale'])
        self.assertEqual(self.d.get(1)['draft'],'人工修改')
        self.assertTrue(self.call('kb.approve',self.d.detail(1))['approved'])

    def test_knowledge_changes_after_preview(self):
        key=self.put()
        plan=self.call('kb.plan',{})
        self.put(id=key,revision=1,answer='新知识')
        with self.assertRaises(ValueError):self.call('kb.batch',dict(token=plan['token']))
        self.assertFalse(self.d.get(1)['draft'])

    def test_backup_review_and_demo(self):
        self.put()
        self.call('kb.approve',self.call('kb.generate',self.d.detail(1)))
        demo=Desk(self.d.root,True)
        try:self.assertEqual(demo.call('kb.list',{})['entries'],[])
        finally:demo.conn.close()
        other=self.d.root/'restored'
        with zipfile.ZipFile(self.d.backup()) as z:z.extractall(other)
        restored=Desk(other)
        try:
            self.assertEqual(restored.detail(1)['suggestion'],self.form['answer'])
            self.assertTrue(restored.detail(1)['approved'])
            self.assertFalse(restored.detail(2)['suggestion'])
        finally:restored.conn.close()

if __name__=='__main__':unittest.main(verbosity=2)
