"""Background version discovery. Only an explicit upgrade may replace app files."""
import json, shutil, threading, urllib.request, urllib.parse, re
from datetime import datetime
from pathlib import Path
REPO='wangbaocheng123-hash/instant-ai-finance'
FOLDER=urllib.parse.quote('阿木客服/app/')
APP_FILES=('BROWSER_VERSION','browser.py','scan.js','worker.js','launch.js','VERSION','index.html','core.py','intent.py','formats.py','connect.py','update.py','ocr.ps1')

PUBLISH_FILES=('mediafiles.py','publishing.py','publish_tools.py','video_info.py','publish.js','publish.css')
FILES=APP_FILES+PUBLISH_FILES

def bundled(folder):
    return not (folder/'publish_bridge.py').exists() and all((folder/n).is_file() for n in PUBLISH_FILES)

def offer_package(info,folder,version):
    # Clients that still have the 13-file updater only receive the base template
    # on their first upgrade. Allow a confirmed repair at the same release.
    if info.get('version')==version and not bundled(folder):
        return dict(info,available=True,message='请补全本版本的视频发布组件，更新后重启即可使用全部平台。')
    return info

def get(url):
    req=urllib.request.Request(url,headers={'User-Agent':'Amu-Desk-Version-Check'})
    with urllib.request.urlopen(req,timeout=12) as response:
        out=response.read(2_000_001)
        if len(out)>2_000_000:raise ValueError('文件异常。')
        return out

def source(head):
    return 'https://raw.githubusercontent.com/'+REPO+'/'+head+'/'+FOLDER

def describe(head,version,local):
    if not re.fullmatch('[0-9a-f]{40}',head) or not re.fullmatch(r'[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}',version):
        raise ValueError('版本格式错误。')
    newer=tuple(map(int,version.split('.')))>tuple(map(int,local.split('.')))
    return dict(sha=head,available=newer,version=version,
                message='可更新至 v'+version+'，更新前将备份程序和资料。' if newer else '当前已是最新版本。')

def probe(local):
    # Neither request contains an installation ID, account, local version or local path.
    try:
        head=json.loads(get('https://api.github.com/repos/'+REPO+'/commits?path='+FOLDER+'&sha=main&per_page=1'))[0]['sha']
        if not re.fullmatch('[0-9a-f]{40}',head):raise KeyError()
        version=get(source(head)+'BROWSER_VERSION').decode('utf-8-sig').strip()
        return describe(head,version,local)
    except Exception:raise ValueError('暂时无法核对 GitHub 版本。本机仍可离线使用。') from None

def today():
    return datetime.now().date().isoformat()

class DailyCheck:
    """One process per portable installation. The worker has no reference to Desk or SQLite."""
    def __init__(self,path,local):
        self.path=path
        self.local=local
        self.lock=threading.Lock()
        self.day=self.ticket=self.result=None
        self.restart=False

    def cached(self,day):
        try:
            if self.path.stat().st_size>1024:return None
            data=json.loads(self.path.read_text(encoding='utf-8'))
            if data['date']==day and data['local']==self.local:
                return describe(data['sha'],data['version'],self.local)
        except (OSError,KeyError,TypeError,ValueError):
            pass

    def record(self,day,info,ticket=None):
        with self.lock:
            # A manual check or installation may have superseded the worker.
            if ticket is not None and ticket is not self.ticket:return
            self.day,self.ticket,self.result=day,None,info
            if not info:return  # A later launch may retry after an outage.
            data=dict(date=day,local=self.local,version=info['version'],sha=info['sha'])
            tmp=self.path.with_suffix('.tmp')
            try:
                tmp.write_text(json.dumps(data),encoding='utf-8')
                tmp.replace(self.path)
            except OSError:
                pass  # A cache write failure must not prevent use of a valid result.

    def run(self,day,ticket):
        try:info=probe(self.local)
        except ValueError:info=None
        self.record(day,info,ticket)

    def status(self,start):
        with self.lock:
            if self.restart:return dict(pending=False,available=False)
            day=today()
            if start and self.day!=day:
                self.day,self.result,self.ticket=day,self.cached(day),None
                if self.result is None:
                    self.ticket=object()
                    try:threading.Thread(target=self.run,args=(day,self.ticket),daemon=True).start()
                    except RuntimeError:self.ticket=None
            return dict(self.result or {'available':False},pending=self.ticket is not None)

