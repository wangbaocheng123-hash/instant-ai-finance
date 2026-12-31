"""Desktop scope regression tests. Temporary databases and synthetic inputs only."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from browser import Job, work_url
from core import Desk, digest


CURRENT = 'dy:12345678'
OLDER = 'dy:12345679'
NOTE = 'xhs:abcdef0123456789abcdef01'
OWNER = 'fixture.owner'


def comment(cid, body='这是什么木头？', **fields):
    return dict(cid=cid, body=body, uid='shared', name='测试木友', **fields)


class ScopeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.d = Desk(Path(root.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)
        for method in ('connect.reply', 'connect.fetch', 'browser.subprocess.Popen'):
            guard = patch(method, side_effect=AssertionError('offline fixtures only'))
            blocked = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(blocked.assert_not_called)
        self.d.call('latest.config', dict(owner=OWNER, engine='chrome', enabled=False))

    def add(self, vid, *records, account=None, run=None):
        site = '小红书' if vid.startswith('xhs:') else '抖音'
        cfg = dict(account=account or site+'网页', item=vid, title='同名木工作品')
        result = self.d.ingest(records, cfg, site+'浏览器', run=run)
        self.assertEqual(result['added'], len(records))

    def report(self, vid, owner=OWNER, status='需核对'):
        db = self.d.conn
        seq = db.execute('SELECT count(*) FROM latest_runs').fetchone()[0] + 1
        data = dict(status=status, finished=True, published='2025-06-02 13:20' if vid else '',
                    title='同名木工作品', item=vid, startedAt='2025-06-03 11:00:00',
                    finishedAt='2025-06-03 11:01:00', main=1, replies=0, total=2,
                    url='https://www.douyin.com/video/'+vid[3:] if vid else '')
        with db:
            db.execute('INSERT INTO latest_runs(run,owner,started,active,report) VALUES(?,?,?,0,?)',
                       ('run-'+str(seq), owner, seq, json.dumps(data)))

    def page(self, platform='dy', **params):
        return self.d.listpage(dict(platform=platform, **params))

    def ids(self, platform='dy', **params):
        return {r['id'] for r in self.page(platform, **params)['items']}

    def test_latest_belongs_to_owner_not_last_arrival(self):
        self.add(CURRENT, comment('q1', published='2025-06-03'))
        self.add(OLDER, comment('q1', published='2025-06-10'))
        self.add(NOTE, comment('q1'))
        self.report(CURRENT)
        self.report(OLDER, owner='different.owner')
        self.report('', status='等待连接')
        page = self.page(lane='todo')
        self.assertEqual([r['id'] for r in page['items']], [1])
        self.assertEqual(page['items'][0]['platform'], 'dy')
        self.assertEqual((page['all'], page['totals']['todo']), (1, 1))
        self.assertEqual({w['vid'] for w in page['options']}, {CURRENT, OLDER})
        current = next(w for w in page['options'] if w['vid'] == CURRENT)
        self.assertEqual(page['selected'], current['key'])
        self.assertEqual(self.ids(work='all', lane='todo'), {1, 2})
        self.assertEqual(self.ids('all', work='all', lane='todo'), {1, 2, 3})
        self.assertEqual(self.d.listpage({})['all'], 3)

    def test_explicit_selection_distinguishes_accounts_and_titles(self):
        self.add(CURRENT, comment('same'))
        self.add(CURRENT, comment('same'), account='第二个账号')
        self.add(OLDER, comment('same'))
        self.report(CURRENT)
        page = self.page(work='current')
        self.assertEqual(self.ids(), {1})
        options = {(w['account'], w['vid']): w['key'] for w in page['options']}
        self.assertEqual(len(set(options.values())), 3)
        second = options[('第二个账号', CURRENT)]
        old = options[('抖音网页', OLDER)]
        self.assertEqual(self.ids(work=second, lane='todo'), {2})
        self.assertEqual(self.ids(work=old, q='A00003'), {3})
        self.assertFalse(self.ids(work=second, q='A00001'))
        self.assertEqual(self.ids(work='all'), {1, 2, 3})

    def test_sidebar_category_counts_stay_in_platform_and_work(self):
        self.add(CURRENT, comment('one', '多少钱一个？'), comment('two', '漂亮'))
        self.add(OLDER, comment('older', '多少钱一个？'))
        self.add(NOTE, comment('note', '多少钱一个？'))
        self.report(CURRENT)
        hidden = self.page(lane='done', q='A99999')
        self.assertEqual(hidden['total'], 0)
        self.assertEqual(hidden['bucket'][0], 1)
        self.assertEqual(hidden['bucket'], self.page()['bucket'])
        self.assertEqual(self.page(tag='0')['total'], hidden['bucket'][0])
        self.assertEqual(self.page(work='all')['bucket'][0], 2)
        self.assertEqual(self.page('all')['bucket'][0], 3)

    def test_new_report_changes_current_even_if_no_comments(self):
        self.add(OLDER, comment('q1'))
        self.report(OLDER)
        self.assertEqual(self.ids(), {1})
        self.report(CURRENT)
        empty = self.page()
        self.assertEqual((empty['all'], empty['total'], empty['items']), (0, 0, []))
        self.assertFalse(empty['totals'].get('todo', 0))
        self.add(CURRENT, comment('q1'))
        self.assertEqual(self.ids(), {2})
        self.assertEqual(self.ids(work='all'), {1, 2})

    def test_other_platforms_never_inherit_douyin_selection(self):
        self.add(CURRENT, comment('a'))
        self.report(CURRENT)
        self.add(NOTE, comment('a'))
        self.add('xhs:abcdef0123456789abcdef02', comment('b'))
        self.assertEqual(self.ids('xhs'), {3})
        self.assertEqual(self.ids('xhs', work='all'), {2, 3})
        self.assertEqual(self.ids(), {1})
        for platform in ('bili', 'wxv', 'other'):
            with self.subTest(platform=platform):
                data = self.page(platform)
                self.assertEqual(data['all'], 0)
                self.assertFalse(data['items'])
                self.assertFalse(data['options'])
                self.assertFalse(data['totals'].get('todo', 0))

    def test_batch_badges_and_categories_follow_scope(self):
        self.add(CURRENT, comment('a', '这个多少钱？'), comment('b', '太棒了！'), run='mixed')
        self.add(OLDER, comment('a', '可以定制吗？'), run='mixed')
        self.add(NOTE, comment('a', '可以定制吗？'), run='mixed')
        self.report(CURRENT)
        summary = self.page()
        self.assertEqual([summary['totals'].get(k, 0) for k in
                          ('fresh', 'ask', 'buy', 'custom', 'chat', 'todo')], [2, 1, 1, 0, 1, 1])
        self.assertEqual(summary['bucket'][1], 0)
        self.assertEqual(self.ids(lane='fresh'), {1, 2})
        self.assertEqual(self.ids(lane='ask'), {1})
        self.assertEqual(self.ids('xhs', lane='custom'), {4})
        self.assertEqual(self.ids(work='all', tag='1'), {3})
        self.assertEqual(self.ids('all', work='all', lane='custom'), {3, 4})

    def test_reply_and_related_comment_boundaries(self):
        self.add(CURRENT, comment('q1'))
        self.add(OLDER, comment('q1'), comment('q2', '同一楼的讨论', parent='q1'))
        self.add(NOTE, comment('q1'))
        self.report(CURRENT)
        self.d.call('reply.record', dict(self.d.detail(2), action='done', operator='测试客服',
                                         confirmed=True, content='模拟已核实'))
        self.assertEqual(self.ids(lane='todo'), {1})
        self.assertFalse(self.ids(lane='done'))
        self.assertFalse(self.page()['totals'].get('done', 0))
        self.assertEqual(self.ids(lane='done', work='all'), {2})
        self.assertFalse(self.ids('xhs', lane='done'))
        self.assertEqual(self.ids('xhs', lane='todo'), {4})
        self.assertFalse(self.ids(q='重复咨询'))
        detail = self.d.detail(1)
        self.assertFalse(detail['related'])
        self.assertFalse(detail['thread'])
        self.assertEqual({item['id'] for item in self.d.detail(2)['thread']}, {3})

    def test_export_and_knowledge_generation_share_the_selection(self):
        self.add(CURRENT, comment('q1'))
        self.add(OLDER, comment('q1'))
        self.add(NOTE, comment('q1'))
        self.report(CURRENT)
        for idx in (1, 2, 3):
            self.d.call('kb.put', dict(scope=self.d.detail(idx)['scope'], title='测试用材',
                category='木材知识', questions='这是什么木头？', answer='样例材料'+str(idx), enabled=True))
        selection = dict(platform='dy', work='current', lane='todo')
        with self.d.export(selection).open(encoding='utf-8-sig', newline='') as handle:
            saved = list(csv.DictReader(handle))
        self.assertEqual([r['本机编号'] for r in saved], ['A00001'])
        plan = self.d.call('kb.plan', selection)
        self.assertEqual((plan['total'], plan['count']), (1, 1))
        with self.assertRaises(ValueError):
            self.d.call('kb.batch', dict(selection, platform='xhs', token=plan['token']))
        self.assertEqual(self.d.call('kb.batch', dict(selection, token=plan['token'])), 1)
        self.assertEqual([self.d.get(i)['draft'] for i in (1, 2, 3)], ['样例材料1', '', ''])

    def test_pagination_never_spills_into_other_works(self):
        for vid in (CURRENT, OLDER):
            self.add(vid, *(comment(str(i)) for i in range(61)))
        self.report(CURRENT)
        first, last = self.page(), self.page(start=60)
        self.assertEqual((first['all'], first['total'], len(first['items'])), (61, 61, 60))
        self.assertEqual(len(last['items']), 1)
        self.assertEqual({x['id'] for x in first['items'] + last['items']}, set(range(1, 62)))

    def legacy_question(self, account='同名账号'):
        # Reproduce the pre-platform importer without depending on its current defaults.
        vid = CURRENT[3:]
        cfg = dict(account=account, url='https://www.douyin.com/video/'+vid)
        self.d.ingest([comment('q1')], cfg)
        with self.d.conn:
            self.d.conn.execute('UPDATE comments SET vid=?,signature=? WHERE id=1',
                                (vid, digest([False, account, vid, 'q1'])))
        return cfg

    def test_legacy_bare_number_and_prefixed_id_share_one_thread(self):
        cfg = self.legacy_question()
        original = self.d.get(1)
        imported = self.d.ingest([comment('q1'), comment('r1', '作者示例', parent='q1', mine='1')],
                                 dict(cfg, platform='dy', item=CURRENT))
        self.assertEqual((imported['added'], imported['duplicate'], imported['skipped']), (1, 1, 0))
        self.assertEqual(len(self.page(work='all')['options']), 1)
        question, reply = self.d.detail(1), self.d.detail(2)
        self.assertEqual(question['signature'], original['signature'])
        self.assertEqual(question['work'], reply['work'])
        self.assertEqual(question['scope'], reply['scope'])
        self.assertEqual([c['id'] for c in question['thread']], [2])
        self.assertFalse(question['canReply'])
        self.assertEqual(self.ids(work='all', lane='verify'), {1})
        self.assertFalse(self.ids(work='all', lane='done'))
        again = self.d.ingest([comment('r1', '作者示例', parent='q1', mine='1')], cfg)
        self.assertEqual((again['added'], again['duplicate']), (0, 1))

    def test_browser_does_not_duplicate_an_imported_legacy_question(self):
        cfg = self.legacy_question('抖音网页')
        original = self.d.get(1)
        job = Job(work_url(cfg['url']), 'chrome')
        job.index_existing(self.d)
        job.ingest(self.d, [dict(key='id:q1', parent='', name=original['name'],
                                 uid=original['uid'], body=original['body'], likes=500)])
        self.assertEqual((job.stats['added'], job.stats['duplicate']), (0, 1))
        self.assertEqual(self.d.get(1), original)
        self.assertEqual(self.ids(work='all', lane='todo'), {1})
        self.assertFalse(self.ids(work='all', lane='fresh'))

    def test_unclassified_same_number_does_not_claim_douyin_thread(self):
        cfg = self.legacy_question()
        other = dict(account=cfg['account'], item=CURRENT[3:], platform='other')
        records = [comment('q1'), comment('r1', '作者示例', parent='q1', mine='1')]
        imported = self.d.ingest(records, other)
        self.assertEqual((imported['added'], imported['duplicate'], imported['skipped']), (2, 0, 0))
        self.assertEqual(self.d.ingest(records, other)['duplicate'], 2)
        self.assertEqual(self.ids('other', work='all'), {2, 3})
        self.assertEqual(self.ids('other', lane='verify'), {2})
        self.assertEqual(self.ids('dy', work='all', lane='todo'), {1})
        original = self.d.detail(1)
        self.assertTrue(original['canReply'])
        self.assertFalse(original['thread'])
        self.assertFalse(original['related'])
        self.assertNotEqual(original['scope'], self.d.detail(2)['scope'])
        self.assertEqual([r['id'] for r in self.d.detail(2)['thread']], [3])

    def test_empty_browser_read_clears_only_that_works_arrivals(self):
        spec = work_url('https://www.xiaohongshu.com/explore/'+NOTE[4:])
        first = Job(spec, 'chrome')
        self.assertEqual(first.ingest(self.d, [dict(key='id:q1', parent='', name='木友',
                                                   body='这是什么木头？')]), 1)
        self.add('xhs:abcdef0123456789abcdef02', comment('q1'))
        options = {w['vid']: w['key'] for w in self.page('xhs')['options']}
        key = options.pop(NOTE)
        second = next(iter(options.values()))
        self.assertEqual(self.ids('xhs', work=key, lane='ask'), {1})
        self.assertEqual(Job(spec, 'chrome').ingest(self.d, []), 0)
        self.assertEqual(self.ids('xhs', work=key, lane='todo'), {1})
        self.assertFalse(self.ids('xhs', work=key, lane='fresh'))
        self.assertFalse(self.page('xhs', work=key)['totals'].get('ask', 0))
        self.assertEqual(self.ids('xhs', work=second, lane='fresh'), {2})

    def test_wrong_platform_work_or_target_blocks_actions(self):
        for vid in (CURRENT, OLDER, NOTE):
            self.add(vid, comment('q1'))
        original = self.d.detail(1)
        old = self.d.detail(2)['work']
        with patch('core.os.startfile', create=True) as launch:
            for change in (dict(platform='xhs'), dict(platform='all'),
                           dict(work=old), dict(target=old, work='all')):
                request = dict(original, **change)
                request.update(action='done', operator='测试客服', confirmed=True, content='模拟已核实')
                for op in ('save', 'reply.record', 'kb.generate', 'send', 'open'):
                    with self.subTest(change=change, op=op):
                        with self.assertRaisesRegex(ValueError, '平台|作品'):
                            self.d.call(op, request)
            launch.assert_not_called()
        for op in ('batch', 'kb.plan', 'kb.batch'):
            with self.assertRaisesRegex(ValueError, '平台'):
                self.d.call(op, dict(platform='all', work='all'))
        self.assertEqual(self.d.detail(1), original)
        self.assertEqual(self.ids(work='all', lane='todo'), {1, 2})
        self.assertEqual(self.ids('xhs', lane='todo'), {3})


if __name__ == '__main__':
    unittest.main(verbosity=2)
