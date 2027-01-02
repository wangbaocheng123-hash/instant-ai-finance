"""Offline checks for the release notifier and confirmed, version-pinned installation."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import core
import update


class DailyUpdateTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.local=self.root/'程序'
        self.local.mkdir()
        (self.local/'BROWSER_VERSION').write_text(core.VER,encoding='utf-8')
        for name in update.PUBLISH_FILES:
            (self.local/name).write_text('# existing component',encoding='utf-8')
        self.cache=self.root/'资料'/'版本检查.json'
        self.head='a'*40
        self.remote='9.0.0'
        self.day='2026-12-31'
        self.desk=self.launch()
        requests=patch.object(update,'get',side_effect=self.fetch)
        self.get=requests.start()
        self.addCleanup(requests.stop)
        clock=patch.object(update,'today',side_effect=lambda:self.day)
        clock.start()
        self.addCleanup(clock.stop)

    def launch(self,demo=False):
        desk=core.Desk(self.root,demo)
        self.addCleanup(desk.conn.close)
        self.addCleanup(desk.web.close)
        return desk

    def fetch(self,url):
        if 'commits?' in url:return json.dumps([dict(sha=self.head)]).encode()
        if url.endswith('/BROWSER_VERSION'):return self.remote.encode()
        file=url.rsplit('/',1)[-1]
        folder='publish' if file in update.PUBLISH_FILES else 'app'
        self.assertIn(self.head+'/',url)
        self.assertTrue(url.endswith(folder+'/'+file))
        return (Path(__file__).resolve().parents[1]/folder/file).read_bytes()

    def wait(self,desk=None):
        desk=desk or self.desk
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            info=desk.call('daily.status',{})
            if not info['pending']:return info
            time.sleep(.01)
        self.fail('daily worker did not finish')

    def check(self,desk=None):
        desk=desk or self.desk
        desk.call('daily.check',{})
        return self.wait(desk)

    def test_one_nonblocking_probe_and_cached_hint(self):
        started,release=threading.Event(),threading.Event()
        def delayed(url):
            started.set()
            if not release.wait(3):raise TimeoutError()
            return self.fetch(url)
        self.get.side_effect=delayed
        self.assertFalse(self.desk.call('daily.status',{})['pending'])
        self.get.assert_not_called()
        try:
            self.assertTrue(self.desk.call('daily.check',{})['pending'])
            self.assertTrue(started.wait(2))
            self.assertTrue(self.desk.call('daily.check',{})['pending'])
            self.assertEqual(self.desk.call('list',{})['all'],0)
            self.assertTrue(self.desk.call('daily.status',{})['pending'])
            self.assertEqual(self.get.call_count,1)
        finally:
            release.set()
        found=self.wait()
        self.assertTrue(found['available'])
        self.assertEqual(found['sha'],self.head)
        self.assertEqual(found,self.check(self.launch()))
        self.assertEqual([c.args[0] for c in self.get.call_args_list],[
            'https://api.github.com/repos/'+update.REPO+'/commits?path='+update.FOLDER+'&sha=main&per_page=1',
            'https://raw.githubusercontent.com/'+update.REPO+'/'+self.head+'/'+update.FOLDER+'BROWSER_VERSION'])
        self.assertEqual(json.loads(self.cache.read_text(encoding='utf-8')),dict(
            date=self.day,local=core.VER,version=self.remote,sha=self.head))
        self.assertEqual((self.local/'BROWSER_VERSION').read_text(),core.VER)
        self.assertFalse((self.root/'备份').exists())

    def test_same_or_older_no_alert_midnight_and_manual_refresh(self):
        self.remote=core.VER
        self.assertFalse(self.check()['available'])
        self.remote='9.0.0'
        self.assertFalse(self.check(self.launch())['available'])
        self.assertEqual(self.get.call_count,2)
        self.assertTrue(self.desk.call('check',{})['available'])
        self.assertTrue(self.check(self.launch())['available'])
        self.assertEqual(self.get.call_count,4)
        self.day='2027-01-01'
        self.remote='0.0.1'
        self.assertFalse(self.check(self.launch())['available'])
        self.assertEqual(self.get.call_count,6)
        self.assertTrue(update.describe(self.head,'1.10.0','1.9.9')['available'])

    def test_bad_cache_and_network_failure_are_silent_and_retry_on_next_open(self):
        self.cache.write_text('{',encoding='utf-8')
        self.get.side_effect=TimeoutError()
        self.assertEqual(self.check(),dict(available=False,pending=False))
        self.assertEqual(self.check(),dict(available=False,pending=False))
        self.assertEqual(self.get.call_count,1)
        with self.assertRaisesRegex(ValueError,'离线'):self.desk.call('check',{})
        self.get.side_effect=self.fetch
        self.assertTrue(self.check(self.launch())['available'])
        self.cache.write_text(json.dumps(dict(date=self.day,local=core.VER,version='99.99.99',
                                              sha='../../other')),encoding='utf-8')
        self.assertEqual(self.check(self.launch())['sha'],self.head)
        self.assertEqual(self.get.call_count,6)
        with patch.object(core,'VER',self.remote):
            self.assertFalse(self.check(self.launch())['available'])
        self.assertEqual(self.get.call_count,8)

    def test_invalid_response_never_installs_or_caches(self):
        self.head='invalid/head'
        self.assertFalse(self.check()['available'])
        self.assertEqual(self.get.call_count,1)
        self.head='b'*40
        self.remote='1.2.3<script>'
        self.assertFalse(self.check(self.launch())['available'])
        self.assertFalse(self.cache.exists())
        self.assertFalse((self.root/'备份').exists())

    def test_manual_result_supersedes_in_flight_probe(self):
        started,release=threading.Event(),threading.Event()
        threads=[]
        def delayed(url):
            if url.endswith('/BROWSER_VERSION') and threading.current_thread()!=threading.main_thread():
                threads.append(threading.current_thread())
                started.set()
                if not release.wait(3):raise TimeoutError()
                return b'9.0.1'
            return self.fetch(url)
        self.get.side_effect=delayed
        self.desk.call('daily.check',{})
        try:
            self.assertTrue(started.wait(2))
            self.remote=core.VER
            self.assertFalse(self.desk.call('check',{})['available'])
        finally:
            release.set()
        threads[0].join(3)
        self.assertFalse(threads[0].is_alive())
        self.assertFalse(self.wait()['available'])
        self.assertFalse(self.check(self.launch())['available'])

    def test_no_updates_in_demo_or_during_capture(self):
        sample=self.launch(True)
        self.assertEqual(self.check(sample),dict(pending=False,available=False))
        with self.assertRaisesRegex(ValueError,'示例'):sample.call('upgrade',dict(sha=self.head))
        with patch.object(self.desk.web,'busy',return_value=True):
            with self.assertRaisesRegex(ValueError,'浏览器任务'):
                self.desk.call('upgrade',dict(sha=self.head))
        self.get.assert_not_called()

    def test_confirmed_sha_only_backup_and_no_second_install(self):
        self.desk.ingest([dict(body='模拟问题')],{})
        found=self.check()
        self.head='b'*40
        with self.assertRaisesRegex(ValueError,'版本有变化'):self.desk.call('upgrade',found)
        self.assertFalse((self.root/'备份').exists())
        info=self.desk.call('check',{})
        self.assertIn('重新打开',self.desk.call('upgrade',dict(sha=info['sha'])))
        self.assertEqual((self.local/'BROWSER_VERSION').read_text(),self.remote)
        self.assertEqual({p.name for p in self.local.iterdir()},set(update.FILES))
        old=next((self.root/'备份').glob('程序-*'))
        self.assertEqual((old/'BROWSER_VERSION').read_text(),core.VER)
        with zipfile.ZipFile(next((self.root/'备份').glob('*.zip'))) as z:
            self.assertIsNone(z.testzip())
            self.assertIn('资料/阿木客服.sqlite3',z.namelist())
        self.assertEqual(self.desk.get(1)['body'],'模拟问题')
        self.get.reset_mock()
        self.assertEqual(self.check(),dict(pending=False,available=False))
        self.assertIn('重启',self.desk.call('check',{})['message'])
        with self.assertRaisesRegex(ValueError,'重启'):self.desk.call('upgrade',info)
        self.get.assert_not_called()

    def test_repair_incomplete_legacy_update_at_same_version(self):
        self.remote=core.VER
        (self.local/'publish_bridge.py').write_text('# legacy',encoding='utf8')
        info=self.check()
        self.assertIn('补全',info['message'])
        self.assertIn('重新打开',self.desk.call('upgrade',info))
        self.assertTrue(update.bundled(self.local))
        html=(self.local/'index.html').read_text(encoding='utf8')
        self.assertIn('publisher.syncRegion()',html)
        self.assertNotIn('视频发布暂未开放',html)
        self.assertFalse(self.check(self.launch())['available'])

    def test_missing_publishing_component_keeps_old_program(self):
        info=self.check()
        self.get.side_effect=lambda url:b'' if url.endswith('publish.js') else self.fetch(url)
        with self.assertRaisesRegex(ValueError,'未完成'):self.desk.call('upgrade',info)
        self.assertEqual((self.local/'publish.js').read_text(encoding='utf8'),'# existing component')
        self.assertFalse(list(self.root.glob('新版-*')))

    def test_download_and_swap_failures_leave_old_program(self):
        info=self.check()
        def interrupted(url):
            if url.endswith('/core.py'):raise OSError('network')
            return self.fetch(url)
        self.get.side_effect=interrupted
        with self.assertRaisesRegex(ValueError,'未完成'):self.desk.call('upgrade',info)
        self.assertFalse((self.root/'备份').exists())
        self.get.side_effect=self.fetch
        rename=Path.rename
        def fail_swap(path,target):
            if path.name.startswith('新版-'):raise OSError('test swap')
            return rename(path,target)
        with patch.object(Path,'rename',fail_swap):
            with self.assertRaisesRegex(ValueError,'未完成'):self.desk.call('upgrade',info)
        self.assertEqual((self.local/'BROWSER_VERSION').read_text(),core.VER)
        self.assertEqual(list(self.root.glob('新版-*')),[])
        self.assertTrue(self.wait()['available'])


if __name__=='__main__':unittest.main()