def update(desk,op,p):
    import core
    automatic=op in ('daily.check','daily.status')
    if desk.demo:
        if automatic:return dict(pending=False,available=False)
        raise ValueError('请退出示例后操作。')
    if not hasattr(desk,'version_check'):
        desk.version_check=DailyCheck(desk.local/'版本检查.json',core.VER)
    daily=desk.version_check
    current=desk.root/'程序'
    if automatic:return offer_package(daily.status(op=='daily.check'),current,core.VER)
    if daily.restart:
        if op=='check':return dict(available=False,message='已更新，请重启。')
        raise ValueError('已更新，请重启。')
    info=offer_package(probe(core.VER),current,core.VER)
    daily.record(today(),info)
    if op=='check':return info
    if op!='upgrade' or not info['available'] or p.get('sha')!=info['sha']:
        raise ValueError('版本有变化，请重新检查。')
    url=source(info['sha'])
    tag=datetime.now().strftime('%Y%m%d%H%M%S%f')
    stage=desk.root/('新版-'+tag)
    if (current/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=core.VER:raise ValueError('已更新，请重启。')
    try:stage.mkdir()
    except OSError:raise ValueError('无法创建新版程序目录，请检查磁盘空间和目录权限。') from None
    try:
        # Fetch both parts from the exact same commit, never from a moving branch.
        extra_url=url.removesuffix(FOLDER)+urllib.parse.quote('阿木客服/publish/')
        original={}
        for file in FILES:
            buf=get((url if file in APP_FILES else extra_url)+file)
            if not buf:raise ValueError()
            if file.endswith('.py'):compile(buf,file,'exec')
            original[file]=buf
            (stage/file).write_bytes(buf)
        if (stage/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=info['version']:raise ValueError()
        desk.backup()
        older=desk.root/'备份'/('程序-'+tag)
        # A legacy 0.9.0 installer splices its own local overlay above backup.
        # Rebuild only in the new, disposable directory from the pinned sources.
        if (stage/'publish_bridge.py').is_file():
            (stage/'publish_bridge.py').unlink()
            for file,buf in original.items():(stage/file).write_bytes(buf)
        assemble(stage)
        current.rename(older)
        try:stage.rename(current)
        except Exception:
            older.rename(current);raise
    except Exception:
        shutil.rmtree(stage,ignore_errors=True)
        raise ValueError('程序更新未完成，请检查网络和目录权限。') from None
    daily.restart=True
    return '更新已就绪，请关闭并重新打开阿木客服。'


def replace_one(source, old, new):
    if source.count(old)!=1:
        raise ValueError('新版工作台结构已变，无法安全合并视频发布功能。')
    return source.replace(old,new,1)

def assemble(stage):
    def read(name):return (stage/name).read_text(encoding='utf-8-sig')
    html,core=read('index.html'),read('core.py')
    if not all((stage/n).is_file() and (stage/n).stat().st_size for n in PUBLISH_FILES):
        raise ValueError('视频发布组件不完整。')
    for name in PUBLISH_FILES:
        if name.endswith('.py'):compile(read(name),name,'exec')
    html=replace_one(html,'section=next;expanded=inComments()',"section=next;expanded=inComments()\n if(next==='publish')publisher.syncRegion()")
    js,css=read('publish.js'),read('publish.css')
    header='''<header id="publishHead"><h1>视频发布</h1>
 <button class="pnav" data-pub="nav" data-key="edit">新建发布</button>
 <button class="pnav" data-pub="nav" data-key="library">素材库</button>
 <button class="pnav" data-pub="nav" id="pJobTab" data-key="jobs">任务记录</button>
 <div class="fill"></div><button class="link" data-pub="guide">存放说明</button>
 <button data-pub="import" class="primary" data-ico="folder">导入作品</button></header>'''
    html=replace_one(html,'<header id="publishHead"><h1>视频发布</h1></header>',header)
    old='<section id="publishPane" aria-label="视频发布"><div><span data-ico="film"></span><h2>视频发布暂未开放</h2><p id="publishScope"></p></div></section>'
    html=replace_one(html,old,'<section id="publishPane" aria-label="视频发布"></section>')
    lines=html.splitlines()
    html='\n'.join(line for line in lines if not line.startswith(('#publishPane','#publishScope')) and not '$(\'publishScope\')' in line)+'\n'
    html=replace_one(html,'</style>',css+'\n</style>')
    html=replace_one(html,'async function flush(){',js+'\nasync function flush(){\n if(section==="publish")await publisher.flush()')
    html=replace_one(html,'if(inBook())await loadBook(false,n)',"if(inBook())await loadBook(false,n)\n  if(section==='publish')await publisher.enter()")
    html=replace_one(html,"await flush();showComments();library=null;await call('demo',","await flush();publisher.reset();showComments();library=null;await call('demo',")
    core=replace_one(core,'import connect, browser, secrets','import connect, browser, secrets\nimport publishing, publish_tools')
    core=replace_one(core,'        self.books=None\n        self.preview=None','        publishing.init(self)\n        self.books=None\n        self.preview=None')
    core=replace_one(core,'    def call(self,op,p):\n',"    def call(self,op,p):\n        if op.startswith('publish.'):return publish_tools.call(self,op,p)\n")
    core=replace_one(core,"        current=next(iter(options),'')",'''        # A registered URL can exist before its first comment. Keep browser-source keys
        # when a read already indexed this exact public item. Do not infer from titles.
        for receipt in publishing.published(self):
            site,vid=receipt['platform'],receipt['vid']
            if platform not in ('all',site):continue
            existing=group_key(site,PLATFORMS[site]+'网页',vid)
            key=group_key(site,receipt['account'],vid)
            if site in browser.WEB_SITES and existing in options:
                options[existing]['url']=receipt['url']
            elif key not in options:
                options[key]=dict(receipt,key=key,scope=work_key(receipt))
            elif receipt['url']:
                options[key]['url']=receipt['url']
        current=next(iter(options),'')''')
    core=replace_one(core,'        return result\n\n    def edit_entry(self,p):','''        for receipt in publishing.published(self):
            key=work_key(receipt)
            if key and key not in result:
                result[key]=dict(key=key,title=receipt['title'],vid=receipt['vid'],account=receipt['account'])
        return result

    def edit_entry(self,p):''')
    compile(core,'core.py','exec')
    (stage/'index.html').write_bytes(html.encode('utf-8'))
    (stage/'core.py').write_bytes(core.encode('utf-8'))


if __name__=='__main__':
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!='--package':
        raise SystemExit('仅用于构建新程序目录。')
    folder=Path(__file__).resolve().parent
    for name in PUBLISH_FILES:
        shutil.copyfile(Path(sys.argv[2])/name,folder/name)
    assemble(folder)
