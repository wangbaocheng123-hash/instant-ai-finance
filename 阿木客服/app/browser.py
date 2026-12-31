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
from datetime import datetime
from urllib.parse import urlsplit, parse_qs, urlencode

HERE = Path(__file__).resolve().parent
PLATFORMS = {'dy': '抖音', 'xhs': '小红书', 'tabs':'已打开的作品'}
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
    error = '请使用浏览器中打开的抖音作品或小红书笔记完整网址。'
    if len(value) > 4096 or '\\' in value or any(ord(x) < 32 for x in value):
        raise ValueError(error)
    u = urlsplit(value)
    if u.scheme != 'https' or u.netloc != u.hostname:
        raise ValueError(error)
    query = parse_qs(u.query)
    if u.hostname == 'www.douyin.com':
        m = re.fullmatch(r'/(video|note)/(\d{5,24})/?', u.path)
        modal = (query.get('modal_id') or [''])[0]
        if re.fullmatch(r'\d{5,24}', modal):
            kind, item = 'video', modal
        elif m:
            kind, item = m.groups()
        else:
            raise ValueError(error)
        url = 'https://www.douyin.com/'+kind+'/'+item
        return dict(platform='dy', item=item, canonical=url, url=url)
    if u.hostname == 'www.xiaohongshu.com':
        m = re.fullmatch(r'/(?:explore|discovery/item|search_result)/([a-fA-F0-9]{16,32})/?', u.path)
        if m:
            item = m[1]
            url = 'https://www.xiaohongshu.com/explore/'+item
            qs = urlencode({k:query[k][0] for k in ('xsec_token','xsec_source') if query.get(k)})
            return dict(platform='xhs', item=item, canonical=url, url=url+('?' + qs if qs else ''))
    raise ValueError(error)


