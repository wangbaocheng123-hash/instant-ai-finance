"""Only operator-initiated local actions. No automatic submission or platform credentials."""
from pathlib import Path
import json
import os
import stat
import subprocess

import browser
import mediafiles
import publishing
import video_info
from publishing import PORTALS

def open_page(url, engine):
    if engine in ('chrome', 'edge'):
        subprocess.Popen([browser.executable(engine), url])
    elif engine in ('', 'default', None):
        os.startfile(url)
    else:
        raise ValueError('请选择默认浏览器、Chrome 或 Edge。')

def job_media(desk, key, kind):
    job = publishing.get_job(desk, key)
    if kind not in ('video','cover'):
        raise ValueError('请选择成片或封面。')
    if kind == 'cover' and job['platform'] == 'dy' and not job['cover']:
        raise ValueError('这条任务没有单独的封面文件，请在抖音后台核对封面。')
    return mediafiles.verify(job, job[kind], kind)

def browse(path):
    """Return one local level to the existing import dialog. Never wait on a modal OS window."""
    if path == '':
        if os.name == 'nt':
            from ctypes import windll
            mask = windll.kernel32.GetLogicalDrives()
            drives = [chr(65+i)+':\\' for i in range(26) if mask & (1<<i)]
            drives = [d for d in drives if windll.kernel32.GetDriveTypeW(d) in (2,3,6)]
        else:
            drives = ['/']
        return dict(path='', parent='', folders=drives, videos=0)
    folder = mediafiles._directory(path)
    dirs, videos = [], 0
    for entry in mediafiles._entries(folder):
        try:
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                attrs = getattr(entry.stat(follow_symlinks=False),'st_file_attributes',0)
                if attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    continue
                dirs.append(entry.name)
            elif Path(entry.name).suffix.lower() in mediafiles.EXTENSIONS['video']:
                videos += 1
        except OSError:
            continue
    return dict(path=str(folder),parent=str(folder.parent) if folder.parent!=folder else '',
                folders=sorted(dirs,key=str.casefold),videos=videos)

def probe(path):
    """Read only top-level names before the operator picks a folder layout."""
    root = mediafiles._directory(path)
    videos, covers, sizes, manifest, subdirs = [], [], {}, False, False
    for entry in mediafiles._entries(root):
        if entry.is_dir(follow_symlinks=False):
            subdirs = True
            continue
        suffix = Path(entry.name).suffix.lower()
        if suffix in mediafiles.EXTENSIONS['video']:
            videos.append(entry.name)
            sizes[entry.name] = entry.stat(follow_symlinks=False).st_size
        elif suffix in mediafiles.EXTENSIONS['cover']:
            covers.append(entry.name)
        elif entry.name.casefold() == '发布资料.json':
            manifest = True
    return dict(videos=sorted(videos,key=str.casefold),covers=sorted(covers,key=str.casefold),
                sizes=sizes,manifest=manifest,subdirs=subdirs)

def export_draft(desk, key):
    work = publishing.get_work(desk, key)
    folder = Path(work['path'])
    if not folder.is_dir() or folder.resolve() != folder.absolute():
        raise ValueError('请先重新导入原作品目录。')
    # Verify a registered file before allowing writes in a previously saved directory.
    files = [f for f in work['files'] if Path(f['name']).suffix.lower() in ('.mp4','.mov','.m4v','.webm')]
    if not files:
        raise ValueError('没有可核对的成片。')
    mediafiles.verify(work, files[0]['name'], 'video')
    split = work.get('splitFile')
    if split and split != files[0]['name']:
        raise ValueError('独立稿件的成片已变化，请刷新素材再导出。')
    name = (split + '.' if split else '') + '发布资料'
    target = folder / (name + '.json')
    doc = dict(work['draft'], schema=1, id=work['sourceId'] or work['id'])
    data = json.dumps(doc,ensure_ascii=False,indent=2) + '\n'
    if len(data.encode('utf-8')) > mediafiles.MAX_MANIFEST:
        raise ValueError('发布资料超过 500 KB，请精简文案后导出。')
    # Explicit export never overwrites a local manifest or follows an existing link.
    for i in range(1,1000):
        if i > 1:
            target = folder / (name+'-副本'+str(i)+'.json')
        try:
            with target.open('x',encoding='utf-8',newline='\n') as stream:
                stream.write(data)
            return str(target)
        except FileExistsError:
            continue
    raise ValueError('导出副本过多，请先整理旧版本。')

def call(desk, op, p):
    if desk.demo:
        raise ValueError('请先退出体验示例，再管理真实素材。')
    if op in ('publish.browse','publish.probe'):
        try:
            return browse(p.get('path','')) if op == 'publish.browse' else probe(p.get('path'))
        except FileNotFoundError:
            raise ValueError('找不到这个文件夹，请核对盘符和目录名称。') from None
        except PermissionError:
            raise ValueError('没有权限读取这个文件夹，请选择可访问的本机目录。') from None
        except OSError:
            raise ValueError('无法读取文件夹，请检查磁盘是否已连接以及路径是否正确。') from None
    if op == 'publish.export':
        return export_draft(desk,p['id'])
    if op == 'publish.thumbnail':
        return mediafiles.thumbnail(publishing.get_work(desk,p['id']),p['file'])
    if op == 'publish.video':
        fp = mediafiles.verify(publishing.get_work(desk,p['id']),p['file'],'video')
        return video_info.inspect(fp)
    if op in ('publish.path','publish.reveal'):
        kind = p.get('kind')
        if p.get('job'):
            fp = job_media(desk,p['job'],kind)
        else:
            fp = mediafiles.verify(publishing.get_work(desk,p['id']),p['file'],kind)
        return desk.reveal(fp) if op.endswith('.reveal') else str(fp)
    if op == 'publish.portal':
        job = publishing.get_job(desk,p['id'])
        if job['state'] != 'ready':
            raise ValueError('该任务不在待发布状态，请核对任务记录。')
        if job['platform'] not in PORTALS:
            raise ValueError('该平台需自行打开后台，发布后用作品编号登记。')
        for k in ('video','cover'):
            if k == 'cover' and job['platform'] == 'dy' and not job['cover']:
                continue
            mediafiles.verify(job,job[k],k)
        open_page(PORTALS[job['platform']],p.get('engine'))
        return True
    if op == 'publish.visit':
        job = publishing.get_job(desk,p['id'])
        if job['state'] != 'done':
            raise ValueError('请先登记发布结果。')
        if job['platform'] not in PORTALS or not job['url']:
            raise ValueError('该任务只登记了作品编号，请在对应平台手动查看。')
        page = browser.work_url(job['url'])
        if page['platform'] != job['platform']:
            raise ValueError('平台不符。')
        open_page(page['canonical'],p.get('engine'))
        return True
    return publishing.call(desk,op,p)
