"""Browser tasks. Only the UI thread touches SQLite. A job owns a single work."""
import concurrent.futures
import hashlib
import hmac
import json
import os
from pathlib import Path
from queue import Queue, Empty, Full
import re
import secrets
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from urllib.parse import urlsplit, parse_qs, urlencode
from formats import WEB_SITES, work_link

HERE = Path(__file__).resolve().parent
PLATFORMS = {k:v['label'] for k,v in WEB_SITES.items()}
PLATFORMS['tabs']='已打开的作品'
WEB_SOURCES={v['label']+'浏览器' for v in WEB_SITES.values()}
BROWSERS = {'chrome': ('Google/Chrome/Application/chrome.exe', 'chrome://extensions/'),
            'edge': ('Microsoft/Edge/Application/msedge.exe', 'edge://extensions/')}
WAIT = '等待浏览器'
LOGIN = '请在浏览器登录或验证'
DONE = '数量相符'
PARTIAL = '需核对'
STOP = '已停止'
LIMIT = 2
MAX_ROWS = 50000


def work_url(value):
    """Canonical public URL is the only URL saved. XHS share parameters live in RAM."""
    error = '请打开作品详情，复制浏览器地址栏中的完整网址。短链接、主页或分享卡片无法确认作品。'
    if not isinstance(value,str) or not value.startswith('https://') or re.search(r'[\s\\\x00-\x1f]',value):
        raise ValueError(error)
    link=work_link(value)
    if not link or not link[1] or link[0] not in WEB_SITES:raise ValueError(error)
    platform,item,canonical=link
    u=urlsplit(value)
    if u.hostname!=WEB_SITES[platform]['host'] and not (platform=='bili' and u.hostname in ('m.bilibili.com','bilibili.com')):
        raise ValueError(error)
    url=canonical
    if platform=='xhs':
        query=parse_qs(u.query,max_num_fields=128)
        qs=urlencode({k:query[k][0] for k in ('xsec_token','xsec_source') if query.get(k)})
        if qs:url+='?'+qs
    return dict(platform=platform,item=item,canonical=canonical,url=url)


def selected_sites(selected):
    if not isinstance(selected,list) or not selected or any(not isinstance(k,str) or k not in WEB_SITES for k in selected):
        raise ValueError('请勾选要获取评论的平台。')
    return [k for k in WEB_SITES if k in selected]


def parse_works(text, selected):
    selected=selected_sites(selected)
    urls = re.findall(r'https?://[^\s，。；、“”<>"]+', text)
    if not urls or len(urls)>30:
        raise ValueError('每次请提供 1 到 30 条完整作品链接。')
    works = {}
    for url in urls:
        w = work_url(url.rstrip(')）】,;'))
        if w['platform'] in selected:
            key=(w['platform'],w['item'])
            if key not in works or w['url']!=w['canonical']:works[key]=w
    if not works:
        raise ValueError('请勾选与作品链接对应的平台。')
    return list(works.values())


def executable(engine):
    for key in ('ProgramFiles','ProgramFiles(x86)','LOCALAPPDATA'):
        folder = os.environ.get(key)
        if folder:
            exe = Path(folder)/BROWSERS[engine][0]
            if exe.is_file():
                return str(exe)
    raise ValueError('没有找到所选浏览器。可改用内置浏览器。')


def prepare(desk):
    """Generate an unpacked, paired assistant outside code, data and backups."""
    addon = desk.root/'浏览器助手'
    addon.mkdir(exist_ok=True)
    key = addon/'pair.js'
    if not key.is_file():
        with key.open('x', encoding='ascii') as f:
            f.write("const amuPair='"+secrets.token_hex(32)+"'\n")
    secret = re.fullmatch(r"const amuPair='([a-f0-9]{64})'\s*", key.read_text(encoding='ascii'))
    if not secret:
        raise ValueError('本机浏览器助手配对文件损坏，请移走助手目录后重新连接。')
    origins=lambda builtin:['https://'+v['host']+'/*' for v in WEB_SITES.values() if v['builtin']==builtin]
    manifest = dict(manifest_version=3, name='阿木客服 · 浏览器助手',
        description='仅响应本机阿木客服发起的作品任务，读取网页评论和回复。', version=version(),
        permissions=['scripting'],
        host_permissions=origins(True)+['http://127.0.0.1/*'],
        optional_host_permissions=origins(False)+['https://'+CREATOR_HOST+'/*'],
        background={'service_worker':'worker.js'},
        content_scripts=[dict(matches=['http://127.0.0.1/amu-v1/*'], js=['launch.js'])])
    options=''.join('<button hidden id="'+key+'" data-host="'+site['host']+'">允许读取'+site['label']+' · '+site['host']+'</button>'
                    for key,site in WEB_SITES.items() if not site['builtin'])
    options+='<button hidden id="creator" data-host="'+CREATOR_HOST+'">允许读取小红书创作后台的笔记列表</button>'
    (addon/'access.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>阿木客服 · 平台授权</title>'
        '<style>body{margin:14vh auto;max-width:580px;font:16px/1.8 "Microsoft YaHei";color:#18473d}'
        'button{margin:5px;padding:12px;border:0;border-radius:8px;background:#126653;color:white;cursor:pointer}</style>'
        '<h2>阿木客服 · 允许读取作品评论</h2><p>请逐个确认本次所选网站。授权后继续当前任务。可在浏览器扩展管理中撤销权限。</p>'
        +options+'<p id="status">如不授权，请关闭此页或在阿木客服中停止任务。</p><script src="launch.js"></script></html>',encoding='utf8')
    (addon/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False),encoding='utf8')
    for name in ['worker.js','launch.js','scan.js']:
        (addon/name).write_bytes((HERE/name).read_bytes())
    return addon, secret[1]


def version():
    return (HERE/'BROWSER_VERSION').read_text(encoding='utf-8-sig').strip()


def local_key(raw):
    if raw.startswith('id:') and re.fullmatch(r'[a-zA-Z0-9_-]{1,160}', raw[3:]):
        return raw[3:]
    return 'web-'+hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]


class ReplyPass:
    """One pass over main comments followed by per-thread, acknowledged reads."""
    MAX_TRIES = 3
    SETTLE = 3.5

    def __init__(self):
        self.phase = 'main'
        self.index = -1
        self.target = ''
        self.variant = 0
        self.quiet = self.rechecks = 0
        self.counts = {}
        self.attempts = {}
        self.pending = {}
        self.left = self.confirmed = 0
        self.help_shown = False

    def retry(self):
        self.attempts.clear()
        self.help_shown = False
        self.target = ''
        self.index = -2
        self.quiet = 0
        self.phase = 'replies'

    def update(self, job, packet, fresh):
        now = time.monotonic()
        groups = list(dict.fromkeys(packet['groups']))
        count = len(job.seen)
        matches = job.total is not None and count == job.total
        self.target = ''
        self.index = -2
        self.variant = 0
        self.quiet = 0 if fresh else self.quiet + 1
        job.reason = ''
        # A click request or a temporary disappearance of the button is not
        # success. Only new unique child IDs under this particular parent count.
        for key, (previous, _) in list(self.pending.items()):
            if self.counts.get(local_key(key), 0) > previous:
                self.confirmed += 1
                self.pending.pop(key)
                self.attempts.pop(key, None)
                self.help_shown = False
        attempted = packet.get('attempt')
        if attempted and attempted in groups:
            self.attempts[attempted] = self.attempts.get(attempted, 0)+1
            self.pending[attempted] = (self.counts.get(local_key(attempted), 0), now)
        self.left = len(set(groups) | set(self.pending))
        # A page can expose the end marker before all threads are expanded.
        if self.phase == 'main':
            if not (packet.get('ended') or matches or self.quiet >= 8):
                self.index = -1
                job.status = '读取主评论'
                return
            self.phase = 'replies'
            self.quiet = 0

        def waiting(k):
            return k in self.pending and now-self.pending[k][1] < self.SETTLE

        if groups:
            job.status = '展开回复'
            self.quiet = 0
            # Let other threads make progress while a slow thread loads. New
            # buttons take priority over retries, even as the list is reordered.
            choices = [(self.attempts.get(k,0),i,k) for i,k in enumerate(groups)
                       if not waiting(k) and self.attempts.get(k,0)<self.MAX_TRIES]
            if choices:
                self.variant, self.index, self.target = min(choices)
                self.phase = 'replies'
                return
            if any(waiting(k) for k in self.pending):
                job.status = '等待回复加载'
                return
            # Keep the tab attached so a manually expanded thread can still
            # be read without starting over. This is not a successful finish.
            self.phase = 'assist'
            job.status = '等待展开'
            job.reason = '仍有 %d 组未确认。可点「重试展开」，也可在作品页展开，程序会继续读取。'%self.left
            if not self.help_shown:
                self.index, self.target = 0, groups[0]
                self.help_shown = True
            return

        job.status = '核对数量'
        if self.quiet < 3 or any(waiting(k) for k in self.pending):
            return
        if matches and not self.pending and not job.invalid and not job.invalid_seen and not job.stats['skipped']:
            job.finish(DONE,'本次主评论和回复合计与页面数相符。')
            return
        if self.rechecks < 2:
            self.rechecks += 1
            self.phase = 'main'
            self.quiet = 0
            self.index = -3
            job.status = '复查评论区'
            return
        if self.pending:
            job.finish(PARTIAL,'仍有 %d 组未确认加载，已保留本次结果。'%len(self.pending))
        elif job.total is None:
            job.finish(PARTIAL,'未识别到页面总数，无法确认是否读全。')
        elif not matches:
            job.finish(PARTIAL,'已重复检查评论区，仍与页面显示数不一致。')
        else:
            job.finish(PARTIAL,'存在缺失字段或重复冲突，请核对原评论。')


