"""Synthetic imports only; no work pages, accounts, files, or live database."""
import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from formats import import_scope, parse, platform_of, safeurl

DY='https://www.douyin.com/video/123450001'
XHS='https://www.xiaohongshu.com/explore/'+'ab'*12
BILI='https://www.bilibili.com/video/BV1xx411c7mD'
WX='https://channels.weixin.qq.com/web/pages/feed?objectId=12345678912345678'


class PlatformFormatsTests(unittest.TestCase):
    def test_mixed_table(self):
        rows=parse('来源平台,评论内容,作品编号,评论ID\n抖音,甲,123,1\n小红书,乙,123,1\n微信视频号,丙,123,1\nB站,丁,123,1')
        self.assertEqual([import_scope(r,{})[0] for r in rows],
                         ['dy:123','xhs:123','wxv:123','bili:123'])
        self.assertEqual([platform_of(r) for r in rows],['dy','xhs','wxv','bili'])

    def test_manual_numbers(self):
        item='1234567890123456789'
        for platform in ('wxv','bili','xhs','dy'):
            vid,url=import_scope({},dict(platform=platform,item=item))
            self.assertEqual(vid,platform+':'+item)
            self.assertEqual('douyin.com' in url,platform=='dy')
        self.assertEqual(import_scope({},dict(platform='bili',item='BV1xx411c7mD')),
                         ('bili:BV1xx411c7mD',BILI))
        self.assertEqual(import_scope({},dict(platform='wxv',item=item)),('wxv:'+item,''))
        self.assertEqual(import_scope({},dict(platform='wxv',title='同名')),('wxv:~同名',''))
        self.assertEqual(import_scope(dict(vid='xhs:~同名',title='同名'),{}),('xhs:~同名',''))
        self.assertEqual(import_scope({},dict(platform='dy')),('dy:~',''))

    def test_known_and_legacy(self):
        self.assertEqual(platform_of(dict(source='抖音授权',vid='opaque')),'dy')
        self.assertEqual(platform_of(dict(source='小红书浏览器')),'xhs')
        self.assertEqual(platform_of(dict(vid='wxv:1234')),'wxv')
        self.assertEqual(platform_of(dict(vid=XHS)),'xhs')
        self.assertEqual(platform_of(dict(url=BILI)),'bili')
        self.assertEqual(platform_of(dict(vid='12345678912345678')),'other')
        self.assertEqual(import_scope({},{}),('',''))
        self.assertEqual(import_scope(dict(title='旧记录'),{}),('旧记录',''))
        self.assertEqual(import_scope(dict(url=XHS,vid=XHS),{}),(XHS,XHS))
        self.assertEqual(import_scope(dict(vid=XHS+'?xsec_token=sample'),{}),(XHS,XHS))
        self.assertEqual(import_scope(dict(vid='123450001',url=DY),{}),('123450001',DY))
        self.assertEqual(import_scope(dict(url=DY),dict(platform='dy')),('dy:123450001',DY))
        self.assertEqual(import_scope(dict(vid='dy:123450001',url=DY),{}),('dy:123450001',DY))

    def test_links(self):
        for k,link in [('dy',DY),('xhs',XHS),('bili',BILI),('wxv',WX)]:
            raw=link+('&' if '?' in link else '?')+'tracking=fixture#fragment'
            self.assertEqual(safeurl(raw),link)
            vid,url=import_scope(dict(url=raw),dict(platform=k))
            self.assertEqual(url,link)
            self.assertEqual(platform_of(dict(vid=vid)),k)
        self.assertEqual(safeurl('分享 '+DY+'?share=1'),DY)
        self.assertEqual(safeurl('https://m.bilibili.com/video/av12345/'),
                         'https://www.bilibili.com/video/av12345')
        self.assertEqual(safeurl('https://www.douyin.com/user/self?modal_id=123450001'),DY)

    def test_bad_links_and_conflicts(self):
        for raw in ['https://www.bilibili.com.example.org/video/av12','file:///tmp/data',
                    'https://www.bilibili.com@evil.example/video/av123',
                    'https://channels.weixin.qq.com/web/pages/feed?exportId=secret',
                    'https://channels.weixin.qq.com/web/pages/feed?objectId=1&objectId=2',
                    'https://www.douyin.com.evil.example/video/123456',
                    DY+'?modal_id=66666',DY+'/more',XHS+'/bad',BILI+'/bad','https://b23.tv/demo']:
            self.assertEqual(safeurl(raw),'')
            with self.assertRaisesRegex(ValueError,'编号'):import_scope(dict(url=raw),{})
        for row,defaults in [(dict(url=DY),dict(platform='xhs')),
                             (dict(vid='wxv:123'),dict(platform='哔哩哔哩')),
                             (dict(vid='dy:123456789'),dict(url=DY)),
                             (dict(platform='wxv'),dict(platform='bili')),
                             (dict(vid='wxv:123'),dict(item='124')),
                             (dict(platform='未知平台'),{}),
                             (dict(url=BILI),dict(url=WX))]:
            with self.assertRaises(ValueError):import_scope(row,defaults)

    def test_nested_json(self):
        a,b=parse('{"平台":"视频号","作品ID":"2233","comments":[{"cid":"one","text":"问题","replies":[{"cid":"two","text":"补充"}]}]}')
        self.assertEqual(b['parent'],'one')
        for r in (a,b):self.assertEqual(import_scope(r,{}),('wxv:2233',''))
        with self.assertRaises(ValueError):
            parse('{"platform":"bili","text":"问题","cid":"one","replies":[{"text":"补充","platform":"xhs"}]}')


if __name__=='__main__':unittest.main(verbosity=2)
