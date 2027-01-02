"""Offline comment-list tests. Every desk uses a fresh temporary database."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import Desk


def question(cid, likes=0):
    return dict(cid=cid, uid='101', name='模拟访客', body='在哪里购买？', likes=likes,
                published='2025-06-01 10:00:00')


def answer(cid, parent):
    return dict(cid=cid, parent=parent, uid='202', name='模拟作者', body='私信',
                published='2025-06-01 11:00:00', mine=True, ownerVerified=True)


class AuthorOrderTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.d = Desk(Path(root.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)

    def add(self, *records, video='bili:av1234', site='哔哩哔哩', account='哔哩哔哩网页'):
        cfg = dict(item=video, title='模拟作品', account=account)
        return self.d.ingest(records, cfg, site+'浏览器')

    def ids(self, **filters):
        page = self.d.listpage(filters)
        ids = [r['id'] for r in page['items']]
        self.assertEqual(page['total'], len(ids))
        self.assertEqual(len(set(ids)), len(ids))
        return ids

    def test_identical_replies_follow_own_root_in_every_sort(self):
        # Replies arrive in a different order. The last one gets UP evidence later.
        reply = answer('web-24', 'web-12')
        result = self.add(question('web-11', 9), question('web-12', 3),
                          question('web-13', 5), question('web-14', 1),
                          answer('web-21', 'web-13'), answer('web-22', 'web-11'),
                          answer('web-23', 'web-14'), dict(reply, mine=False))
        self.assertEqual(result['added'], 8)
        self.assertEqual(self.add(reply)['duplicate'], 1)
        before = self.d.conn.total_changes
        for order in ('score', 'time', 'likes'):
            with self.subTest(order=order):
                roots = [1, 3, 2, 4] if order == 'likes' else [4, 3, 2, 1]
                child = {1: 6, 2: 8, 3: 5, 4: 7}
                expected = [i for root in roots for i in (root, child[root])]
                self.assertEqual(self.ids(platform='bili', order=order), expected)
        for filters in (dict(tag='8'), dict(q='“私信”'), dict(state='作者回复')):
            self.assertEqual(self.ids(**filters), [8, 7, 6, 5])
        self.assertEqual(self.ids(lane='verify'), [4, 3, 2, 1])
        self.assertEqual(self.ids(lane='done'), [])
        self.assertEqual(self.d.conn.total_changes, before)

    def test_same_comment_ids_in_different_scopes(self):
        for n, scope in enumerate(({}, dict(video='bili:av5678'), dict(account='另一个账号'),
                                   dict(video='dy:12345678', site='抖音'))):
            self.add(question('501', 10+n), answer('502', '501'), **scope)
        self.assertEqual(self.ids(platform='all', order='likes'), [7, 8, 5, 6, 3, 4, 1, 2])

    def test_ambiguous_parent_id_stays_unpaired(self):
        # Official and browser records have distinct signatures even with the same ID.
        cfg = dict(item='dy:12345678', account='模拟账号')
        self.d.ingest([question('11', 10)], cfg, official=True)
        self.d.ingest([question('11', 8), question('12', 6), answer('21', '11')],
                      cfg, '抖音浏览器')
        self.assertEqual(self.ids(order='likes'), [1, 2, 3, 4])

    def test_no_guess_from_same_name_body_or_missing_parent(self):
        self.add(question('11', 10), question('12', 8),
                 dict(answer('21', '11'), mine=False, uid='303', likes=4),
                 dict(answer('22', '99'), likes=7), dict(answer('23', ''), likes=6),
                 answer('24', '12'))
        self.assertEqual(self.ids(order='likes'), [1, 2, 6, 4, 5, 3])
        self.assertEqual(self.ids(tag='8', order='likes'), [4, 5, 6])

    def test_page_break_before_full_conversation_and_back(self):
        self.add(*(question(str(n), 100-n) for n in range(61)),
                 answer('reply1', '59'), answer('reply2', '59'))
        first = self.d.listpage(dict(order='likes'))
        self.assertEqual((len(first['items']), first['nextStart'], first['prevStart']), (59, 59, None))
        last = self.d.listpage(dict(order='likes', start=first['nextStart']))
        self.assertEqual((last['start'], last['prevStart'], last['nextStart']), (59, 0, None))
        self.assertEqual([r['id'] for r in last['items']], [60, 63, 62, 61])
        self.assertEqual([r.get('threadRoot') for r in last['items']], [None, 60, 60, None])
        self.assertEqual(sorted(r['id'] for r in first['items']+last['items']), list(range(1, 64)))
        self.assertEqual(first['items'], self.d.listpage(dict(order='likes', start=last['prevStart']))['items'])
        self.assertFalse(any('threadRoot' in r for r in self.d.listpage(dict(tag='8'))['items']))

    def test_title_only_and_ambiguous_after_search_do_not_link(self):
        self.add(question('11'), answer('21', '11'), video='bili:~模拟作品')
        self.assertEqual(self.ids(order='time'), [2, 1])
        cfg = dict(item='dy:12345678', account='模拟账号')
        self.d.ingest([dict(question('9'), name='甲')], cfg, official=True)
        self.d.ingest([dict(question('9'), name='乙'), dict(answer('10', '9'), name='乙')],
                      cfg, '抖音浏览器')
        self.assertEqual(self.ids(q='“乙”', order='time'), [5, 4])


if __name__ == '__main__':
    unittest.main()
