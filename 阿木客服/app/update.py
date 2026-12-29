"""Manual, versioned app-only updates. Never send local files or read adjacent projects."""
import json, shutil, urllib.request, urllib.parse, re
from datetime import datetime
from pathlib import Path
REPO='wangbaocheng123-hash/instant-ai-finance'
FOLDER=urllib.parse.quote('阿木客服/app/')
FILES=('BROWSER_VERSION','browser.py','scan.js','worker.js','launch.js','VERSION','index.html','core.py','intent.py','formats.py','connect.py','update.py','ocr.ps1')
def get(url):
    req=urllib.request.Request(url,headers={'User-Agent':'Amu-Desk-Version-Check'})
    with urllib.request.urlopen(req,timeout=12) as response:
        out=response.read(2_000_001)
        if len(out)>2_000_000:raise ValueError('文件异常。')
        return out
def update(desk,op,p):
    import core
    if desk.demo:raise ValueError('请退出示例后操作。')
    try:
        head=json.loads(get('https://api.github.com/repos/'+REPO+'/commits?path='+FOLDER+'&sha=main&per_page=1'))[0]['sha']
        if not re.fullmatch('[0-9a-f]{40}',head):raise KeyError()
        url='https://raw.githubusercontent.com/'+REPO+'/'+head+'/'+FOLDER
        version=get(url+'BROWSER_VERSION').decode('utf-8-sig').strip()
        if not re.fullmatch(r'\d+\.\d+\.\d+',version):raise KeyError()
        newer=tuple(map(int,version.split('.')))>tuple(map(int,core.VER.split('.')))
    except Exception:raise ValueError('暂时无法核对 GitHub 版本。本机仍可离线使用。') from None
    if op=='check':return dict(sha=head,available=newer,version=version,message='可更新至 v'+version+'，更新前将备份程序和资料。' if newer else '当前已是最新版本。')
    if not newer or p.get('sha')!=head:raise ValueError('版本有变化，请重新检查。')
    current=desk.root/'程序'
    tag=datetime.now().strftime('%Y%m%d%H%M%S%f')
    stage=desk.root/('新版-'+tag)
    if (current/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=core.VER:raise ValueError('已更新，请重启。')
    try:
        stage.mkdir()
        for file in FILES:
            buf=get(url+file)
            if file.endswith('.py'):compile(buf,file,'exec')
            (stage/file).write_bytes(buf)
        if (stage/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()!=version:raise ValueError()
        desk.backup()
        older=desk.root/'备份'/('程序-'+tag)
        current.rename(older)
        try:stage.rename(current)
        except Exception:
            older.rename(current);raise
    except Exception:raise ValueError('程序更新未完成，请检查网络和目录权限。') from None
    return '更新已就绪，请关闭并重新打开阿木客服。'
