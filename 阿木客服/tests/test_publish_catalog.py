"""Offline publishing. All files, IDs, accounts and jobs are synthetic."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app'), str(ROOT / 'publish')]
import core
import formats
import mediafiles
import publish_tools
import publishing

SITES = {k: label for group in formats.PLATFORM_GROUPS.values() for k, label in group.items()}
WEB = {'dy', 'xhs', 'wxv', 'bili'}
LOCAL = SITES.keys() - WEB
DY = 'https://www.douyin.com/video/123456789012345'


class PublishCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.desk = SimpleNamespace(conn=self.db, demo=False)
        publishing.init(self.desk)
        guard = patch.object(publish_tools, 'open_page', side_effect=AssertionError('Unexpected network action'))
        self.open_page = guard.start()
        self.addCleanup(guard.stop)

    def api(self, op, **data):
        return publish_tools.call(self.desk, 'publish.' + op, data)

    def prepare(self, *sites, name='示例', account='模拟账号'):
        folder = self.root / name
        folder.mkdir()
        (folder / '成片.mp4').write_bytes(name.encode('utf8'))
        (folder / '封面.jpg').write_bytes(b'cover')
        item = self.api('import', path=str(folder))['works'][0]
        draft = item['draft']
        draft['selected'] = list(sites)
        draft['common']['title'] = name
        for site in sites:
            draft['platforms'][site].update(account=account, body='稿件-' + site)
        revision = self.api('save', id=item['id'], rev=item['rev'], draft=draft)['rev']
        return dict(id=item['id'], rev=revision,
                    targets=[dict(platform=k, video='成片.mp4', cover='封面.jpg') for k in sites])

    def test_all_destinations_and_manual_receipts_match_imported_scopes(self):
        self.assertEqual(mediafiles.PLATFORMS, SITES)
        self.assertEqual(len(SITES), 14)
        request = self.prepare(*SITES)
        result = self.api('create', **request)
        jobs = {job['platform']: job for job in result['jobs']}
        self.assertEqual(set(jobs), set(SITES))
        self.assertEqual(set(result['portals']), WEB)
        self.assertEqual(result['works'][0]['draft']['selected'], list(SITES))
        for k, job in jobs.items():
            self.assertEqual(job['body'], '稿件-' + k)
            if k in WEB:
                continue
            with self.assertRaisesRegex(ValueError, '自行打开'):
                self.api('portal', id=job['id'])
            self.api('state', id=job['id'], state='done', vid='Test_12.0-A')
            with self.assertRaisesRegex(ValueError, '手动查看'):
                self.api('visit', id=job['id'])
        self.open_page.assert_not_called()
        receipts = publishing.published(self.desk)
        self.assertEqual(len(receipts), 10)
        self.assertEqual(len({core.work_key(r) for r in receipts}), 10)
        for receipt in receipts:
            k = receipt['platform']
            vid, url, platform = formats.import_record(dict(vid='Test_12.0-A'), dict(platform=k))
            self.assertEqual((receipt['vid'], receipt['url']), (vid, ''))
            row = dict(title='另一标题', account='模拟账号', vid=vid, url=url, platform=platform)
            self.assertEqual(core.work_key(receipt), core.work_key(row))
        with self.assertRaisesRegex(ValueError, '已有'):
            self.api('create', **request)

    def test_old_draft_added_in_memory_and_old_jobs_kept(self):
        (self.root / '单独的稿件.mp4').write_bytes(b'video')
        (self.root / '单独的稿件.jpg').write_bytes(b'cover')
        item = self.api('import', path=str(self.root), split=True, selected=['dy'])['works'][0]
        draft = item['draft']
        draft['platforms']['dy'].update(account='原账号', title='原稿件', tags=[])
        self.api('save', id=item['id'], rev=item['rev'], draft=draft)
        request = dict(id=item['id'], rev=2, targets=[
            dict(platform='dy', video='单独的稿件.mp4', cover='单独的稿件.jpg')])
        job = self.api('create', **request)['jobs'][0]
        self.api('state', id=job['id'], state='done', url=DY)
        draft['platforms'] = {k: draft['platforms'][k] for k in WEB}
        raw = json.dumps(draft)
        with self.db:
            self.db.execute('UPDATE pub_works SET draft=?', (raw,))
            self.db.execute('DROP INDEX pub_local_receipt')
            self.db.execute('DROP INDEX pub_receipt')
            self.db.execute("CREATE UNIQUE INDEX pub_receipt ON pub_jobs(platform,vid) WHERE state='done'")
        publishing.init(self.desk)
        publishing.init(self.desk)
        result = self.api('load')
        work = result['works'][0]
        old = result['jobs'][0]
        self.assertEqual((old['state'], old['url'], old['account']), ('done', DY, '原账号'))
        self.assertEqual(result['defaults']['dy'], '原账号')
        self.assertEqual((work['rev'], work['draft']['selected']), (2, ['dy']))
        self.assertEqual(work['draft']['platforms']['dy'], draft['platforms']['dy'])
        self.assertEqual(set(work['draft']['platforms']), set(SITES))
        self.assertEqual(work['draft']['platforms']['youtube'],
                         dict(video='单独的稿件.mp4', cover='单独的稿件.jpg', account='', mount=''))
        self.assertEqual(self.db.execute('SELECT draft FROM pub_works').fetchone()[0], raw)
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_guard_numbers_and_keep_existing_public_link_rules(self):
        jobs = self.api('create', **self.prepare('dy', 'youtube'))['jobs']
        ids = {j['platform']: j['id'] for j in jobs}
        for packet in [dict(vid=''), dict(vid='youtube:~仅标题'), dict(vid='weibo:1'),
                       dict(vid='with spaces'), dict(vid='x'*161), dict(vid=DY),
                       dict(vid='12', url=DY)]:
            with self.assertRaises(ValueError):
                self.api('state', id=ids['youtube'], state='done', **packet)
        with self.assertRaises(ValueError):
            self.api('state', id=ids['dy'], state='done', vid='12')
        self.assertFalse(publishing.published(self.desk))
        for job in jobs:
            self.assertEqual(publishing.get_job(self.desk, job['id'])['state'], 'ready')
        self.api('state', id=ids['youtube'], state='done', vid='youtube:12')
        self.api('state', id=ids['dy'], state='done', url=DY)
        again = self.api('create', **self.prepare('dy', 'youtube', name='示例二', account='其他账号'))
        other = {j['platform']: j for j in again['jobs'] if j['state'] == 'ready'}
        self.api('state', id=other['youtube']['id'], state='done', vid='12')
        with self.assertRaisesRegex(ValueError, '链接已登记'):
            self.api('state', id=other['dy']['id'], state='done', url=DY)
        third = self.api('create', **self.prepare('youtube', name='示例三'))['jobs'][0]
        with self.assertRaisesRegex(ValueError, '编号已登记'):
            self.api('state', id=third['id'], state='done', vid='12')
        self.assertEqual(len({core.work_key(r) for r in publishing.published(self.desk)}), 3)

    def test_media_priority_english_names_and_grouped_import(self):
        for name in ('YOUtube_成片.mp4', 'YouTube_封面.jpg', '封面_3x4.png', '成片_竖版.mov', '封面.jpg', '成片.mp4'):
            (self.root / name).write_bytes(b'synthetic')
        work = self.api('import', path=str(self.root))['works'][0]
        for platform, video, cover in (('youtube', 'YOUtube_成片.mp4', 'YouTube_封面.jpg'),
                                      ('instagram', '成片.mp4', '封面.jpg'),
                                      ('dy', '成片_竖版.mov', '封面_3x4.png')):
            self.assertEqual(mediafiles.match(work, platform, 'video'), video)
            self.assertEqual(mediafiles.match(work, platform, 'cover'), cover)
        result = self.api('import', path=str(self.root), split=True, selected=['weibo', 'youtube'])
        self.assertEqual(len(result['imported']), 3)
        for item in result['works']:
            if item['splitFile']:
                self.assertEqual(item['draft']['selected'], ['weibo', 'youtube'])
                self.assertEqual(item['draft']['platforms']['youtube']['video'], item['splitFile'])
                self.assertIn('YouTube_封面.jpg', {f['name'] for f in item['files']})

    def test_no_unknown_target_or_partial_creation(self):
        request = self.prepare('weibo', 'facebook')
        for platform in ('all', 'other', 'global', 'invented', 'weibo'):
            with self.assertRaises(ValueError):
                self.api('create', **dict(request, targets=[request['targets'][0],
                         dict(request['targets'][1], platform=platform)]))
        self.assertFalse(self.api('load')['jobs'])


if __name__ == '__main__':
    unittest.main()