class Job:
    def __init__(self, spec, engine):
        self.spec, self.engine = spec, engine
        self.key = secrets.token_hex(12)
        self.platform = spec['platform']
        self.item = self.platform+':'+spec['item']
        self.seen = {}
        self.verified_authors = set()
        self.run = self.key
        self.prior = {}
        self.registered = False
        self.db = None
        self.discovered = []
        self.stats = dict(added=0, duplicate=0, skipped=0, main=0, replies=0, approximate=0)
        self.total = None
        self.title = ''
        self.started_at=0
        self.status = '排队中'
        self.reason = ''
        self.started = self.finished = self.opened = False
        self.idle = self.invalid = 0
        self.invalid_seen = 0
        self.turn = ReplyPass()
        self.paused_at = None
        self.wire_errors = 0
        self.bad_keys = set()
        self.pipe = self.server = None
        self.inbox = Queue(maxsize=4)
        self.last = self.begun = time.monotonic()

    def view(self):
        return dict(key=self.key, name=PLATFORMS[self.platform], item=self.item, title=self.title,
                    selected=self.spec.get('selected',[self.platform]),startedAt=display_time(self.started_at) if self.started_at else '',
                    invalid=self.invalid+self.invalid_seen,
                    url=self.spec['canonical'], total=self.total, status=self.status, reason=self.reason,
                    finished=self.finished, works=self.discovered, groups=self.turn.left,
                    confirmed=self.turn.confirmed, retry=self.turn.phase=='assist' and not self.finished,
                    **self.stats)

    def index_existing(self,desk):
        if self.platform=='tabs' or not (self.spec.get('canonical') or getattr(self,'bound',False)):return
        if (self.platform=='wxv' and re.fullmatch(r'wxv:[1-9][0-9]{0,23}',self.item) and
            desk.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wxv_work_links'").fetchone()):
            alias=desk.conn.execute('SELECT storage FROM wxv_work_links WHERE native=?',(self.item[4:],)).fetchone()
            if alias and re.fullmatch('local-[a-f0-9]{64}',alias[0]):self.item='wxv:'+alias[0]
        # Only send native IDs for this specific work to the isolated scanner.
        self.prior={r['cid']:r for r in desk.conn.execute("""SELECT cid,parent,uid,name,body FROM comments
            WHERE account=? AND row_group(account,vid,source,url)=row_group(account,?,source,url)
            AND cid<>'' AND cid NOT LIKE 'web-%'""",
            (PLATFORMS[self.platform]+'网页',self.item))}

    def state(self):
        msg = self.status+'    已读 '+str(len(self.seen))+' 条'
        if self.total is not None:
            msg += ' / 页面 '+str(self.total)+' 条'
        t=self.turn
        return dict(known=list(self.prior) if self.engine in BROWSERS else [],opened=self.opened, cooldown=t.phase=='assist', skip=t.index,
                    target=t.target, variant=t.variant, message=msg,
                    delay=1300 if self.status in (LOGIN,'等待展开','浏览器已最小化') else 420)

    def start(self, desk):
        self.last = self.begun = time.monotonic()
        self.status = WAIT
        if not self.started_at:self.started_at=time.time()
        self.started = True
        try:
            self.index_existing(desk)
            if self.engine == 'builtin':
                self.pipe = subprocess.Popen([str(desk.root/'界面组件'/'Reader.exe')],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                self.send(self.spec)
                self.send(self.state())
                threading.Thread(target=self.read,daemon=True).start()
            else:
                addon, secret = prepare(desk)
                self.server = Bridge(self, secret)
                subprocess.Popen([executable(self.engine),self.server.address])
        except Exception:
            self.finish(PARTIAL,'浏览器启动失败，请检查安装或换用其他浏览器。')

    def read(self):
        try:
            with self.pipe.stdout as f:
                for line in f:
                    if self.finished:
                        return
                    self.inbox.put((json.loads(line),None),timeout=5)
        except Exception:
            pass
        if not self.finished:
            self.inbox.put(({'status':'closed'},None))

    def send(self, value):
        self.pipe.stdin.write((json.dumps(value,ensure_ascii=True)+'\n').encode('ascii'))
        self.pipe.stdin.flush()

    def finish(self, status, reason):
        if status==DONE:
            if (self.total is None or len(self.seen)!=self.total or self.turn.left or self.invalid or
                    self.invalid_seen or self.stats['skipped'] or self.stats['added']+self.stats['duplicate']!=self.total):
                status,reason=PARTIAL,'本次已读、保存和页面数量尚未全部核实。'
            elif self.seen:
                # Reconcile the current run against saved IDs and parent threads on this work only.
                stored={cid:parent for cid,parent in self.db.execute(
                    'SELECT cid,parent FROM comments WHERE account=? AND row_group(account,vid,source,url)=row_group(account,?,source,url)',
                    (PLATFORMS[self.platform]+'网页',self.item))}
                if any(stored.get(key)!=stamp[0] for key,stamp in self.seen.items()):
                    status,reason=PARTIAL,'已读编号或回复归属与本机记录不符，请核对。'
        self.status, self.reason, self.finished = status, reason, True
        self.spec['url'] = self.spec['canonical']
        if self.pipe:
            try:
                self.pipe.stdin.close()
            except OSError:
                pass
        if self.server:
            self.server.stop()

    def ingest(self, desk, records):
        batch, pending, late = [], {}, {}
        if not isinstance(records,list) or len(records)>MAX_ROWS:
            raise ValueError('单页内容超出范围。')
        if not self.registered:
            self.db=desk.conn
            with desk.conn:desk.intake(self.run,PLATFORMS[self.platform]+'浏览器',PLATFORMS[self.platform]+'网页',self.item)
            self.registered=True
            desk.cache=None
        for row in records:
            raw = row['key']
            key = local_key(raw)
            parent = local_key(row['parent']) if row['parent'] else ''
            if row.get('known') is True:
                prior=self.prior.get(key)
                if not prior or raw!='id:'+key:
                    self.bad_keys.add(key)
                    self.invalid=len(self.bad_keys)
                    continue
                row=dict(row,name=prior['name'],body=prior['body'])
            name, body = row['name'].strip(), row['body'].strip()
            if not name or not body or len(body)>12000 or len(name)>400:
                self.bad_keys.add(key)
                self.invalid = len(self.bad_keys)
                continue
            stamp = (parent, row.get('uid') or name, body)
            # Only a full freshly rendered Bilibili row can add uploader evidence.
            strong = (self.platform=='bili' and row.get('known') is not True and
                      row.get('mine') is True and row.get('ownerVerified') is True and
                      isinstance(row.get('uid'),str) and bool(re.fullmatch(r'[1-9][0-9]{0,23}',row['uid'])))
            if key in self.seen or key in pending:
                if (self.seen.get(key) or pending.get(key)) != stamp:
                    self.bad_keys.add(key)
                    self.invalid = len(self.bad_keys)
                elif strong and key in self.seen and key not in self.verified_authors:
                    late[key]=(row['uid'],body,parent)
                continue
            if parent and parent not in self.seen and parent not in pending:
                self.bad_keys.add(key)
                self.invalid = len(self.bad_keys)
                continue
            pending[key] = stamp
            batch.append(dict(name=name,body=body,cid=key,parent=parent,uid=row.get('uid','')[:300],
                published=row.get('published','')[:50],likes=row.get('likes',0),mine=row.get('mine') is True,ownerVerified=strong))
        # Profile links can load later than the comments. Add only the
        # evidence, preserving this run's duplicate counts and original rows.
        if late:
            with desk.conn:
                for key in late.keys()-self.bad_keys:
                    desk.mark_bili_author(self.item,key,*late[key])
            self.verified_authors.update(late)
        if not batch:
            return 0
        label = PLATFORMS[self.platform]
        cfg = dict(account=label+'网页',item=self.item,title=label+' · '+(self.title or self.spec['item']),
                   url=self.spec['canonical'])
        res = desk.ingest(batch,cfg,label+'浏览器',run=self.run)
        for k in ('added','duplicate','skipped'):
            self.stats[k] += res[k]
        self.seen.update(pending)
        self.verified_authors.update(r['cid'] for r in batch if r['ownerVerified'])
        for parent,_,_ in pending.values():
            if parent:
                self.turn.counts[parent] = self.turn.counts.get(parent,0)+1
        self.stats['main'] += sum(not x['parent'] for x in batch)
        self.stats['replies'] += sum(bool(x['parent']) for x in batch)
        self.stats['approximate'] += sum(x['cid'].startswith('web-') for x in batch)
        return len(batch)

    def accept(self, desk, packet):
        self.last = time.monotonic()
        phase = packet.get('status')
        if phase=='legacy':
            if self.platform=='bili':
                return self.finish(PARTIAL,'请在扩展管理页重新加载「阿木客服 · 浏览器助手」至 '+version()+'，以便识别 UP 主的回复。')
            return self.finish(PARTIAL,'请在扩展管理页重新加载「阿木客服 · 浏览器助手」，再试一次。')
        if phase in ('access','login'):
            if self.paused_at is None:self.paused_at=self.last
            self.status=LOGIN if phase=='login' else '等待平台授权'
            self.reason='请在浏览器中完成登录或验证，随后自动继续。' if phase=='login' else '请在浏览器打开的助手页面确认所选网站权限。'
            self.idle=0
            return
        if phase=='minimized':
            if self.paused_at is None:
                self.paused_at=self.last
            self.status='浏览器已最小化'
            self.reason='恢复浏览器窗口后会自动继续。'
            return
        if self.paused_at is not None:
            elapsed = self.last-self.paused_at
            self.begun += elapsed
            self.turn.pending = {k:(n,at+elapsed) for k,(n,at) in self.turn.pending.items()}
            self.paused_at=None
            self.reason=''
        if phase=='loading' and packet.get('reader')!=2 and self.engine in BROWSERS:
            self.finish(PARTIAL,'请在扩展管理页重新加载「阿木客服 · 浏览器助手」以启用新版，再获取一次。')
            return
        if phase=='retry':
            self.wire_errors+=1
            if self.wire_errors>=8:
                self.finish(PARTIAL,'多次读取网页失败，请检查作品页。')
            return
        self.wire_errors=0
        if phase == 'tabs' and self.platform=='tabs':
            found={}
            for tab in packet.get('works',[])[:100]:
                try:
                    link=work_url(tab['url'])
                    site=link['platform']
                    if site not in self.spec['selected']:continue
                    found[site,link['item']]=dict(platform=site,url=link['canonical'],title=str(tab['title'])[:90])
                except (KeyError,ValueError,TypeError):
                    continue
            self.discovered=list(found.values())
            self.finish('已连接','已找到 '+str(len(found))+' 个作品。' if found else '未找到所选平台的作品，请先在浏览器中打开作品详情。')
            return
        if self.platform=='wxv' and phase in ('restricted','unbound'):
            return self.finish(PARTIAL,WXV_ISSUES[phase])
        if phase in ('closed','error','unavailable'):
            self.finish(PARTIAL,{'closed':'窗口已关闭','error':'网页无法读取，请检查浏览器或重新获取','unavailable':'作品不可用，请核对链接'}[phase])
            return
        if phase == 'other':
            self.finish(PARTIAL,'浏览器已切换作品，已停止以免混入其他评论。')
            return
        if phase in ('opening','loading'):
            self.status='等待评论区加载'
        if phase == 'opening':
            self.opened = True
        if phase=='reading':
            if self.platform=='tabs' or not isinstance(packet.get('groups'),list):
                self.finish(PARTIAL,'请重新加载浏览器助手后再获取。')
                return
            if packet.get('title'):
                self.title = packet['title'][:140]
            total=packet.get('total')
            if type(total) is not int or not 0<=total<=100000000 or (not total and not packet.get('empty')):total=None
            if total!=self.total:self.turn.quiet=0
            self.total=total
            self.invalid_seen = int(packet.get('invalid',0))
            fresh = self.ingest(desk,packet.get('rows',[]))
            self.idle=0
            if len(self.seen)>=MAX_ROWS:
                self.finish(PARTIAL,'达到单次读取上限。')
            elif packet.get('more',len(packet['groups'])) != len(packet['groups']):
                self.finish(PARTIAL,'展开按钮与回复组数不一致，请核对页面。')
            else:
                self.turn.update(self,packet,fresh)
        else:
            self.idle += 1
            if self.idle>=32:
                self.finish(PARTIAL,WXV_ISSUES['noPanel'] if self.platform=='wxv' else '未识别到网页评论区。请检查登录，打开对应作品并展开评论，或改用导入。')

    def tick(self, desk):
        if self.finished or not self.started:
            return
        if self.paused_at is None and time.monotonic()-self.begun>1800:
            self.finish(PARTIAL,'单次任务已运行 30 分钟，可重新获取并去重。')
            return
        try:
            packet, future = self.inbox.get_nowait()
        except Empty:
            if time.monotonic()-self.last>45:
                self.finish(PARTIAL,'浏览器未连接，请检查助手是否已加载。' if self.server else '浏览器无响应，请重试。')
            return
        try:
            self.accept(desk,packet)
            if self.pipe and not self.finished:
                self.send(self.state())
        except Exception:
            self.finish(PARTIAL,'读取中断，请检查网页与磁盘后重试。')
        finally:
            if future and not future.done():
                future.set_result(dict(done=self.finished,**self.state()))


# The configured Douyin number is private local state. A home page is never a
# comment source. Only a verified publication can transition into Job.accept.
HOME = 'https://www.douyin.com/user/self'
PERIOD = 24*60*60


def display_time(ts):
    return time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(ts)) if ts else ''


class LatestLog:
    """Throttle launches by start time. Only a verified read advances verifiedAt."""
    def __init__(self,desk):
        self.db=desk.conn
        self.launched=False
        self.interrupted=set()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS latest_config(
              id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT,engine TEXT,enabled INTEGER,verified REAL);
            INSERT OR IGNORE INTO latest_config VALUES(1,'','chrome',1,0);
            CREATE TABLE IF NOT EXISTS latest_runs(
              run TEXT PRIMARY KEY,owner TEXT,started REAL,active INTEGER,report TEXT);
            CREATE TABLE IF NOT EXISTS latest_clock(
              owner TEXT PRIMARY KEY,first_seen REAL,manual_start REAL);
        """)
        with self.db:
            for key,data in self.db.execute("SELECT run,report FROM latest_runs WHERE active=1").fetchall():
                prior=json.loads(data)
                self.interrupted.add(key)
                prior.update(finished=True,status='已中断',reason='上次客户端提前退出，已入库的评论保留。可重新获取。')
                self.db.execute("UPDATE latest_runs SET active=0,report=? WHERE run=?",(json.dumps(prior),key))

    def settings(self):
        return dict(self.db.execute('SELECT owner,engine,enabled,verified FROM latest_config WHERE id=1').fetchone())

    def save(self,p):
        owner=str(p.get('owner') or '').strip()
        engine=p.get('engine')
        if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}',owner):
            raise ValueError('请填写自己主页上显示的抖音号，不能使用作品链接或昵称。')
        if engine not in BROWSERS:
            raise ValueError('请选择 Chrome 或 Edge。')
        with self.db:
            self.db.execute("""UPDATE latest_config SET verified=CASE WHEN owner=? THEN verified ELSE 0 END,
                owner=?,engine=?,enabled=? WHERE id=1""",(owner,owner,engine,int(p.get('enabled') is True)))
            self.initialize_clock(self.settings())

    def deadline(self,cfg):
        owner=cfg['owner']
        if not owner:return None
        # LatestJob persists started before preparing the browser, including on
        # failure, stop and crash. A later completion must not shift this clock.
        started=self.db.execute('SELECT MAX(started) FROM latest_runs WHERE owner=?',(owner,)).fetchone()[0]
        clock=self.db.execute('SELECT first_seen,manual_start FROM latest_clock WHERE owner=?',(owner,)).fetchone()
        first,manual=clock or (None,None)
        if started is None:started=first
        if manual is not None and (started is None or manual>started):started=manual
        return started+PERIOD if started is not None else None

    def initialize_clock(self,cfg):
        # No history: start a quiet period, without inventing a collection.
        due=self.deadline(cfg)
        if due is None and cfg['enabled'] and cfg['owner']:
            start=time.time()
            self.db.execute('INSERT OR IGNORE INTO latest_clock(owner,first_seen) VALUES(?,?)',
                            (cfg['owner'],start))
            return start+PERIOD
        return due

    def note_manual_work(self):
        # The separate browser dialog can also start a Douyin read by URL.
        owner=self.settings()['owner']
        if owner:
            with self.db:
                self.db.execute("""INSERT INTO latest_clock(owner,manual_start) VALUES(?,?)
                    ON CONFLICT(owner) DO UPDATE SET manual_start=excluded.manual_start""",(owner,time.time()))

    def snapshot(self):
        config=self.settings()
        recent=[json.loads(r[0]) for r in self.db.execute(
            'SELECT report FROM latest_runs WHERE owner=? ORDER BY rowid DESC LIMIT 6',(config['owner'],))]
        due=self.deadline(config)
        ok=config.pop('verified')
        return dict(config,verifiedAt=display_time(ok),dueAt=display_time(due) if config['enabled'] else '',
                    recent=recent)

    def record(self,job):
        data=job.view()
        data.pop('works',None)
        token=json.dumps(data,ensure_ascii=False)
        if token==job.last_report:return
        with self.db:
            self.db.execute("""INSERT INTO latest_runs(run,owner,started,active,report) VALUES(?,?,?,?,?)
                ON CONFLICT(run) DO UPDATE SET active=excluded.active,report=excluded.report""",
                (job.key,job.owner,job.started_at,int(not job.finished),token))
            if job.finished and job.status==DONE:
                self.db.execute('UPDATE latest_config SET verified=? WHERE id=1 AND owner=?',(job.finished_at,job.owner))
        job.last_report=token


class LatestJob(Job):
    def __init__(self,log,config,automatic):
        super().__init__(dict(platform='dy',item='latest',canonical='',url=HOME,latest=True),config['engine'])
        self.log,self.owner=log,config['owner']
        self.automatic=automatic
        self.started_at=time.time()
        self.finished_at=0
        self.last_report=''
        self.step='home'
        self.url=HOME
        self.name=self.published=''
        self.pending_profile=None
        self.candidates=[]
        self.checked=[]

    def state(self):
        state=super().state()
        state['route']=dict(step=self.step,url=self.url,name=self.name,published=self.published)
        return state

    def view(self):
        return dict(super().view(),latest=True,automatic=self.automatic,startedAt=display_time(self.started_at),
                    finishedAt=display_time(self.finished_at),published=self.published,ownerName=self.name,
                    checked=len(self.checked),candidateCount=len(self.candidates),step=self.step,
                    invalid=self.invalid+self.invalid_seen)

    def start(self,desk):
        self.log.record(self)
        super().start(desk)
        self.log.record(self)

    def finish(self,status,reason):
        if self.finished:return
        if status==DONE and (self.step!='read' or not self.published):
            status,reason=PARTIAL,'尚未核实全部评论，已保存读取结果。'
        self.finished_at=time.time()
        super().finish(status,reason)
        self.log.record(self)

    def tick(self,desk):
        if self.finished or not self.started:return
        if self.inbox.empty() and time.monotonic()-self.last>16:
            # Do not spin up more tabs or discard the user's partially read work.
            self.status='等待连接'
            self.reason='助手未连接或连接中断。检查浏览器、网络和扩展，恢复后可点「重新连接」。'
            self.log.record(self)
            return
        super().tick(desk)
        self.log.record(self)

    def fail(self,reason):
        self.finish(PARTIAL,reason)

    def accept(self,desk,p):
        self.last=time.monotonic()
        phase=p.get('status')
        if phase=='legacy':
            return self.finish('等待更新助手','请在浏览器的扩展程序页重新加载「阿木客服 · 浏览器助手」，再点「获取最新评论」。')
        if phase in ('minimized','login'):
            if self.paused_at is None:self.paused_at=self.last
            self.status=LOGIN if phase=='login' else '浏览器已最小化'
            self.reason='请在浏览器登录本人抖音或完成人机验证。完成后自动继续。' if phase=='login' else '请恢复浏览器窗口，随后自动继续。'
            self.idle=0
            self.pending_profile=None
            return
        if self.paused_at is not None:
            elapsed=self.last-self.paused_at
            self.begun+=elapsed
            self.turn.pending={k:(n,at+elapsed) for k,(n,at) in self.turn.pending.items()}
            self.paused_at=None
        self.reason=''
        if phase in ('closed','unavailable','other','error'):
            return super().accept(desk,p)
        if phase in ('loading','retry'):
            self.idle+=1
            self.status={'home':'正在打开个人主页','check':'正在核对发布时间','read':'等待评论区加载'}[self.step]
            if self.idle>=32:
                self.status='等待连接'
                self.reason='页面加载或连接未恢复。请检查网络、登录和验证提示，可重新连接。'
            return
        if phase=='uncertain':
            return self.fail({'list':'无法确认本人作品列表、默认排序或筛选条件，请在主页检查。',
                'empty':'本人主页没有可核实的公开作品。','time':'无法识别完整发布时间，请核对作品页。'}.get(p.get('code'),'无法确定最新作品。'))
        if self.step=='home' and phase=='profile':
            self.idle=0
            if p.get('owner')!=self.owner:
                self.status='等待切换账号'
                self.reason='登录账号与设置的抖音号不符。请在浏览器切回本人账号并刷新主页。'
                self.pending_profile=None
                if self.paused_at is None:self.paused_at=self.last
                return
            try:
                signature=self.profile(p)
            except (KeyError,TypeError,ValueError):
                return self.fail('主页未提供可靠的公开作品列表，未选择作品。')
            if self.pending_profile!=signature:
                self.pending_profile=signature
                self.status='正在确认本人作品'
                return
            self.name,self.candidates=signature
            self.step='check'
            self.next_candidate()
            return
        if self.step=='check' and phase=='publication':
            self.idle=0
            if p.get('name')!=self.name or p.get('url')!=self.url:
                return self.fail('候选作品的作者或链接与个人主页不符。')
            try:
                published=datetime.strptime(p['published'],'%Y-%m-%d %H:%M').strftime('%Y-%m-%d %H:%M')
                if published[:4]<'2009' or published[:4]>'2099':raise ValueError()
            except (TypeError,ValueError,KeyError):
                return self.fail('候选作品缺少可核实的发布时间。')
            self.checked.append((published,self.candidates[len(self.checked)]))
            if len(self.checked)<len(self.candidates):
                self.next_candidate()
                return
            ordinary=[stamp for stamp,c in self.checked if not c['pin']]
            if len(ordinary)>1 and ordinary[0]<ordinary[1]:
                return self.fail('普通作品未按发布时间倒序排列，无法确认最新作品。')
            ordered=sorted(self.checked,key=lambda pair:pair[0],reverse=True)
            if len(ordered)>1 and ordered[0][0]==ordered[1][0]:
                return self.fail('有多条作品在同一分钟发布，无法唯一确定最新作品。')
            self.published,winner=ordered[0]
            self.url=winner['url']
            self.spec=work_url(self.url)
            self.item='dy:'+self.spec['item']
            self.title=winner['title']
            self.step='read'
            self.index_existing(desk)
            self.status='已确认作品，正在获取'
            return
        if self.step!='read':
            return self.fail('未核实本人最新作品，已停止读取。')
        if phase=='reading':
            if p.get('url')!=self.url or p.get('ownerName')!=self.name or p.get('published')!=self.published:
                return self.fail('当前作品或作者已变化，已停止读取。')
            p=dict(p,title=self.title or p.get('title'))
        return super().accept(desk,p)

    def next_candidate(self):
        self.url=self.candidates[len(self.checked)]['url']
        self.status='核对发布时间 %d/%d'%(len(self.checked)+1,len(self.candidates))

    def profile(self,p):
        name=p['name'].strip()
        cards=p['candidates']
        if not name or len(name)>100 or not isinstance(cards,list) or not 1<=len(cards)<=7:raise ValueError()
        verified=[];ids=set();regular=0
        for card in cards:
            work=work_url(card['url'])
            if work['platform']!='dy' or work['canonical']!=card['url'] or work['item'] in ids:raise ValueError()
            ids.add(work['item'])
            if type(card['pin']) is not bool or card['pin'] and regular:raise ValueError()
            if not card['pin']:regular+=1
            verified.append(dict(url=work['canonical'],pin=card['pin'],title=str(card.get('title',''))[:140]))
        if regular>2 or (regular<2 and p.get('listed')!=len(verified)):raise ValueError()
        return name,verified


CREATOR_HOST='creator.xiaohongshu.com'
CREATOR_URL='https://'+CREATOR_HOST+'/new/note-manager'
OPEN_NOTE_HINT='请在后台点笔记封面，再回到阿木客服点「选择已打开的笔记」。'
CREATOR_ISSUES={
    'noCards':'已打开「已发布」，但未识别到笔记卡片。'+OPEN_NOTE_HINT,
    'noCover':'无法定位所选笔记的封面。'+OPEN_NOTE_HINT,
    'noJump':'点击封面后未打开笔记详情，浏览器可能拦截了弹窗。'+OPEN_NOTE_HINT,
    'changed':'已发布列表发生变化，请点「选择其他笔记」重新选择。',
    'mismatch':'详情页的标题或编号与所选笔记不符，已停止。请核对笔记后重选。',
    'unreadable':'无法读取笔记详情，请在浏览器确认该笔记可以打开，再点「选择已打开的笔记」。',
    'wrongPage':'未进入小红书后台的「笔记管理」，请确认登录账号后重试。',
    'uncertain':'未能核实所选笔记。'+OPEN_NOTE_HINT,
    'other':'浏览器离开了指定页面，已停止。请保持笔记管理和作品页面打开后重试。',
}


WXV_CREATOR_URL='https://channels.weixin.qq.com/platform'
WXV_ISSUES={
    'noCards':'未能核实已发表作品。请检查视频号助手首页的「最近视频」或「作品管理」列表。',
    'noDetail':'已选中作品，但未找到可核实的评论入口。可打开该作品详情后选择已打开的作品。',
    'accountChanged':'视频号账号已变化或出现多个账号标识，已停止读取。请确认当前登录账号后重新获取。',
    'managerUnsupported':'当前评论管理页的地址参数不受支持。请从视频号助手打开「评论管理」中的「视频」，再获取一次。',
    'changed':'作品列表发生变化，已停止。请重新选择作品。',
    'mismatch':'作品编号或标题与所选作品不符，已停止，未混入其他作品。',
    'unbound':'评论区没有可核实的作品编号，无法确认评论归属。请打开这条作品的独立详情。',
    'wrongPage':'未进入视频号助手首页或作品管理页。请确认当前账号和打开的页面。',
    'uncertain':'无法唯一核实这条视频号作品，请从已发表列表中重新选择。',
    'other':'页面或作品已变化，已停止读取。请重新选择作品。',
    'noPanel':'已打开视频号作品，但没有找到可读的评论区。只有播放器或分享卡片时不能核实评论数。',
    'restricted':'视频号页面提示访问受限。已停止，请在平台确认访问权限后再试。',
    'error':'浏览器助手无法读取当前页面，请核对视频号授权、登录和助手版本。',
}


class CreatorJob(Job):
    """One explicit click, one creator session and at most one verified work."""
    site='xhs'
    manager=CREATOR_URL
    noun='笔记'
    item_pattern=r'[a-f0-9]{16,32}'
    issues=CREATOR_ISSUES

    def __init__(self,engine,mode):
        super().__init__(dict(platform=self.site,item='creator',url=self.manager,canonical='',creator=True),engine)
        self.mode=mode
        self.notes=[]
        self.pending=None
        self.index=-1
        self.bound=False
        self.by_date=False

    def state(self):
        out=super().state()
        out['noteIndex']=self.index
        if self.index>=0:out['note']={k:self.notes[self.index][k] for k in ('title','item','published')}
        if self.notes and self.index<0:out['delay']=1300
        return out

    def view(self):
        picked=self.notes[self.index] if self.index>=0 else {}
        return dict(super().view(),creator=True,mode=self.mode,bound=self.bound,byDate=self.by_date,
                    published=picked.get('published',''),notes=self.notes if not self.finished and self.index<0 else [])

    def choose(self,n):
        self.index=n
        self.title=self.notes[n]['title']
        self.status='正在打开'+self.noun
        self.reason=''
        self.idle=0

    def pick(self,slot):
        if not self.finished and self.index<0 and self.status=='请选择'+self.noun:
            for i,n in enumerate(self.notes):
                if n['slot']==slot:
                    self.choose(i)
                    return
        raise ValueError(self.noun+'列表已变化，请在当前列表重新选择。')

    def catalog(self,p):
        raw=p.get('notes')
        if not isinstance(raw,list) or not 1<=len(raw)<=300:
            return self.finish(PARTIAL,'未能核实'+self.noun+'列表，请在后台打开已发表内容后重试。')
        items=[]
        for r in raw:
            if not isinstance(r,dict):return self.finish(PARTIAL,self.noun+'列表格式异常。')
            item,title,when=(r.get(k,'') for k in ('item','title','published'))
            if (not all(isinstance(v,str) for v in (item,title,when)) or
                (item and not re.fullmatch(self.item_pattern,item)) or not (item or title.strip()) or len(title)>300):
                return self.finish(PARTIAL,'无法核实'+self.noun+'编号或标题。')
            try:
                if not re.fullmatch(r'20\d\d-\d\d-\d\d \d\d:\d\d(?::\d\d)?',when):raise ValueError
                datetime.fromisoformat(when)
            except ValueError:when=''
            items.append(dict(item=item,title=title,published=when))
            if self.site=='wxv' and r.get('source')=='recent':
                items[-1]['source']='recent'
        checks=p.get('checks') if isinstance(p.get('checks'),dict) else {}
        verified=p.get('canLatest') is True
        if self.site=='wxv':
            ids=[r['item'] for r in items if r['item']]
            if len(ids)!=len(set(ids)):return self.finish(PARTIAL,self.issues['uncertain'])
            verified=verified and all(v is True for v in checks.values())
        snapshot=(items,verified)
        # A manual pick happens between polls. The next catalog packet must
        # match the displayed list before the worker can act on the selection.
        if self.index>=0:
            if snapshot!=self.pending:
                self.finish(PARTIAL,self.issues['changed'])
            return
        if snapshot!=self.pending:
            self.pending=snapshot
            self.notes=[]
            self.status='正在核对最近视频' if items[0].get('source')=='recent' else '正在核对已发布'+self.noun
            self.reason=''
            return
        if not self.notes:
            self.notes=[dict(r,slot=secrets.token_hex(10)) for r in items]
        times=[r['published'] for r in items]
        if self.mode=='latest' and snapshot[1] and all(times):
            dates=[datetime.fromisoformat(t) for t in times]
            n=dates.index(max(dates))
            # A minute-only stamp may tie a more precise time in that minute.
            if all(i==n or times[i][:16]!=times[n][:16] or
                   (len(times[i])==len(times[n])==19 and dates[i]!=dates[n]) for i in range(len(times))):
                self.by_date=True
                self.choose(n)
                return
        self.status='请选择'+self.noun
        self.reason='请选择要获取评论的'+self.noun+'。可在后台翻页或滚动后再选。'
        if self.mode=='latest':
            issues={'first':'当前可能不在第一页','unfiltered':'后台存在筛选条件','sort':'无法确认后台排序',
                    'dated':'发布时间不完整','unique':self.noun+'发布时间并列','ordered':self.noun+'顺序与发布时间不一致',
                    'complete':'有未能核对的'+self.noun,'covered':'无法核对全部发布时间','evidence':'缺少排序依据'}
            hint=next((v for k,v in issues.items() if checks.get(k) is False),'不能唯一确认最新'+self.noun)
            self.reason=hint+'，请从已发布列表中选择。'

    def accept(self,desk,p):
        if self.finished:return
        self.last=time.monotonic()
        phase=p.get('status')
        if not self.bound and phase in self.issues:
            return self.finish(PARTIAL,self.issues[phase])
        if phase in ('login','access','minimized','closed','error','unavailable','other','legacy','retry'):
            if self.index<0:
                self.notes=[]
                self.pending=None
            if phase=='legacy':
                if self.site=='wxv':
                    return self.finish(PARTIAL,'当前助手版本过旧。点「连接或更新助手」，在扩展管理页重新加载「阿木客服 · 浏览器助手」，确认版本为 '+version()+' 后重试。')
                return self.finish(PARTIAL,'当前助手版本过旧。点「连接或更新助手」，在扩展管理页重新加载后再试。')
            return super().accept(desk,p)
        if self.paused_at is not None:
            elapsed=self.last-self.paused_at
            self.begun+=elapsed
            self.turn.pending={k:(n,t+elapsed) for k,(n,t) in self.turn.pending.items()}
            self.paused_at=None
            self.reason=''
        if self.bound:
            if phase=='reading':
                if p.get('item')!=self.spec['item']:return self.finish(PARTIAL,self.noun+'已切换，停止读取。')
                p=dict(p,title=self.title or p.get('title',''))
            return super().accept(desk,p)
        if phase=='empty':return self.finish(PARTIAL,'当前登录账号没有可见的已发布'+self.noun+'，请核对账号。')
        if phase=='catalog':
            self.idle=0
            return self.catalog(p)
        if self.site=='wxv' and phase in ('loading','opening','awaitWork','awaitNote'):
            return self.open_status(phase,p.get('step'))
        if self.site=='xhs' and phase=='waitCover' and self.index>=0:
            self.status='等待点击封面'
            self.reason='未检测到详情页，浏览器可能拦截了弹窗。请在两分钟内到小红书后台，点所选笔记的封面，打开后会继续。'
            self.idle=0
            return
        if phase in ('loading','opening','awaitNote'):
            self.reason=''
            if self.index<0:self.notes,self.pending=[],None
            self.idle+=1
            self.status='正在打开小红书创作后台' if self.index<0 else '正在核对笔记详情' if phase=='awaitNote' else '正在打开笔记'
            if self.idle>=45:
                issue=p.get('step')
                if issue in ('cardDates','cardLayout'):reason=CREATOR_ISSUES['noCards']
                elif issue=='listBusy':reason='笔记列表加载超时，请检查网络，等待后台加载后再试。'
                else:reason='未识别到后台笔记，请核对登录和「已发布」列表。'+OPEN_NOTE_HINT
                if self.index>=0:reason=CREATOR_ISSUES['unreadable' if phase=='awaitNote' else 'noJump']
                self.finish(PARTIAL,reason)
            return
        if phase=='bound' and self.index>=0:
            item=p.get('item')
            expected=self.notes[self.index]
            if (isinstance(item,str) and re.fullmatch(self.item_pattern,item) and
                (expected['item']==item or (not expected['item'] and expected['title'] and p.get('title')==expected['title']
                  and sum(n['title']==expected['title'] for n in self.notes)==1)) and self.bind(p,item)):
                return self.complete_binding(desk,item)
            return self.finish(PARTIAL,self.issues['mismatch'])
        self.finish(PARTIAL,self.issues['uncertain'])

    def complete_binding(self,desk,item):
        self.item=self.site+':'+item
        self.bound=True
        self.index_existing(desk)
        self.status='已确认'+self.noun+'，正在获取'
        self.reason=''
        self.idle=0

    def bind(self,packet,item):
        self.spec=work_url('https://www.xiaohongshu.com/explore/'+item)
        return True


class ChannelsJob(CreatorJob):
    """Use the same stable catalogue and per-work storage as other creator jobs."""
    site='wxv'
    manager=WXV_CREATOR_URL
    noun='作品'
    item_pattern=r'[1-9][0-9]{0,23}'
    issues=WXV_ISSUES
    list_steps={
        'profileWait':'正在等首页账号资料加载',
        'management':'正在查找最近视频或作品管理入口',
        'works':'正在进入内容管理','videos':'正在进入作品管理',
        'recent':'正在切换到最近视频','recentCards':'正在识别最近视频',
        'recentLabels':'正在核对最近视频标签','multipleLists':'发现多个作品列表',
        'frameUnavailable':'暂时无法读取内嵌页面',
        'published':'正在切换到已发表作品','cards':'正在等待作品列表','listBusy':'正在加载作品列表'}
    manager_steps={
        'managerLoading':('正在加载评论管理','请保持「评论管理」打开，等待左侧视频列表和右侧评论区加载。'),
        'managerMatch':('正在核对左侧作品','正在按标题和发布时间查找视频。确认唯一匹配后会自动选中。'),
        'managerOpening':('等待评论区打开','已点击左侧作品，正在等待右侧显示评论。请保持页面打开，无需重复点击。'),
        'managerManual':('请手动选中视频','请在「评论管理」左侧点击{target}的标题。右侧显示评论后会继续核对。'),
        'managerAmbiguous':('请核对目标视频','无法唯一确定视频。请核对发布时间，在「评论管理」左侧手动选择{target}。'),
        'managerSelect':('等待选中作品','请在「评论管理」左侧选择上方作品。右侧标题和发布时间与所选作品一致后继续核对。'),
        'managerLocal':('正在核对本地作品','已找到对应视频，正在复核账号、完整标题和发布时间。'),
        'managerAccount':('需要核对账号','已找到作品，首页未识别到完整的视频号 ID。请确认首页账号资料已显示，再重新获取。'),
        'managerEvidence':('需要核对跨页作品','请让管理页显示视频封面和其他已发布作品，保持页面打开。'),
        'managerId':('需要核对作品','当前账号或作品信息不足，请在同一标签页打开带作品编号的独立详情。'),
        'commentRows':('等待评论内容','已打开评论区，暂未识别到可读评论。请确认「全部评论」下已显示评论或明确的空列表提示。'),
        'managerMode':('等待切换到视频','请在「评论管理」左侧点「视频」，再选中上方作品。'),
        'managerFilter':('等待切换到全部评论','请在「评论管理」右侧切到「全部评论」，保持页面打开。')}
    diag_counts=('recent','articles','dates','cards','frames','openRoots','unreadable',
                 'managerCards','matchedCards','headers','ids','commentRows','managerCount')
    diag_flags=('selectionClicks','emptyPanel','accountFound','accountMatch','coverMatch')

    def __init__(self,engine,mode):
        super().__init__(engine,mode)
        self.diag={}
        self.diag_step=''
        self.manager_count=None
        self.owner_key=''
        self.local_identity=self.local_ready=self.auth_interrupted=False
        self.proof_wait=0

    def local_key_for_choice(self):
        # This namespace is deliberately disjoint from platform numbers.
        # Minute precision is shared by the home and management lists.
        note=self.notes[self.index]
        if not self.owner_key or note.get('source')!='recent' or not note['published']:return ''
        title=' '.join(unicodedata.normalize('NFC',note['title']).replace('\u200b','').replace('\ufeff','').split())
        if not title or title.endswith(('…','...')):return ''
        parts=['wxv-work-v1',self.owner_key,title,note['published'][:16]]
        return 'local-'+hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()

    def verified_evidence(self):
        d=self.diag
        return (d.get('accountFound')==1 and d.get('matchedCards')==1 and d.get('headers')==1
                and d.get('emptyPanel')==0 and d.get('ids')==0 and
                (d.get('accountMatch')==1 or d.get('coverMatch')==1 or d.get('relatedMatches',0)>=2))

    def complete_binding(self,desk,item):
        # Retain the original storage key if a numeric ID becomes available
        # later (or disappears). Never rewrite comments, replies or knowledge.
        scope=self.local_key_for_choice()
        storage=item
        if scope:
            db=desk.conn
            native=None if self.local_identity else item
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS wxv_work_links(
                    scope TEXT PRIMARY KEY,native TEXT UNIQUE,storage TEXT NOT NULL)""")
                known=db.execute('SELECT native,storage FROM wxv_work_links WHERE scope=?',(scope,)).fetchone()
                if native:
                    old=db.execute('SELECT scope FROM wxv_work_links WHERE native=?',(native,)).fetchone()
                    if (old and old[0]!=scope) or (known and known[0] and known[0]!=native):
                        return self.finish(PARTIAL,'本地作品记录与平台编号冲突。请核对当前账号和作品，未合并评论。')
                if known:
                    storage=known[1]
                    if storage not in (scope,known[0]):
                        return self.finish(PARTIAL,'本地作品记录无法核实，请核对来源。')
                    if native and not known[0]:
                        exists=db.execute("SELECT 1 FROM comments WHERE account='视频号网页' AND vid=? LIMIT 1",
                                          ('wxv:'+native,)).fetchone()
                        if exists:return self.finish(PARTIAL,'本地标识和平台编号已有不同记录，未自动合并。')
                        db.execute('UPDATE wxv_work_links SET native=? WHERE scope=? AND native IS NULL',(native,scope))
                else:
                    db.execute('INSERT INTO wxv_work_links(scope,native,storage) VALUES(?,?,?)',(scope,native,storage))
        super().complete_binding(desk,storage)

    def accept(self,desk,p):
        if self.finished:return
        # Keep only the latest structural counts on this job, never the raw
        # page, frame URLs or arbitrary diagnostic fields from the extension.
        diag=p.get('diag')
        if isinstance(diag,dict):
            self.diag={k:diag[k] for k in self.diag_counts if type(diag.get(k)) is int and 0<=diag[k]<=1000000}
            self.diag.update({k:diag[k] for k in self.diag_flags if type(diag.get(k)) is int and diag[k] in (0,1)})
            if type(diag.get('relatedMatches')) is int and 0<=diag['relatedMatches']<=300:
                self.diag['relatedMatches']=diag['relatedMatches']
        phase=p.get('status')
        if phase=='accountChanged':
            return self.finish(PARTIAL,self.issues['accountChanged'])
        if not self.bound and phase=='catalog':
            owner=p.get('ownerKey','')
            if (not isinstance(owner,str) or owner and not re.fullmatch('[a-f0-9]{64}',owner)
                    or self.owner_key and self.owner_key!=owner):
                return self.finish(PARTIAL,self.issues['accountChanged'])
            if owner!=self.owner_key:
                if self.index>=0:return self.finish(PARTIAL,self.issues['accountChanged'])
                self.notes,self.pending=[],None
            self.owner_key=owner
        if not self.bound and phase=='bound':
            if p.get('ownerKey','')!=self.owner_key:return self.finish(PARTIAL,self.issues['accountChanged'])
            if p.get('localMatch') is True:
                if self.index<0:return self.finish(PARTIAL,self.issues['uncertain'])
                note=self.notes[self.index]
                scope=self.local_key_for_choice()
                if (not scope or note['item'] or p.get('item')!='' or p.get('link')!='' or
                    p.get('title')!=note['title'] or p.get('published')!=note['published'] or
                    sum(n['title']==note['title'] for n in self.notes)!=1 or
                    not self.local_ready or not isinstance(diag,dict) or not self.verified_evidence() or
                    not self.bind(p,scope)):
                    return self.finish(PARTIAL,self.issues['uncertain'])
                self.local_identity=True
                self.diag_step='managerLocal'
                return self.complete_binding(desk,scope)
        if not self.bound:
            self.local_ready=(phase=='awaitWork' and p.get('step')=='managerLocal' and
                              isinstance(diag,dict) and self.verified_evidence())
        if self.bound and self.local_identity and phase=='reading':
            if (p.get('reader')!=2 or p.get('localMatch') is not True or not isinstance(diag,dict)
                or not self.verified_evidence()):
                return self.finish(PARTIAL,'本地作品核对信息已变化，已停止读取。')
        if self.index>=0 and phase=='login' and self.owner_key:
            self.auth_interrupted=True
        if self.auth_interrupted and phase not in ('login','closed','minimized','access','error','retry'):
            return self.finish(PARTIAL,'登录状态已改变，请在完成登录后重新获取，以便核实视频号账号。')
        if p.get('status')=='managerUnsupported':
            self.diag_step='managerUnsupported'
            return self.finish(PARTIAL,self.issues['managerUnsupported'])
        waiting=self.bound and p.get('status')=='loading' and p.get('step')=='commentRows' and p.get('reader')==2
        super().accept(desk,p)
        if waiting:
            self.diag_step='commentRows'
            status,hint=self.manager_steps['commentRows']
            if self.finished:self.reason='等待评论内容超时。'+hint
            else:self.status,self.reason=status,hint

    def state(self):
        out=super().state()
        if self.local_identity and self.bound:out['readItem']=self.spec['item']
        if not self.bound and self.index<0 and self.idle>=5 and self.paused_at is None:
            # 40 remaining polls at 3 s give time for a manual tab switch.
            out['delay']=3000
        return out

    def catalog(self,p):
        super().catalog(p)
        if self.finished or not self.notes:return
        # Counts can change between polls. Keep them out of the stable list
        # identity and never use them as the verified comment panel total.
        for note,row in zip(self.notes,p['notes']):
            count=row.get('commentCount')
            if note.get('source')=='recent' and type(count) is int and 0<=count<=100000000:
                note['commentCount']=count
        if self.index<0 and self.mode=='choose' and self.notes[0].get('source')=='recent':
            self.reason='请选择要获取评论的最近视频。卡片数量仅供参考，打开评论区后再核对。'

    def view(self):
        out=super().view()
        if (self.diag and self.reason and
            (self.status==PARTIAL or (not self.finished and not self.bound and (self.index>=0 or not self.notes)))):
            out.update(diag=self.diag.copy(),diagStep=self.diag_step)
        if self.local_identity and self.bound:out['localIdentity']=True
        if self.manager_count is not None:out['managerCount']=self.manager_count
        if self.index>=0:
            picked=self.notes[self.index]
            if picked.get('source')=='recent':
                out.update(source='recent',commentCount=picked.get('commentCount'))
        return out

    def finish(self,status,reason):
        super().finish(status,reason)
        if self.status not in (DONE,PARTIAL) or not self.bound:return
        counts=[('最近视频卡片',self.notes[self.index].get('commentCount')),('评论管理',self.manager_count),('评论区',self.total)]
        # Different counters may refresh at different times. Keep the verified
        # work and records, but never declare a complete read on conflicting totals.
        if len({n for _,n in counts if n is not None})>1:
            details='，'.join('%s显示 %d 条'%(label,n) for label,n in counts if n is not None)
            note=details+'，数量不一致。请核对统计范围和更新时间。'
            self.reason=note if self.status==DONE else self.reason+' '+note
            self.status=PARTIAL

    def open_status(self,phase,step):
        if not isinstance(step,str):step=''
        self.idle+=1
        if self.index<0:
            self.notes,self.pending=[],None
            if step in self.list_steps:self.diag_step=step
            self.status=self.list_steps.get(step,'正在进入视频号助手')
            self.reason={
                'profileWait':'已看到最近视频，正在核对首页的视频号 ID，请保持页面打开。',
                'management':'请在刚打开的视频号助手中点「最近视频」，或进入作品管理的已发表列表，识别后自动继续。',
                'recent':'请在当前视频号助手首页点「最近视频」，切换后自动继续。',
                'recentLabels':'请点「最近视频」，让视频标题和发布时间同时显示。',
                'recentCards':'请确认「最近视频」下能看到标题和发布时间。也可在本页进入作品管理。',
                'multipleLists':'暂时无法确定要读取哪个列表。请在当前页打开作品管理，只保留一个已发表视频列表。',
                'frameUnavailable':'当前内嵌页不可读。请在同一标签页进入作品管理，打开已发表视频列表。',
            }.get(step,'请保持视频号助手打开，等待「最近视频」或已发表作品列表加载。')
            if self.idle>=45:
                if step=='management':reason='未找到「最近视频」或作品管理入口，请核对视频号助手首页后重试。'
                elif step in ('recent','recentCards','recentLabels'):reason='未能识别「最近视频」列表。请确认能看到标题和发布时间，或打开作品详情后点「选择已打开的作品」。'
                elif step=='multipleLists':reason='检测到多个作品列表，无法确认评论归属。请只打开一个已发表视频列表后重试。'
                elif step=='frameUnavailable':reason='视频号助手的内嵌页不可读。请打开作品独立详情后点「选择已打开的作品」。'
                else:reason=self.issues['noCards']
                self.finish(PARTIAL,reason)
        else:
            if step in self.manager_steps:
                self.diag_step=step
                self.status,self.reason=self.manager_steps[step]
                self.proof_wait=self.proof_wait+1 if step in ('managerAccount','managerEvidence','managerId') else 0
                if self.proof_wait>=10:
                    return self.finish(PARTIAL,self.reason+' 无法核实本地作品，未导入任何评论。')
                if step in ('managerManual','managerAmbiguous'):
                    title=' '.join(self.notes[self.index]['title'].split())
                    self.reason=self.reason.format(target='《'+title+'》' if title else '上方作品')
                if self.idle>=220:
                    if step in ('managerMatch','managerOpening','managerManual','managerAmbiguous'):
                        self.finish(PARTIAL,'等待选中视频超时。请重新获取，若右侧仍为空，请在「评论管理」左侧点击目标视频标题。')
                    else:self.finish(PARTIAL,'等待超时。'+self.reason+' 请重新获取。')
                return
            self.diag_step=step if step in ('manual','unbound') else 'detail'
            recent=self.notes[self.index].get('source')=='recent'
            self.status='正在核对作品和评论区'
            self.reason='已选中作品。若未自动显示评论，请在视频号助手中打开该作品的评论。'
            if step=='manual':
                self.status='等待打开评论'
                self.reason='请保持页面打开。若未进入「评论管理」，可点「最近视频」中该作品的评论气泡，或进入「评论管理」选择对应视频。'
            elif step=='unbound':
                self.reason='暂未核实作品编号，请打开所选作品的独立详情和评论区。'
            if self.idle>=(220 if recent or step=='manual' else 45):
                reason=self.issues['unbound' if step=='unbound' else 'noPanel']
                if step=='manual':reason='等待打开评论超时。请重新获取，在「评论管理」选择该视频，或点击对应评论气泡。'
                self.finish(PARTIAL,reason)

    def bind(self,packet,item):
        # A dashboard drawer may have a stable work ID without a public URL.
        # Never invent a permalink or save the creator's private URL.
        link=packet.get('link','')
        if link:
            try:spec=work_url(link)
            except ValueError:return False
            if spec['platform']!='wxv' or spec['item']!=item or spec['canonical']!=link:return False
            self.spec=spec
        else:
            self.spec=dict(platform=self.site,item=item,url='',canonical='',creator=True)
        count=packet.get('managerCount')
        if type(count) is int and 0<=count<=100000000:self.manager_count=count
        self.diag_step='detail'
        return True


