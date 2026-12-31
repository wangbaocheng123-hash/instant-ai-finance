"""Background version discovery. Only an explicit upgrade may replace app files."""
import json, shutil, threading, urllib.request, urllib.parse, re
from datetime import datetime
REPO='wangbaocheng123-hash/instant-ai-finance'
FOLDER=urllib.parse.quote('阿木客服/app/')
FILES=('BROWSER_VERSION','browser.py','scan.js','worker.js','launch.js','VERSION','index.html','core.py','intent.py','formats.py','connect.py','update.py','ocr.ps1')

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
    if automatic:return daily.status(op=='daily.check')
    if daily.restart:
        if op=='check':return dict(available=False,message='已更新，请重启。')
        raise ValueError('已更新，请重启。')
    info=probe(core.VER)
    daily.record(today(),info)
    if op=='check':return info
    if op!='upgrade' or not info['available'] or p.get('sha')!=info['sha']:
        raise ValueError('版本有变化，请重新检查。')
    url=source(info['sha'])
    current=desk.root/'程序'
    tag=datetime.now().strftime('%Y%m%d%H%M%S%f')
    stage=desk.root/('新版-'+tag)
    if (current/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=core.VER:raise ValueError('已更新，请重启。')
    try:stage.mkdir()
    except OSError:raise ValueError('无法创建新版程序目录，请检查磁盘空间和目录权限。') from None
    try:
        for file in FILES:
            buf=get(url+file)
            if file.endswith('.py'):compile(buf,file,'exec')
            (stage/file).write_bytes(buf)
        if (stage/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=info['version']:raise ValueError()
        desk.backup()
        older=desk.root/'备份'/('程序-'+tag)
        current.rename(older)
        try:stage.rename(current)
        except Exception:
            older.rename(current);raise
    except Exception:
        shutil.rmtree(stage,ignore_errors=True)
        raise ValueError('程序更新未完成，请检查网络和目录权限。') from None
    daily.restart=True
    return '更新已就绪，请关闭并重新打开阿木客服。'
