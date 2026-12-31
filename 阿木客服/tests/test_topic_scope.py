"""Offline checks of the pending-inquiry list and the CSV produced from it."""
import csv
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import Desk


CURRENT = 'dy:12345678'
OLDER = 'dy:12345679'
NOTE = 'xhs:abcdef0123456789abcdef01'
OWNER = 'sample.topics'
WOOD = '这是什么木头？'
PIN = '柄头加榫钉会不会断？'
WEDGE = '凿子加楔有什么作用？'
QUESTIONS = {
    WOOD: 'wood', '那是什么木头？': 'wood',
    PIN: 'tech', WEDGE: 'tech',
    '这个多少钱？': 'buy',
    '可以按我的尺寸定制吗？': 'custom',
    '请问这个凳子有多重？': 'product',
    '我的订单怎么退货？': 'service',
    '请问几点直播？': 'other',
}
TODO = dict(platform='dy', work='current', lane='todo', topic='')


class TopicScopeTests(unittest.TestCase):
    def setUp(self):
        for method in ('socket.socket', 'browser.subprocess.Popen', 'connect.fetch', 'connect.reply'):
            guard = patch(method, side_effect=AssertionError('offline synthetic tests only'))
            blocked = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(blocked.assert_not_called)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Desk(Path(folder.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)
        self.d.call('latest.config', dict(owner=OWNER, engine='chrome', enabled=False))
        report = dict(item=CURRENT, published='2025-06-01 09:00', finished=True,
                      title='同名木工作品', status='需核对')
        with self.d.conn:
            self.d.conn.execute('INSERT INTO latest_runs(run,owner,started,active,report) VALUES(?,?,?,0,?)',
                                ('fixture', OWNER, 1, json.dumps(report)))

    def add(self, work, *bodies):
        site = '小红书' if work == NOTE else '抖音'
        cfg = dict(account=site+'网页', item=work, title='同名木工作品')
        records = [dict(name='测试木友', uid='u'+str(i), cid='q'+str(i), body=body)
                   for i, body in enumerate(bodies)]
        result = self.d.ingest(records, cfg, site+'浏览器')
        self.assertEqual(result['added'], len(records))

    def page(self, **params):
        return self.d.listpage({**TODO, **params})

    def assert_counts(self, page, **expected):
        self.assertEqual({t: page['topics'].get(t, 0) for t in set(QUESTIONS.values())},
                         {t: expected.get(t, 0) for t in set(QUESTIONS.values())})

    def test_topics_are_exclusive_and_counted_before_selection(self):
        self.add(CURRENT, *QUESTIONS, '爷爷的手艺真棒！')
        all_topics = self.page()
        self.assertEqual(all_topics['total'], len(QUESTIONS))
        self.assertEqual({r['body']: r['topic'] for r in all_topics['items']}, QUESTIONS)
        expected = Counter(QUESTIONS.values())
        self.assert_counts(all_topics, **expected)
        for topic, count in expected.items():
            with self.subTest(topic=topic):
                page = self.page(topic=topic)
                self.assert_counts(page, **expected)
                self.assertEqual(page['total'], count)
                self.assertEqual({r['body'] for r in page['items']},
                                 {body for body, key in QUESTIONS.items() if key == topic})
                self.assertEqual({r['topic'] for r in page['items']}, {topic})

    def test_manual_change_keeps_comment_and_is_reversible(self):
        self.add(CURRENT, PIN, WOOD)
        self.add(NOTE, PIN)
        self.d.call('save', dict(self.d.detail(1), draft='仅用于测试的草稿'))
        original = self.d.get(1)
        before = self.d.detail(1)
        request = dict(before, previousChoice='', topicChoice='product')
        with self.assertRaises(ValueError):
            self.d.call('topic', dict(request, platform='all'))
        after = self.d.call('topic', request)
        self.assertEqual(after['topic'], 'product')
        self.assertEqual(original, self.d.get(1))
        self.assert_counts(self.page(), wood=1, product=1)
        self.assert_counts(self.page(platform='xhs'), tech=1)
        with self.assertRaises(ValueError):
            self.d.call('topic', request)
        with self.assertRaises(ValueError):
            self.d.call('topic', dict(after, previousChoice='product', topicChoice='wrong'))
        self.d.cache = None
        self.assert_counts(self.page(), wood=1, product=1)
        self.d.call('topic', dict(after, previousChoice='product', topicChoice=''))
        self.assert_counts(self.page(), wood=1, tech=1)
        self.assertEqual(original, self.d.get(1))

    def test_confirmed_reply_leaves_pending_list_and_topic_counts(self):
        self.add(CURRENT, WOOD, PIN, WEDGE)
        self.assert_counts(self.page(), wood=1, tech=2)
        self.d.call('reply.record', dict(self.d.detail(2), action='done', operator='测试客服',
                                         confirmed=True, content='模拟已确认的答复'))
        pending = self.page(topic='tech')
        self.assert_counts(pending, wood=1, tech=1)
        self.assertEqual([r['body'] for r in pending['items']], [WEDGE])
        self.assertFalse(self.page(q='A00002')['items'])
        self.assertEqual([r['id'] for r in self.page(lane='done')['items']], [2])

    def test_work_platform_and_search_boundaries(self):
        self.add(CURRENT, WOOD, PIN)
        self.add(OLDER, WOOD, WEDGE)
        self.add(NOTE, WOOD, WEDGE, PIN)
        dy = self.page(topic='tech')
        self.assertEqual([r['id'] for r in dy['items']], [2])
        self.assert_counts(dy, wood=1, tech=1)
        old = next(w['key'] for w in dy['options'] if w['vid'] == OLDER)
        previous = self.page(work=old, topic='tech')
        self.assertEqual([r['id'] for r in previous['items']], [4])
        self.assert_counts(previous, wood=1, tech=1)
        note = self.page(platform='xhs', topic='tech')
        self.assertEqual({r['id'] for r in note['items']}, {6, 7})
        self.assert_counts(note, wood=1, tech=2)
        self.assert_counts(self.page(platform='xhs', work=old))
        self.assert_counts(self.page(platform='all', work='all'), wood=3, tech=4)
        self.assert_counts(self.page(q='“加楔”'))
        search = self.page(work='all', q='“加楔”', topic='wood')
        self.assertFalse(search['items'])
        self.assert_counts(search, tech=1)
        self.assertEqual([r['id'] for r in self.page(work='all', q='“加楔”', topic='tech')['items']], [4])
        self.assert_counts(self.page(), wood=1, tech=1)

    def test_topic_counts_and_export_span_pages_within_the_same_selection(self):
        self.add(CURRENT, *([WOOD]*61), PIN, '这个多少钱？')
        self.add(OLDER, WOOD)
        self.add(NOTE, WOOD)
        first, last = self.page(topic='wood'), self.page(topic='wood', start=60)
        self.assertEqual((first['total'], len(first['items']), len(last['items'])), (61, 60, 1))
        self.assert_counts(last, wood=61, tech=1, buy=1)
        self.assert_counts(self.page(tag='0', topic='wood'), buy=1)
        selection = dict(TODO, topic='wood', start=60)
        with self.d.export(selection).open(encoding='utf-8-sig', newline='') as handle:
            saved = list(csv.DictReader(handle))
        self.assertEqual(len(saved), 61)
        self.assertEqual({r['咨询类别'] for r in saved}, {'木材咨询'})
        self.assertEqual({r['本机编号'] for r in saved}, {'A%05d' % i for i in range(1, 62)})
        self.assertEqual({r['评论内容'] for r in saved}, {WOOD})


if __name__ == '__main__':
    unittest.main(verbosity=2)