def parse_works(text, selected):
    urls = re.findall(r'https?://[^\s，。；、“”<>"]+', text)
    if not urls or len(urls)>30:
        raise ValueError('每次请提供 1 到 30 条完整作品链接。')
    works = {}
    for url in urls:
        w = work_url(url.rstrip(')）】,;'))
        if w['platform'] in selected:
            works[w['canonical']] = w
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
    manifest = dict(manifest_version=3, name='阿木客服 · 浏览器助手',
        description='仅响应本机阿木客服发起的作品任务，读取网页评论和回复。', version=version(),
        permissions=['scripting'],
        host_permissions=['https://www.douyin.com/*','https://www.xiaohongshu.com/*','http://127.0.0.1/*'],
        background={'service_worker':'worker.js'},
        content_scripts=[dict(matches=['http://127.0.0.1/amu-v1/*'], js=['launch.js'])])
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
        self.run = self.key
        self.prior = {}
        self.registered = False
        self.discovered = []
        self.stats = dict(added=0, duplicate=0, skipped=0, main=0, replies=0, approximate=0)
        self.total = None
        self.title = ''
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
                    url=self.spec['canonical'], total=self.total, status=self.status, reason=self.reason,
                    finished=self.finished, works=self.discovered, groups=self.turn.left,
                    confirmed=self.turn.confirmed, retry=self.turn.phase=='assist' and not self.finished,
                    **self.stats)

    def index_existing(self,desk):
        if self.platform=='tabs' or not self.spec.get('canonical'):return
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
        batch, pending = [], {}
        if not isinstance(records,list) or len(records)>MAX_ROWS:
            raise ValueError('单页内容超出范围。')
        if not self.registered:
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
            if key in self.seen or key in pending:
                if (self.seen.get(key) or pending.get(key)) != stamp:
                    self.bad_keys.add(key)
                    self.invalid = len(self.bad_keys)
                continue
            if parent and parent not in self.seen and parent not in pending:
                self.bad_keys.add(key)
                self.invalid = len(self.bad_keys)
                continue
            pending[key] = stamp
            batch.append(dict(name=name,body=body,cid=key,parent=parent,uid=row.get('uid','')[:300],
                published=row.get('published','')[:50],likes=row.get('likes',0),mine=row.get('mine') is True))
        if not batch:
            return 0
        label = PLATFORMS[self.platform]
        cfg = dict(account=label+'网页',item=self.item,title=label+' · '+(self.title or self.spec['item']),
                   url=self.spec['canonical'])
        res = desk.ingest(batch,cfg,label+'浏览器',run=self.run)
        for k in ('added','duplicate','skipped'):
            self.stats[k] += res[k]
        self.seen.update(pending)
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
                    url=work_url(tab['url'])['canonical']
                    found[url]=dict(url=url,title=str(tab['title'])[:90])
                except (KeyError,ValueError):
                    continue
            self.discovered=list(found.values())
            self.finish('已连接','已找到 '+str(len(found))+' 个作品。')
            return
        if phase in ('closed','error','unavailable'):
            self.finish(PARTIAL,{'closed':'窗口已关闭','error':'网页无法读取，请检查浏览器或重新获取','unavailable':'作品不可用，请核对链接'}[phase])
            return
        if phase == 'other':
            self.finish(PARTIAL,'浏览器已切换作品，已停止以免混入其他评论。')
            return
        if phase == 'opening':
            self.opened = True
        if phase == 'login':
            self.status = LOGIN
            self.idle = 0
        if phase in ('login','reading'):
            if phase=='reading' and not isinstance(packet.get('groups'),list):
                self.finish(PARTIAL,'仍在使用旧版助手。请在扩展管理页重新加载「阿木客服 · 浏览器助手」，再获取一次。')
                return
            if packet.get('title'):
                self.title = packet['title'][:140]
            if type(packet.get('total')) is int and 0<=packet['total']<=100000000:
                self.total = packet['total']
            self.invalid_seen = int(packet.get('invalid',0))
            fresh = self.ingest(desk,packet.get('rows',[]))
            if phase=='login':
                return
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
                self.finish(PARTIAL,'未找到评论区，请核对登录与作品链接。')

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
        if status==DONE and (self.step!='read' or not self.published or self.total is None
                or len(self.seen)!=self.total or self.turn.left or self.invalid or self.invalid_seen
                or self.stats['skipped'] or self.stats['added']+self.stats['duplicate']!=self.total):
            status,reason=PARTIAL,'尚未核实全部评论，已保存读取结果。'
        if status==DONE:
            # Verify only the IDs read by this run, never the historical total.
            stored={cid:parent for cid,parent in self.log.db.execute(
                'SELECT cid,parent FROM comments WHERE account=? AND row_group(account,vid,source,url)=row_group(account,?,source,url)',('抖音网页',self.item))}
            if any(stored.get(key)!=stamp[0] for key,stamp in self.seen.items()):
                status,reason=PARTIAL,'已读编号或回复归属与本机记录不符，请核对。'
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
            if type(p.get('total')) is not int or not 0<=p['total']<=100000000:
                self.total=None
            if p.get('total')==0 and not p.get('empty') and not p.get('rows'):
                self.total=None
                p=dict(p,total=None)
            if p.get('total')!=self.total:
                self.turn.quiet=0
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
                    '<main style="font:16px/1.9 Microsoft YaHei;color:#245547;margin:12vh auto;width:550px">'
                    '<h2>正在连接阿木客服…</h2>助手连接后将自动打开作品。<br>'
                    '若页面停留在这里，请回阿木客服选择「连接助手」，按提示在当前浏览器加载助手后重新获取。</main>',True)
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
                        if isinstance(job,LatestJob) and data.get('latest')!=1:
                            job.inbox.put(({'status':'legacy'},None),timeout=2)
                            return self.send_error(409)
                        info = json.dumps(dict(spec=job.spec, session=session),ensure_ascii=True)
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
            return dict(log.snapshot(),jobs=[j.view() for j in self.jobs])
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
            task=Job(dict(platform='tabs',item='list',canonical='',url=''),engine)
            self.jobs.append(task)
            task.start(desk)
            return [j.view() for j in self.jobs]
        if op=='web.start':
            engine=p.get('engine')
            if engine not in ('builtin',*BROWSERS):
                raise ValueError('请选择浏览器。')
            works=parse_works(p.get('text',''),p.get('selected',[]))
            if any(w['platform']=='dy' for w in works) and any(isinstance(j,LatestJob) and not j.finished for j in self.jobs):
                raise ValueError('最新作品正在核对，请完成后再添加其他抖音作品。')
            existing={j.item for j in self.jobs if not j.finished}
            jobs=[Job(w,engine) for w in works]
            jobs=[j for j in jobs if j.item not in existing]
            if not jobs:
                raise ValueError('这些作品已在获取中。')
            if len(existing)+len(jobs)>30:
                raise ValueError('同时排队的作品不能超过 30 条。')
            run=secrets.token_hex(16)
            for j in jobs:j.run=run
            self.jobs=[j for j in self.jobs if not j.finished]+jobs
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
