"""Local knowledge folders and portable archives, using temporary data only."""
import sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import Desk, KB_CATEGORIES, TOPIC_LABELS


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.library=self.root/'资料/知识库'

    def desk(self,root,demo=False):
        d=Desk(root,demo)
        self.addCleanup(d.conn.close)
        self.addCleanup(d.web.close)
        return d

    def test_layout_and_reopen(self):
        self.desk(self.root)
        wood=self.library/'木工知识库'
        for base,names in [(wood,KB_CATEGORIES),(wood/'评论回复',TOPIC_LABELS.values()),
                           (wood/'作品知识',['抖音','小红书','视频号','哔哩哔哩']),(self.library,['待整理'])]:
            for name in names:self.assertTrue((base/name).is_dir(),base/name)
        for name in ['存放说明.txt','知识条目模板.txt']:
            self.assertTrue((self.library/name).read_text(encoding='utf-8-sig').strip())
        template=self.library/'知识条目模板.txt'
        template.write_bytes(b'custom')
        (self.library/'待整理').rmdir()
        self.desk(self.root)
        self.assertEqual(template.read_bytes(),b'custom')
        self.assertTrue((self.library/'待整理').is_dir())

    @patch('os.startfile',create=True)
    def test_open_only_local_library(self,start):
        demo=self.desk(self.root,True)
        with self.assertRaises(ValueError):demo.call('kb.folder',{})
        self.assertFalse(self.library.exists())
        start.assert_not_called()
        self.desk(self.root).call('kb.folder',{'path':'../elsewhere'})
        start.assert_called_once_with(str(self.library))

    @patch('os.startfile',create=True)
    def test_file_collision_preserves_existing_data(self,start):
        self.library.parent.mkdir()
        self.library.write_bytes(b'existing')
        d=self.desk(self.root)
        self.assertEqual(d.listpage({})['total'],0)
        with self.assertRaises(ValueError):d.call('kb.folder',{})
        with self.assertRaises(ValueError):d.backup()
        self.assertEqual(self.library.read_bytes(),b'existing')
        start.assert_not_called()

    def test_backup_and_migration_roundtrip(self):
        d=self.desk(self.root)
        d.call('kb.put',dict(title='测试',category='工具知识',scope='*',questions='如何收纳工具？',
                             answer='模拟答案',enabled=True))
        for folder in ['程序','界面组件','运行库']:(self.root/folder).mkdir()
        for name in ['阿木客服.exe','使用说明.txt','创建桌面快捷方式.cmd']:(self.root/name).touch()
        for name in ['运行锁','版本检查.json','个人配置.txt']:(d.local/name).touch()
        item=Path('资料/知识库/木工知识库/作品知识/抖音/示例作品/榫卯图.png')
        (self.root/item.parent/'预留').mkdir(parents=True)
        (self.root/item).write_bytes(b'\x00\xff\x01')
        for migrate in (False,True):
            dest=self.root/('搬家' if migrate else '恢复')
            with zipfile.ZipFile(d.backup(migrate)) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual('阿木客服.exe' in z.namelist(),migrate)
                z.extractall(dest)
            self.assertTrue((dest/item.parent/'预留').is_dir())
            self.assertEqual((dest/item).read_bytes(),(self.root/item).read_bytes())
            for name in ['运行锁','版本检查.json','个人配置.txt']:
                self.assertFalse((dest/'资料'/name).exists())
            self.assertEqual(self.desk(dest).knowledge()[0]['answer'],'模拟答案')

    def test_external_link_aborts_without_partial_archive(self):
        d=self.desk(self.root)
        outside=self.root/'本机私有'
        outside.mkdir()
        (outside/'模拟配置.txt').touch()
        try:(self.library/'待整理/链接').symlink_to(outside,target_is_directory=True)
        except OSError as e:
            if getattr(e,'winerror',None)==1314:self.skipTest('本机没有创建符号链接的权限')
            raise
        with self.assertRaises(ValueError):d.backup()
        self.assertEqual(list((self.root/'备份').glob('*')),[])


if __name__=='__main__':unittest.main(verbosity=2)
