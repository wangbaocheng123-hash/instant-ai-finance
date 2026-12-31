"""Pure, synthetic checks for evidence labels. No database or network access."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from intent import reply_evidence
from core import Desk


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.pending=dict(state='待回复',receipt='',tags='3')
        self.old=dict(self.pending,state='已回复')

    def test_valid_receipt_and_missing_receipts(self):
        for code in ('reply-key',123,'  ok  '):
            self.assertEqual(reply_evidence(dict(self.old,receipt=code),{},True,True),('已回复','平台回执'))
        for code in ('',0,'  ',None,'0','NULL','false','not an id',False):
            self.assertEqual(reply_evidence(dict(self.old,receipt=code),{}),('待核对','旧标记待核实'))

    def test_only_explicit_manual_confirmation_wins_over_thread(self):
        self.assertEqual(reply_evidence(self.old,{},True,True),('已回复','人工确认'))
        event=dict(phase='已回复',kind='manual')
        self.assertEqual(reply_evidence(self.old,event,author=True),('已回复','人工确认'))
        event['phase']='回复中'
        self.assertEqual(reply_evidence(self.pending,event),('',''))

    def test_author_observation_does_not_count_as_our_reply(self):
        for entry in [dict(kind='author'),dict(evidence=9,content='样本',operator='测试用户')]:
            entry['phase']='已回复'
            self.assertEqual(reply_evidence(self.old,entry),('待核对','检测到作者回复'))
        for src in [self.pending,self.old]:
            self.assertEqual(reply_evidence(src,{},author=True),('待核对','检测到作者回复'))

    def test_note_is_not_confirmation(self):
        event=dict(phase='已回复',operator='示例操作员',note='记录',content='')
        self.assertEqual(reply_evidence(self.old,event),('待核对','旧标记待核实'))
        self.assertEqual(reply_evidence(self.old,dict(event,kind='note',content='示例')),('待核对','旧标记待核实'))
        self.assertEqual(reply_evidence(dict(self.old,draft='示例'),{}),('待核对','旧标记待核实'))

    def test_legacy_nonempty_manual_and_platform_log(self):
        entry=dict(phase='已回复',operator='示例操作员',content='测试内容',evidence=None)
        self.assertEqual(reply_evidence(self.old,entry),('已回复','人工确认'))
        for uncertain in (dict(entry,operator='系统'),dict(entry,note='平台回执 mock')):
            self.assertEqual(reply_evidence(self.old,uncertain),('待核对','旧标记待核实'))

    def test_explicit_release_and_inactive_rows(self):
        self.assertEqual(reply_evidence(self.pending,dict(kind='release',phase='待回复'),author=True),('',''))
        self.assertEqual(reply_evidence(dict(self.pending,tags='8'),{},author=True),('',''))
        self.assertEqual(reply_evidence(dict(self.pending,state='已归档'),{},author=True),('',''))
        self.assertEqual(reply_evidence(self.pending,dict(phase='无需回复'),author=True),('',''))
        for state in ('待回复','待核对','回复中','已生成草稿'):
            self.assertEqual(reply_evidence(dict(self.pending,state=state),{}),('',''))

class EvidenceIntegrationTests(unittest.TestCase):
    """Simulate pre-log status rows with matching IDs on two different works."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d=Desk(Path(self.tmp.name))
        self.addCleanup(lambda:self.d.conn.close())
        with self.d.conn as db:
            # Direct fixture inserts mimic old versions without synthesising new reply events.
            def add(idx,cid,state='已回复',vid='dy:123450001',parent='',receipt=''):
                db.execute("""INSERT INTO comments
                    (id,signature,source,account,vid,title,url,cid,parent,uid,name,body,likes,
                     published,received,tags,score,reason,state,receipt)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (idx,'sig'+str(idx),'抖音浏览器','抖音网页',vid,'示例','',cid,parent,'user'+str(idx),
                     '示例',('示例答复' if parent else '什么木头？'),0,'','2026-01-01 00:00:01',
                     '8' if parent else '3',0,'',state,receipt))
            add(1,'manual')
            add(2,'signal')
            add(3,'unknown')
            add(4,'platform',receipt='ack-1')
            add(5,'reply-a','已归档',parent='manual')
            add(6,'reply-b','已归档',parent='signal')
            add(7,'signal','待回复',vid='dy:123450002')
            add(8,'legacy','待回复')
            add(9,'reply-c','已归档',parent='legacy')
            self.d.event(1,'手动标记已回复','示例答复')
            # Old note-only entries repeated a raw state but did not verify the reply.
            self.d.record_reply(2,'已回复','示例操作员','仅备注')
        self.scope=dict(platform='dy',work=self.d.detail(1)['work'])

    def record(self,idx,action,**kw):
        return self.d.call('reply.record',dict(self.d.detail(idx),action=action,operator='测试客服',**kw))

    def test_legacy_proof_totals_and_work_isolation(self):
        page=self.d.listpage(self.scope)
        self.assertEqual(page['proofs'],{'人工确认':1,'平台回执':1,'检测到作者回复':2,'旧标记待核实':1})
        self.assertEqual(page['totals']['done'],2)
        self.assertEqual(page['totals']['verify'],3)
        done=self.d.listpage(dict(self.scope,lane='done'))['items']
        self.assertEqual({r['id'] for r in done},{1,4})
        self.assertEqual(self.d.detail(1)['proof'],'人工确认')
        self.assertTrue(self.d.detail(7)['canReply'])
        for r in page['items']:
            detail=self.d.detail(r['id'])
            self.assertEqual((r['phase'],r['proof']),(detail['phase'],detail['proof']))
            self.assertFalse(detail['canReply'])

    def test_notes_neither_unlock_nor_upgrade_evidence(self):
        for idx in (1,2,3,4,8):
            before=self.d.detail(idx)
            observed=self.record(idx,'note',note='补充备注')
            self.assertEqual((observed['phase'],observed['proof']),(before['phase'],before['proof']))
            self.assertFalse(observed['canReply'])
            self.assertEqual(self.d.get(idx)['state'],before['state'])
        self.d.conn.close()
        self.d=Desk(Path(self.tmp.name))
        self.assertEqual(self.d.listpage(self.scope)['totals']['done'],2)
        self.assertEqual(self.d.listpage(self.scope)['totals']['verify'],3)
        with self.assertRaises(ValueError):self.record(2,'claim')
        with self.assertRaises(ValueError):self.record(2,'release',confirmed=False,note='未核实')
        resolved=self.record(2,'done',confirmed=True,content='示例答复')
        self.assertEqual((resolved['phase'],resolved['proof']),('已回复','人工确认'))
        self.assertEqual(self.d.listpage(self.scope)['totals']['done'],3)
        self.assertFalse(self.record(2,'note',note='备注')['canReply'])

    def test_explicit_release_remains_effective_after_note(self):
        opened=self.record(8,'release',confirmed=True,note='原作者回复对象不同，已核实')
        self.assertTrue(opened['canReply'])
        updated=self.record(8,'note',note='仍需处理')
        self.assertEqual((updated['phase'],updated['proof']),('待回复',''))
        self.assertTrue(updated['canReply'])
        self.assertEqual(self.d.listpage(dict(self.scope,lane='todo'))['total'],1)

if __name__=='__main__':unittest.main(verbosity=2)
