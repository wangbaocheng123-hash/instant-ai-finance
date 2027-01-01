"""Region navigation and local-only platform workflows, using synthetic data."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import browser
from core import Desk, digest
from formats import import_scope, platform_of, safeurl

CN={'dy':'抖音','xhs':'小红书','wxv':'视频号','bili':'哔哩哔哩','weibo':'微博',
    'baijia':'百家号','penguin':'企鹅号','wechat':'微信公众号','sohu':'搜狐视频','toutiao':'今日头条'}
GLOBAL={'tiktok':'TikTok','youtube':'YouTube','facebook':'Facebook','instagram':'Instagram'}
WEB={'dy','xhs','wxv','bili'}


class PlatformCatalogTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d=Desk(Path(temp.name))
        self.addCleanup(self.d.conn.close)
        self.addCleanup(self.d.web.close)

    def page(self,platform):
        return self.d.call('list',dict(platform=platform,work='all'))

    def load(self,text,**config):
        self.d.call('preview',dict(text=text,**config))
        return self.d.call('import',{})

    def test_catalog_and_local_folders(self):
        expected=[dict(id=k,label=v,region=region,browser=k in WEB)
                  for region,labels in [('cn',CN),('global',GLOBAL)] for k,v in labels.items()]
        folder=self.d.local/'知识库/木工知识库/作品知识'
        for platform,label in (CN|GLOBAL).items():
            page=self.page(platform)
            self.assertEqual(page['platforms'],expected)
            self.assertEqual({s['id'] for s in page['sites']},WEB)
            self.assertEqual((page['platform'],page['all'],page['options']),(platform,0,[]))
            self.assertTrue((folder/label).is_dir())
        self.assertFalse(self.d.web.jobs)

    def test_browser_scope_still_four_sites(self):
        addon,_=browser.prepare(self.d)
        manifest=json.loads((addon/'manifest.json').read_text(encoding='utf8'))
        self.assertEqual(set(manifest['host_permissions']),{
            'https://www.douyin.com/*','https://www.xiaohongshu.com/*','http://127.0.0.1/*'})
        self.assertEqual(set(manifest['optional_host_permissions']),{
            'https://channels.weixin.qq.com/*','https://www.bilibili.com/*','https://creator.xiaohongshu.com/*'})
        for k in (CN|GLOBAL).keys()-WEB:
            with self.assertRaises(ValueError):browser.selected_sites(['dy',k])
        self.assertEqual(safeurl('https://www.youtube.com/watch?v=fixture'),'')

    def test_mixed_csv_same_identifiers_export_and_reimport(self):
        csv_text='平台,所属账号,作品编号,评论ID,用户标识,评论内容\n'+'\n'.join(
            label+',同一账号,12,q,user,这是什么木材？' for label in (CN|GLOBAL).values())
        first=self.load(csv_text,platform='auto')
        self.assertEqual((first['added'],first['site'],first['work']),(14,'all','all'))
        self.assertEqual(self.load(csv_text)['duplicate'],14)
        self.assertEqual(self.page('all')['all'],14)
        self.assertEqual(self.page('other')['all'],0)
        scopes=set()
        for k,label in (CN|GLOBAL).items():
            page=self.page(k)
            self.assertEqual(page['total'],1)
            work,=page['options']
            self.assertEqual(work['vid'],k+':12')
            self.assertTrue(work['scope'])
            scopes.add(work['scope'])
            fp=self.d.export(dict(platform=k))
            with fp.open(encoding='utf-8-sig',newline='') as f:
                row,=csv.DictReader(f)
            self.assertEqual((row['平台'],row['视频ID']),(label,k+':12'))
            self.assertEqual(self.load(fp.read_text(encoding='utf-8-sig'))['duplicate'],1)
        self.assertEqual(len(scopes),14)

    def test_aliases_and_conflicts(self):
        for label in ['TK','tk','tK','tiktok','TIKTOK','TikTok']:
            self.assertEqual(platform_of(dict(platform=label)),'tiktok')
            self.assertEqual(import_scope(dict(platform=label,vid='12'),dict(platform='tiktok')),('tiktok:12',''))
        for row,config in [(dict(platform='TK'),dict(platform='dy')),
                           (dict(vid='wechat:12'),dict(platform='wxv')),
                           (dict(url='https://www.douyin.com/video/12345678'),dict(platform='TK')),
                           (dict(platform='YouTube'),dict(item='facebook:12')),
                           (dict(url='https://example.org/work'),dict(platform='Instagram'))]:
            with self.assertRaises(ValueError):import_scope(row,config)
        with self.assertRaises(ValueError):
            self.load('平台,评论内容\n微博,甲\n公众号,乙',platform='weibo')
        self.assertIsNone(self.d.preview)
        self.assertEqual(self.page('all')['total'],0)

    def test_manual_selection_and_knowledge_stay_in_platform(self):
        text='评论ID,评论内容\nq,这是什么木材？'
        for k in ('wechat','wxv','tiktok','dy'):
            result=self.load(text,platform=k,item='42',account='同一账号')
            self.assertEqual(result['site'],k)
            self.assertEqual(result['work'],self.page(k)['items'][0]['work'])
        entry=self.d.detail(1)
        self.d.call('kb.put',dict(scope=entry['scope'],title='用材',category='木材知识',
            questions='这是什么木材？',answer='测试用料',enabled=True))
        self.assertEqual(self.d.detail(1)['kb'],'match')
        for k in ('wxv','tiktok','dy'):
            self.assertFalse(self.d.call('kb.list',dict(platform=k))['entries'])
            self.assertEqual(self.page(k)['knowledgeCount'],0)
            with self.assertRaises(ValueError):
                self.d.call('save',dict(entry,platform=k,draft='错平台'))
        self.assertEqual(self.d.detail(1)['draft'],'')
        self.assertEqual(self.page('wechat')['knowledgeCount'],1)

    def test_local_titles_do_not_bind_knowledge_or_reassign_unknowns(self):
        for k in ('weibo','youtube'):
            self.load('木友：价格多少？',platform=k,title='同名')
            work,=self.page(k)['options']
            self.assertEqual((work['scope'],work['vid']),('',k+':~同名'))
        self.load('木友：价格多少？',platform='auto',title='同名')
        self.assertEqual(self.page('other')['all'],1)
        self.assertEqual(self.page('all')['all'],3)

    def test_legacy_unclassified_number_matching_a_new_prefix(self):
        text='评论ID,评论内容\nq,这是什么木材？'
        old=dict(account='测试账号',item='weibo:12',platform='other')
        new=dict(account='测试账号',item='12',platform='weibo')
        self.assertEqual(self.load(text,**old)['site'],'other')
        before=self.d.detail(1)
        self.assertEqual(before['scope'],digest(['测试账号','weibo:12']))
        self.d.call('kb.put',dict(scope=before['scope'],title='旧知识',category='木材知识',
            questions='这是什么木材？',answer='旧答案',enabled=True))
        self.assertEqual(self.load(text,**new)['added'],1)
        self.assertEqual(self.d.detail(1)['signature'],before['signature'])
        self.assertEqual(self.d.detail(1)['kb'],'match')
        self.assertNotEqual(self.d.detail(2)['kb'],'match')
        for cfg in (old,new):
            page=self.page(cfg['platform'])
            self.assertEqual(page['total'],1)
            self.assertEqual(self.load(text,**cfg)['duplicate'],1)
            fp=self.d.export(dict(platform=cfg['platform']))
            self.assertEqual(self.load(fp.read_text(encoding='utf-8-sig'))['duplicate'],1)


if __name__=='__main__':unittest.main(verbosity=2)