class Bridge:
    """One ephemeral loopback endpoint per external work. No listener in built-in mode."""
    def __init__(self, job, secret):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        lock = threading.Lock()
        base = '/amu-v1/'+secrets.token_hex(24)
        session = secrets.token_hex(32)
        used = False
        def mac(text):
            return hmac.new(secret.encode('ascii'),text.encode('utf8'),hashlib.sha256).hexdigest()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def setup(self):
                super().setup()
                self.connection.settimeout(6)
            def reply(self, obj, html=False):
                data = (obj if html else json.dumps(obj)).encode('utf8')
                self.send_response(200)
                self.send_header('Content-Type', ('text/html' if html else 'application/json')+'; charset=utf-8')
                self.send_header('Content-Length',str(len(data)))
                self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; style-src 'unsafe-inline'")
                self.end_headers()
                self.wfile.write(data)
            def valid(self):
                return self.headers.get('Host')==host and self.path==base and not job.finished
            def do_GET(self):
                if not self.valid():
                    return self.send_error(404)
                self.reply('<!doctype html><meta charset=utf-8><title>阿木客服 · 连接浏览器</title>'
                    '<main style="font:16px/1.9 Microsoft YaHei;color:#245547;margin:12vh auto;max-width:550px">'
                    '<h2>正在连接阿木客服…</h2>连接成功后将自动跳转。若停留在这里，请查看客户端的获取进度。'
                    '<p style="background:#fff2d9;color:#814300;padding:12px"><b>若客户端提示助手版本过旧，请关闭此页。</b><br>'
                    '在当前浏览器的扩展管理页重新加载「阿木客服 · 浏览器助手」，确认版本为 '+version()+' 后，回客户端重新获取。</p>'
                    '首次使用请在客户端点「连接或更新助手」，按提示加载助手。</main>',True)
            def do_POST(self):
                nonlocal used
                if not self.valid() or not re.fullmatch('chrome-extension://[a-p]{32}',self.headers.get('Origin','')):
                    return self.send_error(403)
                length = self.headers.get('Content-Length','')
                if not length.isdigit() or not 0<int(length)<=10000000:
                    return self.send_error(400)
                try:
                    data=json.loads(self.rfile.read(int(length)))
                    if not isinstance(data,dict):
                        return self.send_error(400)
                    nonce = data.get('nonce')
                    if isinstance(nonce,str) and re.fullmatch('[a-f0-9]{64}',nonce):
                        with lock:
                            if used or not hmac.compare_digest(mac('hello:'+address+':'+nonce),str(data.get('proof',''))):
                                return self.send_error(403)
                            used=True
                        if ((isinstance(job,LatestJob) and data.get('latest')!=1)
                                or (job.platform!='dy' and data.get('sites')!=1)
                                or (job.platform=='bili' and data.get('biliAuthor')!=1)
                                or (isinstance(job,ChannelsJob) and data.get('wxvCreator')!=7)
                                or (isinstance(job,CreatorJob) and job.platform=='xhs' and data.get('creator')!=2)):
                            job.inbox.put(({'status':'legacy'},None),timeout=2)
                            return self.send_error(409)
                        sites={k:WEB_SITES[k]['host'] for k in job.spec.get('selected',[job.platform])}
                        if isinstance(job,CreatorJob) and job.platform=='xhs':sites['creator']=CREATOR_HOST
                        info = json.dumps(dict(spec=job.spec, sites=sites, known=list(job.prior), session=session),ensure_ascii=True)
                        return self.reply(dict(info=info,proof=mac(nonce+':'+info)))
                    if not used or not hmac.compare_digest(session,self.headers.get('X-Amu','')):
                        return self.send_error(403)
                    future=concurrent.futures.Future()
                    job.inbox.put((data,future),timeout=2)
                    return self.reply(future.result(timeout=24))
                except (ValueError,TypeError,TimeoutError,OSError,Full):
                    self.send_error(400)
        self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        host='127.0.0.1:'+str(self.http.server_port)
        address=self.address='http://'+host+base
        threading.Thread(target=self.http.serve_forever, args=(0.1,),daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()


class Tasks:
    def __init__(self):
        self.jobs=[]
        self.log=None

    def latest(self,desk,op,p):
        if desk.demo:raise ValueError('示例模式不进行自动获取。')
        if self.log is None:self.log=LatestLog(desk)
        log=self.log
        active=next((j for j in self.jobs if j.platform=='dy' and not j.finished),None)
        def reply():
            result=dict(log.snapshot(),jobs=[j.view() for j in self.jobs])
            if op=='latest.startup' and log.interrupted:
                result['interrupted']=[j for j in result['recent'] if j.get('key') in log.interrupted]
                log.interrupted.clear()
            return result
        if op=='latest.status':return reply()
        if op=='latest.config':
            if active:raise ValueError('请先结束当前抖音任务。')
            log.save(p)
            self.jobs=[j for j in self.jobs if not isinstance(j,LatestJob)]
            return reply()
        if op not in ('latest.startup','latest.manual'):raise ValueError('未知获取命令。')
        automatic=op=='latest.startup'
        cfg=log.settings()
        if automatic:
            if log.launched:return reply()
            log.launched=True
            if not cfg['enabled'] or not cfg['owner'] or active:return reply()
            with log.db:
                due=log.initialize_clock(cfg)
            if due is None or time.time()<due:return reply()
        if not cfg['owner']:raise ValueError('请先设置本人抖音号。')
        if active:
            if isinstance(active,LatestJob) and active.status in ('等待连接','等待切换账号'):
                active.finish(STOP,'连接已重启，保留本次已读数据。')
            else:raise ValueError('抖音正在获取中，请等待当前任务结束。')
        self.jobs=[j for j in self.jobs if not isinstance(j,LatestJob)]
        task=LatestJob(log,cfg,automatic)
        self.jobs.append(task)
        task.start(desk)
        return reply()


    def busy(self):
        return any(not j.finished for j in self.jobs)

    def close(self):
        for j in self.jobs:
            if not j.finished:
                j.finish(STOP,'保留已读取的评论。')

    def call(self,desk,op,p):
        if desk.demo:
            raise ValueError('请先退出示例。')
        if op.startswith('latest.'):return self.latest(desk,op,p)
        if op=='web.setup':
            engine=p.get('engine')
            if engine not in BROWSERS:
                raise ValueError('请选择 Chrome 或 Edge。')
            exe=executable(engine)
            addon,_=prepare(desk)
            subprocess.Popen([exe,BROWSERS[engine][1]])
            return str(addon)
        if op=='web.tabs':
            engine=p.get('engine')
            if engine not in BROWSERS:
                raise ValueError('请选择 Chrome 或 Edge。')
            if any(not j.finished and j.platform=='tabs' for j in self.jobs):
                raise ValueError('正在读取作品列表。')
            self.jobs=[j for j in self.jobs if j.platform!='tabs']
            selected=selected_sites(p.get('selected',list(WEB_SITES)))
            task=Job(dict(platform='tabs',item='list',canonical='',url='',selected=selected),engine)
            self.jobs.append(task)
            task.start(desk)
            return [j.view() for j in self.jobs]
        if op=='web.notes':
            engine,mode=p.get('engine'),p.get('mode','latest')
            platform=p.get('platform','xhs')
            if platform not in ('wxv','xhs'):raise ValueError('该平台暂不支持从创作者后台选择作品。')
            if engine not in BROWSERS or mode not in ('latest','choose'):raise ValueError('请使用 Chrome 或 Edge 连接创作者后台。')
            if any(j.platform==platform and not j.finished for j in self.jobs):raise ValueError(PLATFORMS[platform]+'已有任务，请先完成或停止。')
            if sum(not j.finished for j in self.jobs)>=30:raise ValueError('请等待已有任务完成。')
            self.jobs=[j for j in self.jobs if not j.finished or j.platform not in ('tabs',platform)]
            self.jobs.append((ChannelsJob if platform=='wxv' else CreatorJob)(engine,mode))
        elif op=='web.pick':
            job=next((j for j in self.jobs if isinstance(j,CreatorJob) and j.key==p.get('key')),None)
            if not job:raise ValueError('作品列表已失效，请重新选择。')
            job.pick(p.get('slot'))
        elif op=='web.start':
            engine=p.get('engine')
            if engine not in ('builtin',*BROWSERS):
                raise ValueError('请选择浏览器。')
            works=parse_works(p.get('text',''),p.get('selected',[]))
            if engine=='builtin' and any(not WEB_SITES[w['platform']]['builtin'] for w in works):
                raise ValueError('所选平台需要使用 Chrome 或 Edge 和浏览器助手。')
            if any(w['platform']=='dy' for w in works) and any(isinstance(j,LatestJob) and not j.finished for j in self.jobs):
                raise ValueError('最新作品正在核对，请完成后再添加其他抖音作品。')
            for job in self.jobs:
                if isinstance(job,CreatorJob) and not job.finished and any(w['platform']==job.platform for w in works):
                    raise ValueError(PLATFORMS[job.platform]+'后台任务尚未结束，请先完成或停止。')
            existing={j.item for j in self.jobs if not j.finished}
            jobs=[Job(w,engine) for w in works]
            jobs=[j for j in jobs if j.item not in existing]
            if not jobs:
                raise ValueError('这些作品已在获取中。')
            if len(existing)+len(jobs)>30:
                raise ValueError('同时排队的作品不能超过 30 条。')
            run=secrets.token_hex(16)
            for j in jobs:j.run=run
            # Retain other platforms' reports when starting a new batch.
            sites={j.platform for j in jobs}
            self.jobs=[j for j in self.jobs if not j.finished or (j.platform not in sites and j.platform!='tabs')]+jobs
        elif op=='web.retry':
            for job in self.jobs:
                if job.key==p.get('key') and not job.finished and job.turn.phase=='assist':
                    job.turn.retry()
                    job.status='重新展开回复'
                    job.reason=''
        elif op=='web.stop':
            for job in self.jobs:
                if not job.finished and job.key==p.get('key'):
                    job.finish(STOP,'保留已读取的评论。')
        elif op=='web.poll':
            for job in self.jobs:
                job.tick(desk)
        else:
            raise ValueError('未知任务。')
        active={j.platform for j in self.jobs if j.started and not j.finished and j.platform!='tabs'}
        for j in self.jobs:
            if not j.started and not j.finished and len(active)<LIMIT and j.platform not in active:
                if j.platform=='dy' and not isinstance(j,LatestJob):
                    if self.log is None:self.log=LatestLog(desk)
                    self.log.note_manual_work()
                j.start(desk)
                if not j.finished:
                    active.add(j.platform)
        return [j.view() for j in self.jobs]
