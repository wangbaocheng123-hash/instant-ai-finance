import sys, os, io, re, csv, time, json, sqlite3, hashlib, subprocess, traceback, tempfile, base64
import zipfile, shutil, stat
from pathlib import Path
from datetime import datetime, timedelta
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from formats import PLATFORM_GROUPS, PLATFORMS, WORK_PREFIXES, NEW_PREFIXES, platform_of, import_scope, import_record
from intent import reply_evidence, inquiry_topic, technical_question
from formats import normal, parse, safeurl, date_text, ocrlines
from intent import LABELS, classify, draft, norm, query
from intent import KB_CATEGORIES, AnswerIndex, WOOD_KIND, question_key
import connect, browser, secrets
from collections import Counter
VER=browser.version()
def now():return datetime.now().strftime('%Y-%m-%d %H:%M:%S')
def stamp():return datetime.now().strftime('%Y%m%d-%H%M%S-%f')
def clean(x):return str(x or '').replace('\x00','').strip()
def digest(s):return hashlib.sha256(json.dumps(s,ensure_ascii=False).encode()).hexdigest()
def rows(db,sql,*values):return [dict(r) for r in db.execute(sql,values)]
def must(ok,msg):
    if not ok:raise ValueError(msg)

BILI_AUTHOR_SCHEMA="""
CREATE TABLE IF NOT EXISTS bili_authors(
  ref INTEGER PRIMARY KEY REFERENCES comments(id),uid TEXT NOT NULL,verified TEXT NOT NULL);
CREATE TEMP VIEW IF NOT EXISTS visible_comments AS
  SELECT c.*,CASE WHEN b.ref IS NOT NULL THEN '8' ELSE c.tags END AS display_tags
  FROM comments c LEFT JOIN bili_authors b ON b.ref=c.id AND b.uid=c.uid;
"""

DEMO=[
('小山竹','爷爷，鲁班凳多少钱一个？想买两个送家里人。'),
('木头人','鲁班凳能按家里餐桌的尺寸定制吗？'),
('青溪','可以拍一期慢动作的榫卯教程吗？我也想学。'),
('老周','上周买的凳子还没发货，帮我查一下。'),
('晴天','鲁班凳用的是什么木头？大概能承重多少？'),
('小山竹','哪里可以买鲁班凳，求个链接！'),
('山茶','爷爷手艺真好，看得停不下来。'),
('周末手作','想邀请爷爷来做一次非遗木工分享，有合作机会吗？'),
('木木','我不想买，只想学怎么做，有图纸吗？'),
('云朵','这个鲁班锁怎么买？能拍一期拆解教程吗？'),
]
def canonical_vid(platform,vid):
    if platform in ('dy','xhs') and vid and not vid.startswith(platform+':'):
        if vid.startswith('https://'):
            try:vid=browser.work_url(vid)['item']
            except ValueError:return vid
        return platform+':'+vid
    return vid

def group_key(platform,account,vid):
    return digest([platform,account,canonical_vid(platform,vid)])

def row_group(account,vid,source,url):
    return group_key(platform_of(dict(vid=vid,source=source,url=url)),account,vid)

def work_key(row):
    """A title alone (including an empty one) is never a work identifier."""
    vid=row['vid']
    if not vid or vid.partition(':')[2].startswith('~'):return ''
    if row.get('url') and not vid.startswith(WORK_PREFIXES):
        try:
            page=browser.work_url(row['url'])
            if vid in (page['item'],page['canonical']):
                vid=page['platform']+':'+page['item']
        except ValueError:pass
    if vid==row['title'] or vid.startswith(('http://','https://')):return ''
    # Keep the old knowledge key for an unclassified work with the same raw ID.
    platform=row.get('platform') or platform_of(row)
    if platform in NEW_PREFIXES:return digest([platform,row['account'],vid])
    return digest([row['account'],vid])


TOPIC_LABELS={'wood':'木材咨询','tech':'技术咨询','buy':'购买咨询','custom':'定制咨询',
              'product':'产品咨询','service':'售后咨询','other':'其他咨询'}

# Keep the source material separate from approved answers in SQLite.
BOOK_FOLDERS={
    '木材知识':('树种识别','木材特性','选材与保养'),
    '木工工艺':('榫卯结构','加工技法','打磨与涂装'),
    '工具知识':('手工工具','电动工具','使用与维护'),
    '作品知识':tuple(v for k,v in PLATFORMS.items() if k!='other')+('其他平台',),
    '产品知识':('产品资料','规格与价格','定制说明','使用与售后'),
    '评论回复':tuple(TOPIC_LABELS.values()),
}
BOOK_NOTES={
    '存放说明.txt':"""阿木客服 · 知识库

新收到的材料可以先放在「待整理」。整理时，打开「木工知识库」，按内容选择文件夹。
木材知识放树种照片和木材特性资料，木工工艺放图纸与做法，工具知识放工具说明。
产品知识放产品规格、报价和定制说明。评论回复按咨询类型保存常用问答。

只适用于某条作品的资料，放在「作品知识」中对应的平台下。
建议每条作品建一个文件夹，名称用「账号_作品编号_作品简称」，可放截图、用料记录和图纸。
例如观众问「这是什么木头」，请按作品核实用料，再在客户端选中该作品录入答案。

需要整理问答时，复制「知识条目模板.txt」到对应目录后填写。文件不会自动变成回复。
要在评论中使用，请在客户端「木工知识库」录入、核对适用范围并启用。

在「数据与版本」中点「立即备份」可保存数据库和本目录。换电脑点「生成迁移包」，完整解压后运行。
备份前请保存正在编辑的文档，本目录请存放原文件。备份与迁移包含本机资料，请妥善保管。
""",
    '知识条目模板.txt':"""标题
分类
适用范围（通用或指定作品）
平台和账号
作品编号或原链接
常见问法（每行一条）

核实后的回复

资料来源或附件名称
核对人和日期
""",
}

def material_stat(path):
    info=path.lstat()
    must(not (stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT),
         '知识库中有链接或联接点，请改用本地文件夹和原文件。')
    return info

def material_folder(local):
    root=local/'知识库'
    def folder(path):
        try:path.mkdir()
        except FileExistsError:pass
        must(stat.S_ISDIR(material_stat(path).st_mode),'知识库的文件夹名称被文件占用，请检查「资料」目录。')
        return path
    try:
        material_stat(local)
        folder(root)
        folder(root/'待整理')
        book=folder(root/'木工知识库')
        for category in KB_CATEGORIES:
            dest=folder(book/category)
            for name in BOOK_FOLDERS.get(category,()):folder(dest/name)
        for name,text in BOOK_NOTES.items():
            try:
                with (root/name).open('x',encoding='utf-8-sig') as f:f.write(text)
            except FileExistsError:pass
    except OSError as exc:
        raise ValueError('无法建立知识库目录，请检查「资料」下的文件名、权限和磁盘空间。') from exc
    return root

def pack_materials(z,base,folder):
    # Walk explicitly so an unreadable subdirectory cannot be silently left out.
    info=material_stat(folder)
    arc=folder.relative_to(base).as_posix()
    if stat.S_ISDIR(info.st_mode):
        z.write(folder,arc)
        for item in folder.iterdir():pack_materials(z,base,item)
    else:
        must(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'知识库含有特殊文件或硬链接，请使用普通文件。')
        z.write(folder,arc)
        current=material_stat(folder)
        must((info.st_size,info.st_mtime_ns)==(current.st_size,current.st_mtime_ns),
             '备份时知识文件有变动，请保存后重新操作。')

def demands(r):
    tags=set(r['tags'].split(','))
    if tags & {'7','8'}:return False,False,False
    if r.get('modified'):
        return bool(tags & {'0','1','2','3','4'}),'0' in tags,'1' in tags
    # A single particle in 这么/那么 and rhetorical comments about the
    # technique are weak evidence. Count requests separately from topic tags.
    s=re.sub(r'\[[^\]]{1,12}\]|\s','',r['body'])
    has=lambda p:bool(re.search(p,s))
    buy='0' in tags and has(r'买|卖|价格|钱|报价|什么价|价位|运费|包邮|店铺|有货|现货|购物车|小黄车|下单|入手|出售|购买|能寄|订购|求购|想要|多少米|求.{0,4}链接|链接[吗呢]|[给发上挂].{0,4}链接|^(给我|帮我|我要|我想|请给我)?[要来留订][一二两三\d]+[个件套张把对]')
    custom='1' in tags
    service='2' in tags and has('买|拍[了的]|下单|裂开了|寄|退|换货|漏发|补发|售后|发货|快递|物流|维修|订单|收到')
    if buy or custom or service or '4' in tags or r['kb'] in ('match','conflict') or question_key(s)==WOOD_KIND:
        return True,buy,custom
    if technical_question(s):return True,False,False
    if has('请问|请教|想问|求教|求个|求一个|求图纸|能不能教|想学|想知道|能否|可否|没看懂|能讲|可以.{0,8}[吗嘛]|能做.{0,6}[吗嘛]'):
        return True,False,False
    if has('没什么|没有什么|啥也|怎么会|怎么可能|干嘛|多此一举|不就|用得着|何必|何苦|谁还|你见过|你用过|跟我一样|我不知道|不知道为什么|用不多长|什么关系|有什么用|啥意思|啥玩意|有什么必要|不行吗|不是.{0,8}吗|吗[，,。！].{5}'):
        return False,False,False
    ask=has('什么[木树材料工具]|啥[木树材料工具]|哪[儿里种个]|如何|怎么[装拆开用做卸锁保换固打取学操]|怎样|多久|多[长宽高大厚重少]|几[天米块斤年度]|能不能|是否|有没有|叫[啥什]|是[啥什]|[吗么][？?！!。]*$')
    if has('[?？]') and has('材|角度|尺寸|木种|规格|拆|安装|工具|榫卯|承重|图纸|教程|用法|型号|哪里|保养'):ask=True
    return ask,False,False

def lanes(r):
    if r['phase']=='已回复':yield 'done'
    if r['phase']=='待核对':yield 'verify'
    if r['phase']=='回复中':yield 'busy'
    if r['canReply'] and r['inquiry']:yield 'todo'
    if not r['fresh']:return
    yield 'fresh'
    if r['inquiry']:
        yield 'ask'
        if r['buy']:yield 'buy'
        if r['custom']:yield 'custom'
    elif r['tags'] not in ('7','8'):yield 'chat'

def kb_filter(r,choice):
    pending=r['canReply']
    if not choice:return True
    if choice=='review':return pending and r['hasDraft'] and not r['approved']
    if choice=='approved':return pending and r['approved']
    if choice=='generated':return r['generated']
    if choice=='stale':return pending and r['stale']
    if choice=='wood':return question_key(r['body'])==WOOD_KIND and r['kb']!='skip'
    if choice=='questions':return r['kb'] in ('match','missing','conflict')
    if choice.startswith('entry:'):return int(choice[6:]) in r['refs']
    return r['kb']==choice

class Desk:
    def __init__(self,root,demo=False):
        self.root=Path(root)
        self.demo=demo
        self.local=self.root/'资料'
        self.local.mkdir(exist_ok=True)
        if not demo:
            # Keep comments usable if the storage path needs attention.
            try:material_folder(self.local)
            except ValueError:pass  # Opening the folder or backing up reports the error.
        self.db=self.local/'阿木客服.sqlite3'
        self.conn=db=sqlite3.connect(':memory:' if demo else self.db,timeout=6)
        db.row_factory=sqlite3.Row
        db.create_function('row_group',4,row_group,deterministic=True)
        db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS comments(
          id INTEGER PRIMARY KEY, signature TEXT UNIQUE, source TEXT, account TEXT, vid TEXT, title TEXT,
          url TEXT, cid TEXT, parent TEXT, uid TEXT, name TEXT, body TEXT, likes INT,
          published TEXT, received TEXT, tags TEXT, score INT, reason TEXT, state TEXT DEFAULT '待回复',
          draft TEXT DEFAULT '', modified INTEGER DEFAULT 0, edited TEXT DEFAULT '', receipt TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS by_video ON comments(account,vid,cid);
        CREATE INDEX IF NOT EXISTS by_parent ON comments(account,vid,parent,tags);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, ref INTEGER, ts TEXT, event TEXT, detail TEXT);
        CREATE INDEX IF NOT EXISTS by_ref ON history(ref);
        CREATE TABLE IF NOT EXISTS knowledge(
          id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,category TEXT NOT NULL,
          scope TEXT NOT NULL,questions TEXT NOT NULL,answer TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,
          revision INTEGER NOT NULL DEFAULT 1,updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS draft_review(
          ref INTEGER PRIMARY KEY REFERENCES comments(id),basis TEXT NOT NULL,checked TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS intake(token TEXT UNIQUE NOT NULL,ts TEXT NOT NULL,source TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS arrivals(ref INTEGER PRIMARY KEY REFERENCES comments(id),token TEXT REFERENCES intake(token));
        CREATE INDEX IF NOT EXISTS by_intake ON arrivals(token);
        CREATE TABLE IF NOT EXISTS reply_log(
          id INTEGER PRIMARY KEY,ref INTEGER NOT NULL REFERENCES comments(id),ts TEXT NOT NULL,
          phase TEXT NOT NULL,operator TEXT NOT NULL,note TEXT NOT NULL,content TEXT NOT NULL,evidence INTEGER);
        CREATE INDEX IF NOT EXISTS by_reply ON reply_log(ref,id);
        CREATE TABLE IF NOT EXISTS intake_works(token TEXT NOT NULL REFERENCES intake(token) ON DELETE CASCADE,
          work TEXT NOT NULL,PRIMARY KEY(token,work));
        CREATE TABLE IF NOT EXISTS inquiry_choices(
          ref INTEGER PRIMARY KEY REFERENCES comments(id),topic TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS action_kinds(action_id INTEGER PRIMARY KEY REFERENCES reply_log(id),kind TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, ts TEXT,label TEXT,added INT,duplicate INT,skipped INT);
        """+BILI_AUTHOR_SCHEMA)
        self.books=None
        self.preview=None;self.session=None;self.cache=None;self.web=browser.Tasks()
        if demo:
            self.ingest([dict(name=n,body=b,uid=n,cid=str(200+i),published=now(),title='一块木头做成的鲁班凳' if i!=9 else '木制鲁班锁') for i,(n,b) in enumerate(DEMO)],{},'示例')
    def backup(self,migrate=False):
        must(not self.demo,'请先退出示例。')
        out=self.root/('迁移包' if migrate else '备份');out.mkdir(exist_ok=True)
        file=out/('阿木客服-'+stamp()+'.zip')
        library=material_folder(self.local)
        with tempfile.TemporaryDirectory(dir=out) as td:
            ptr=Path(td)/self.db.name
            temp=sqlite3.connect(ptr)
            try:
                self.conn.backup(temp)
                must(temp.execute('PRAGMA integrity_check').fetchone()[0]=='ok','数据库校验没有通过。')
            finally:temp.close()
            h=hashlib.sha256(ptr.read_bytes()).hexdigest()
            archive=Path(td)/'backup.zip'
            with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,strict_timestamps=False) as z:
                z.write(ptr,'资料/'+ptr.name)
                z.writestr('资料/校验.txt',h)
                try:pack_materials(z,self.root,library)
                except OSError as exc:
                    raise ValueError('知识库备份失败，请检查文件是否可读、磁盘空间是否足够，再试一次。') from exc
                if migrate:
                    for name in ['阿木客服.exe','使用说明.txt','创建桌面快捷方式.cmd']:
                        z.write(self.root/name,name)
                    for folder in ['程序','运行库','界面组件']:
                        must((self.root/folder).is_dir(),'组件不齐，未生成迁移包。')
                        for f in (self.root/folder).rglob('*'):
                            if f.is_file() and '__pycache__' not in f.parts:
                                z.write(f,f.relative_to(self.root).as_posix())
            with zipfile.ZipFile(archive) as z:must(z.testzip() is None,'压缩包校验失败。')
            archive.rename(file)
        return file
    def event(self,key,action,detail=''):
        self.conn.execute('INSERT INTO history(ref,ts,event,detail) VALUES (?,?,?,?)',(key,now(),action,detail))
    def intake(self,token,source,account='',vid=''):
        """One acquisition can span many pages, works, and SQL batches."""
        self.conn.execute('INSERT OR IGNORE INTO intake(token,ts,source) VALUES(?,?,?)',(token,now(),source))
        if account and vid:
            key=row_group(account,vid,source,'')
            self.conn.execute('INSERT OR IGNORE INTO intake_works(token,work) VALUES(?,?)',(token,key))

    def last_intake(self):
        db=self.conn
        run=db.execute('SELECT token,ts,source FROM intake ORDER BY rowid DESC LIMIT 1').fetchone()
        if run:
            return dict(run),{r[0] for r in db.execute('SELECT ref FROM arrivals WHERE token=?',(run['token'],))}
        # 0.4 had no row/run join. Only show a legacy run when its boundaries
        # and new-row count can be reconciled without updating old comments.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='latest_runs'").fetchone():
            last=db.execute('SELECT report FROM latest_runs ORDER BY rowid DESC LIMIT 1').fetchone()
            if last:
                j=json.loads(last[0])
                if j.get('finishedAt') and j.get('published') and j.get('item'):
                    ids={x[0] for x in db.execute("""SELECT id FROM comments WHERE account='抖音网页'
                        AND vid=? AND source='抖音浏览器' AND received BETWEEN ? AND ?""",
                        (j['item'],j['startedAt'],j['finishedAt']))}
                    if len(ids)==j.get('added'):
                        return dict(ts=j['startedAt'],source='旧版抖音记录',token='legacy'),ids
        return {},set()

    def record_reply(self,idx,phase,operator,note='',content='',evidence=None,kind=''):
        action=self.conn.execute("""INSERT INTO reply_log(ref,ts,phase,operator,note,content,evidence)
            VALUES(?,?,?,?,?,?,?)""",(idx,now(),phase,operator,note,content,evidence))
        if kind:self.conn.execute('INSERT INTO action_kinds VALUES(?,?)',(action.lastrowid,kind))
        self.cache=None

    def last_action(self,idx):
        row=self.conn.execute("SELECT * FROM reply_log WHERE ref=? ORDER BY id DESC LIMIT 1",(idx,)).fetchone()
        return dict(row) if row else {}

    def guard_review(self,idx,reason,evidence=None):
        action=self.last_action(idx)
        if self.get(idx)['state']!='待回复' or action.get('phase') in ('已回复','无需回复','待核对'):return
        self.record_reply(idx,'待核对','系统',reason,evidence=evidence)

    def author_signal(self,ref):
        """A thread can contain several customers. Never infer a target from a nickname."""
        author=self.get(ref)
        group=rows(self.conn,"""SELECT id,cid,parent,body,uid,state FROM visible_comments
            WHERE account=? AND (cid=? OR parent=?) AND display_tags!='8' AND row_group(account,vid,source,url)=?""",
            author['account'],author['parent'],author['parent'],group_key(platform_of(author),author['account'],author['vid']))
        if not group:return
        only=group[0]
        if (len(group)!=1 or only['parent'] or not author['cid'] or
                any(k.startswith('web-') for k in (author['cid'],author['parent'])) or
                re.match(r'^\s*(?:回复\s*)?@',author['body'])):
            for r in group:
                self.guard_review(r['id'],'同楼已有作者回复，需核实回复对象。',ref)
            return
        idx=only['id']
        if only['state'] not in ('待回复','回复中','待核对') or self.last_action(idx).get('phase')=='已回复':return
        if self.last_action(idx).get('phase')=='待核对' and only['state']=='待回复':return
        self.record_reply(idx,'待核对','作品作者','检测到同楼作者回复 · A%05d'%ref,author['body'],ref,'author')

    def flow(self,r,record,legacy=False,manual=False,decision=None):
        phase=record.get('phase') or r['state']
        confirmed,label=reply_evidence(r,record if decision is None else decision,manual,legacy)
        if confirmed:phase=confirmed
        elif r['tags']=='8':phase='作者回复'
        elif r['state']=='已归档' or phase=='已归档':phase='无需回复'
        if phase=='待回复' and r['draft']:phase='已生成草稿'
        r['phase']=phase
        r['proof']=label
        r['hasAuthorReply']=bool(legacy and r['tags']!='8')
        r['canReply']=phase in ('待回复','已生成草稿') and r['kb']!='skip'
        r['revision']=record.get('id',0)
        r['inquiry'],r['buy'],r['custom']=demands(r)
        r['topic']=''
        if r['inquiry']:
            r['topic']=r.get('topicChoice') or inquiry_topic(r['body'],r['tags'],r.get('modified',False))
        r['note']=record.get('note','') or ('需要在原作品核实回复对象。' if label and phase=='待核对' else '')

    def decisions(self,idx=None):
        # A note inherits the displayed state but is never evidence of a send.
        sql="""SELECT a.*,k.kind FROM reply_log a LEFT JOIN action_kinds k ON k.action_id=a.id"""
        events=rows(self.conn,sql+' ORDER BY a.id DESC') if idx is None else rows(self.conn,sql+' WHERE a.ref=? ORDER BY a.id DESC',idx)
        visible,decisions={},{}
        for e in events:
            visible.setdefault(e['ref'],e)
            if e['kind']=='note' or (not e['kind'] and e['phase']=='已回复' and not e['evidence'] and not e['content']):continue
            decisions.setdefault(e['ref'],e)
        return visible,decisions,events

    def manual_confirmations(self):
        return {r[0] for r in self.conn.execute("""SELECT h.ref FROM history h JOIN comments c ON h.ref=c.id
            WHERE c.state='已回复' AND h.event='手动标记已回复'""")}


    def legacy_authors(self):
        signals={(r['work'],r['parent']) for r in self.cache if r['tags']=='8' and r['parent']}
        return {r['id'] for r in self.cache if (r['work'],self.thread_key(r)) in signals}

    def author_threads(self):
        # Resolve against the full cache. Filtering must not make an ambiguous
        # comment ID unique. The saved parent can identify just the thread.
        authors=[r for r in self.cache if r['tags']=='8' and r['parent'] and work_key(r)]
        targets={(r['work'],r['parent']):None for r in authors}
        ambiguous=set()
        for r in self.cache:
            key=(r['work'],r['cid'])
            if key in targets:
                if targets[key] is not None:ambiguous.add(key)
                targets[key]=r
        links={}
        for r in authors:
            key=(r['work'],r['parent'])
            root=targets[key]
            if root and key not in ambiguous and root['tags']!='8' and work_key(root):
                links[r['id']]=root['id']
        return links

    @staticmethod
    def thread_key(r):
        # A Bilibili subreply identifies the thread, not an individual recipient.
        if r['tags']=='8':return ''
        if r['platform']=='bili':return r['parent'] or r['cid']
        return r['cid'] if r['state'] in ('待回复','已回复','待核对','回复中') else ''

    def mark_bili_author(self,vid,cid,uid,body,parent):
        """Attach verified uploader evidence within the caller's transaction.

        Older browser runs may have treated a reply as a customer comment.
        Preserve its original row, manual decisions, notes and review history.
        """
        if not (isinstance(vid,str) and re.fullmatch(r'bili:(?:BV[A-Za-z0-9]{10}|av[0-9]{1,24})',vid)
                and isinstance(uid,str) and re.fullmatch(r'[1-9][0-9]{0,23}',uid) and cid and body):
            return False
        signature=digest([False,'哔哩哔哩网页',vid,cid])
        match=self.conn.execute("""INSERT OR IGNORE INTO bili_authors(ref,uid,verified)
            SELECT c.id,c.uid,? FROM comments c
            WHERE c.signature IN (?,?) AND c.source='哔哩哔哩浏览器' AND c.account='哔哩哔哩网页'
              AND c.vid=? AND c.cid=? AND c.uid=? AND c.body=? AND c.parent=?
              AND c.tags!='8' AND c.modified=0 AND c.state='待回复' AND c.receipt=''
              AND NOT EXISTS (SELECT 1 FROM reply_log l LEFT JOIN action_kinds k ON k.action_id=l.id
                WHERE l.ref=c.id AND (l.operator!='系统' OR l.phase!='待核对' OR k.kind IS NOT NULL))
              AND NOT EXISTS (SELECT 1 FROM inquiry_choices WHERE ref=c.id)""",
            (now(),signature,digest(['bili',signature]),vid,cid,uid,body,parent))
        if match.rowcount:self.cache=None
        return bool(match.rowcount)

    def handle_reply(self,p):
        idx=int(p['id'])
        action=p.get('action')
        operator=clean(p.get('operator'))
        note=clean(p.get('note'))
        content=clean(p.get('content'))
        must(0<len(operator)<=60 and len(note)<=600 and len(content)<=3000,'请填写处理人，备注最多 600 字，正文最多 3000 字。')
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            r=self.detail(idx)
            must(p.get('signature')==r['signature'] and p.get('revision')==r['revision'] and
                 p.get('phase')==r['phase'] and p.get('draft')==r['draft'],'状态或草稿已变，请刷新核对。')
            must(r['tags']!='8','作者回复仅用于上下文。')
            pending=r['phase'] in ('待回复','已生成草稿')
            checking=r['phase'] in ('回复中','待核对')
            if action=='claim':
                must(r['canReply'] and r['approved'] and r['basis']==p.get('basis'),'请先审核草稿，并检查是否已处理。')
                phase='回复中'
                content=r['draft']
            elif action=='done':
                must((pending or checking) and content and p.get('confirmed') is True,'请核实平台已回复并填写实际回复内容。')
                phase='已回复'
            elif action=='uncertain':
                must(r['phase']=='回复中','只有已开始回复的评论能转为待核对。')
                phase='待核对'
                content=r['draft']
            elif action=='release':
                must((checking or r['phase']=='无需回复') and not r['receipt'] and note and
                     p.get('confirmed') is True,'请确认平台没有回复，并填写解除原因。')
                phase='待回复'
                content=''
            elif action=='skip':
                must(pending,'已处理或需核对的评论不能直接跳过。')
                phase='无需回复'
                content=''
            elif action=='note':
                must(note,'请填写备注。')
                phase=r['phase'] if r['phase']!='已生成草稿' else '待回复'
                content=''
            else:raise ValueError('未知回复操作。')
            if action!='note':
                self.conn.execute('UPDATE comments SET state=?,edited=? WHERE id=?',
                    ('已归档' if phase=='无需回复' else phase,now(),idx))
            self.record_reply(idx,phase,operator,note,content,kind='manual' if action=='done' else action)
            self.event(idx,'添加备注' if action=='note' else phase,operator+' · '+(note or content))
        return self.detail(idx)

    def ingest(self,raw,defaults,source='文件',official=False,run=None,report_scope=False):
        db=self.conn;added=dups=bad=0
        samples=[(x[0],int(x[1].split(',')[0])) for x in db.execute('SELECT body,tags FROM comments WHERE modified=1 ORDER BY edited DESC LIMIT 150') if not x[1].startswith('8')]
        moment=now()
        run=run or secrets.token_hex(16)
        evidence=[]
        with db:
            if official or source in browser.WEB_SOURCES:
                self.intake(run,source,defaults.get('account'),defaults.get('item'))
            else:self.intake(run,source)
            touched=set();sites=set()
            for x in raw:
                verified_owner=(x.get('ownerVerified') is True and x.get('mine') is True)
                x={k:clean(v) for k,v in x.items()}
                body=x.get('body','')
                if not body or len(body)>12000 or any(len(v)>12000 for v in x.values()):bad+=1;continue
                name=x.get('name') or '未提供昵称'
                account=defaults.get('account') or x.get('account') or '阿木爷爷'
                title=x.get('title') or defaults.get('title') or ''
                origin=source
                if official or source in browser.WEB_SOURCES or source=='示例':
                    url=safeurl(x.get('url') or defaults.get('url',''))
                    vid=defaults.get('item') or x.get('vid') or url or title
                else:
                    vid,url,imported=import_record(x,defaults)
                    if imported in NEW_PREFIXES:origin=PLATFORMS[imported]+'导入'
                platform=platform_of(dict(vid=vid,url=url,source=origin))
                cid=x.get('cid','');parent=x.get('parent') or ''
                if parent=='0':parent=''
                uid=x.get('uid') or ''
                pub=date_text(x.get('published'))
                # Prefer the platform-prefixed ID for new imports. Legacy rows may
                # still use a bare ID or URL. Never rewrite their saved signature.
                aliases=[]
                if not official and platform in ('dy','xhs'):
                    vid=canonical_vid(platform,vid)
                    if not vid.startswith(platform+':~'):
                        aliases=[vid.split(':',1)[1]]
                        if url:aliases.append(url)
                def signature(item):
                    return digest([bool(official),account,item,cid] if cid else [False,account,item,parent,uid or name,body,pub])
                sig=signature(vid)
                try:likes=int(float(x.get('likes',0)))
                except (ValueError,OverflowError):likes=0
                old=None
                for key in [sig]+[signature(alias) for alias in aliases]:
                    candidate=db.execute('SELECT * FROM comments WHERE signature=?',(key,)).fetchone()
                    if not candidate:continue
                    if platform_of(dict(candidate))==platform:
                        old=candidate
                        break
                    if key==sig:
                        sig=digest([platform,sig])
                        old=db.execute('SELECT * FROM comments WHERE signature=?',(sig,)).fetchone()
                        if old:break
                touched.add(group_key(platform,account,vid));sites.add(platform)
                if old:
                    if old['body']!=body or old['parent']!=parent or (uid and old['uid'] and old['uid']!=uid):
                        self.guard_review(old['id'],'评论标识相同，但作者、正文或回复归属冲突。')
                        bad+=1;continue
                    if (verified_owner and not official and platform=='bili' and
                            source=='哔哩哔哩浏览器' and account=='哔哩哔哩网页'):
                        self.mark_bili_author(vid,cid,uid,body,parent)
                    dups+=1;continue
                mine=x.get('mine','').lower() in ('1','是','true') or (official and account==uid)
                tags,score,reason=classify(body,samples,mine)
                idx=db.execute('''INSERT INTO comments(signature,source,account,vid,title,url,cid,parent,uid,name,body,likes,published,received,tags,score,reason,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(sig,origin,account,vid,title,url,cid,parent,uid,name,body,likes,pub,moment,','.join(map(str,tags)),score,reason,'已归档' if mine or 7 in tags else '待回复')).lastrowid
                db.execute('INSERT INTO arrivals VALUES(?,?)',(idx,run))
                if mine and parent:evidence.append(idx)
                elif not mine and (cid.startswith('web-') or (not cid and not self.demo)):
                    self.guard_review(idx,'缺少稳定评论编号，按内容近似去重，请核对身份。')
                added+=1
            db.executemany('INSERT OR IGNORE INTO intake_works(token,work) VALUES(?,?)',((run,k) for k in touched))
            for ref in evidence:self.author_signal(ref)
            db.execute('INSERT INTO batches(ts,label,added,duplicate,skipped) VALUES(?,?,?,?,?)',(moment,source,added,dups,bad))
        self.cache=None
        result=dict(added=added,duplicate=dups,skipped=bad)
        if report_scope:
            result.update(site=next(iter(sites)) if len(sites)==1 else 'all',
                          work=next(iter(touched)) if len(touched)==1 else 'all')
        return result

    def knowledge(self):
        if self.books is None:
            self.books=rows(self.conn,'SELECT * FROM knowledge ORDER BY id DESC')
            self.index=AnswerIndex(self.books)
        return self.books

    def match(self,r):
        self.knowledge()
        return self.index.lookup(work_key(r),r['body'],r['tags'])

    def annotated(self,r,mark=None):
        status,hits=self.match(r)
        base=hits[0] if status=='match' else None
        source=base['id'] if base else 0
        fingerprint=digest([(e['id'],e['revision']) for e in hits]) if hits else ''
        values=mark or {}
        stale=bool(r['draft'] and values.get('basis') and values['basis']!=fingerprint)
        approved=bool(r['draft'] and not stale and values.get('checked')==digest([r['draft'],fingerprint]))
        return dict(kb=status,hit=source,refs=[e['id'] for e in hits],basis=fingerprint,
                    hasDraft=bool(r['draft']),stale=stale,approved=approved,
                    generated=bool(values.get('basis') and r['draft']))

    def works(self):
        result={}
        for r in rows(self.conn,'SELECT DISTINCT account,vid,title,url,source FROM comments WHERE vid<>""'):
            key=work_key(r)
            if key and key not in result:
                result[key]=dict(key=key,title=r['title'] or r['vid'],vid=r['vid'],account=r['account'])
        return result

    def edit_entry(self,p):
        fields={k:clean(p.get(k)) for k in ('category','title','questions','answer','scope')}
        q=list(dict.fromkeys(x.strip() for x in fields['questions'].splitlines() if x.strip()))
        keys={question_key(x) for x in q}
        must(fields['category'] in KB_CATEGORIES,'请选择知识分类。')
        must(0<len(fields['title'])<=90,'请填写标题，最多 90 个字。')
        must(0<len(q)<=30 and all(len(s)<=240 for s in q) and '' not in keys,'请填写有效问法，每行一种，最多 30 行，每行不超过 240 字。')
        must(0<len(fields['answer'])<=3000,'请填写标准回复，最多 3000 个字。')
        must(fields['scope']=='*' or fields['scope'] in self.works(),'请选择有作品编号的作品，或明确选择通用知识。')
        must(not (fields['scope']=='*' and WOOD_KIND in keys),'作品用材需要绑定具体作品，请修改适用范围。')
        fields['questions']='\n'.join(q)
        fields['enabled']=int(p.get('enabled') in (True,1))
        fields['updated']=now()
        return fields

    def scope_keys(self):
        selected=self.selection['selected']
        keys={work_key(r) for r in self.scoped}
        keys.update(w['scope'] for w in self.selection['options'] if w.get('scope')
                    and (selected=='all' or selected==w['key']))
        return keys

    def kb_call(self,op,p):
        if op=='kb.folder':
            must(not self.demo,'请先退出示例。')
            folder=material_folder(self.local)
            try:os.startfile(str(folder))
            except OSError as exc:raise ValueError('无法打开知识库，请在「资料」中打开「知识库」。') from exc
            return str(folder)
        idx=int(p.get('id') or 0)
        entries=self.knowledge()
        if op=='kb.list':
            self.filtered(p)
            counts=Counter(i for r in self.scoped for i in r['refs'])
            keys=self.scope_keys()
            include=lambda k:not p.get('platform') or (self.selection['platform']=='all' and self.selection['selected']=='all') or k=='*' or k in keys
            return dict(categories=KB_CATEGORIES,works=[w for k,w in self.works().items() if include(k)],
                entries=[dict(e,hits=counts[e['id']]) for e in entries if include(e['scope'])])
        if op in ('kb.put','kb.delete','kb.preview'):
            old=next((e for e in entries if e['id']==idx),None)
            if idx:must(old and old['revision']==p.get('revision'),'条目已变化，请重新打开知识库。')
            if op!='kb.delete':
                item=self.edit_entry(p)
                if op=='kb.preview':
                    self.filtered(p)
                    probe=AnswerIndex([dict(item,id=idx,enabled=1)]+[e for e in entries if e['id']!=idx])
                    samples=[];n=conflict=0
                    for r in self.scoped:
                        status,hits=probe.lookup(work_key(r),r['body'],r['tags'])
                        if any(e['id']==idx for e in hits):
                            n+=1
                            conflict+=int(status=='conflict')
                            if len(samples)<5:samples.append(r['body'][:120])
                    return dict(total=n,conflict=conflict,samples=samples)
            with self.conn:
                if op=='kb.delete':
                    must(old,'找不到知识。')
                    self.conn.execute('DELETE FROM knowledge WHERE id=?',(idx,))
                elif old:
                    self.conn.execute("""UPDATE knowledge SET title=:title,category=:category,questions=:questions,
                        answer=:answer,scope=:scope,enabled=:enabled,updated=:updated,revision=revision+1
                        WHERE id=:id""",dict(item,id=idx))
                else:
                    idx=self.conn.execute("""INSERT INTO knowledge(title,category,questions,answer,scope,enabled,updated)
                        VALUES(:title,:category,:questions,:answer,:scope,:enabled,:updated)""",item).lastrowid
            self.books=self.cache=None
            return idx
        if op in ('kb.plan','kb.batch'):
            must(p.get('platform')!='all','请先选择回复平台，再批量处理。')
            found=self.filtered(p)[0]
            targets=[r for r in found if r['canReply'] and r['kb']=='match' and not r['hasDraft']]
            token=digest([(r['id'],r['basis']) for r in targets])
            by_id={e['id']:e for e in entries}
            if op=='kb.plan':
                return dict(total=len(found),count=len(targets),token=token,
                    examples=[dict(question=r['body'][:100],answer=by_id[r['hit']]['answer'][:180],
                                   work=r['title'] or r['vid']) for r in targets[:4]])
            must(token==p.get('token'),'评论或知识已变化，请重新预览。')
            with self.conn:
                for r in targets:
                    self.write_answer(r,by_id[r['hit']])
            self.cache=None
            return len(targets)
        must(op in ('kb.generate','kb.approve','kb.copy'),'未知知识库操作。')
        row=self.detail(idx)
        must(p.get('signature')==row['signature'] and p.get('draft')==row['draft'] and p.get('basis')==row['basis'],
             '评论、草稿或知识已变化，请刷新后核对。')
        must(row['canReply'] and row['revision']==p.get('revision',0),'当前评论已处理、锁定或需要核对，不可重复回复。')
        if op=='kb.copy':
            return self.handle_reply(dict(p,action='claim',operator=p.get('operator') or '人工'))['draft']
        with self.conn:
            if op=='kb.generate':
                must(row['kb']=='match','没有唯一可用的答案，请先核实知识。')
                must(not row['draft'] or p.get('replace') is True,'已有草稿，请确认是否替换。')
                self.write_answer(row,row['choices'][0])
            else:
                must(row['draft'],'请先填写草稿。')
                self.mark(idx,row['basis'] if row['generated'] else '',digest([row['draft'],row['basis']]))
                self.event(idx,'人工审核通过',row['draft'])
        self.cache=None
        return self.detail(idx)

    def mark(self,idx,basis,checked=''):
        self.conn.execute('INSERT OR REPLACE INTO draft_review(ref,basis,checked) VALUES (?,?,?)',(idx,basis,checked))

    def write_answer(self,r,entry):
        self.conn.execute('UPDATE comments SET draft=? WHERE id=?',(entry['answer'],r['id']))
        self.mark(r['id'],r['basis'])
        self.event(r['id'],'知识库生成草稿',entry['title']+' · 第 %d 版'%entry['revision'])

    def get(self,idx):
        r=self.conn.execute('SELECT * FROM comments WHERE id=?',(int(idx),)).fetchone()
        must(r,'找不到原评论，请刷新。')
        return dict(r)
    def detail(self,idx):
        row=self.get(idx)
        if self.conn.execute('SELECT 1 FROM bili_authors WHERE ref=? AND uid=?',(row['id'],row['uid'])).fetchone():
            row.update(tags='8',score=0,reason='评论账号与当前视频的 UP 主账号相同')
        choice=self.conn.execute('SELECT topic FROM inquiry_choices WHERE ref=?',(idx,)).fetchone()
        row['topicChoice']=choice[0] if choice else ''
        row['code']='A%05d'%row['id']
        row['history']=rows(self.conn,'SELECT ts,event,detail FROM history WHERE ref=? ORDER BY id DESC LIMIT 10',row['id'])
        mark=self.conn.execute('SELECT basis,checked FROM draft_review WHERE ref=?',(row['id'],)).fetchone()
        row.update(self.annotated(row,dict(mark) if mark else None))
        actions,decisions,row['log']=self.decisions(row['id'])
        row['platform']=platform_of(row)
        row['work']=group_key(row['platform'],row['account'],row['vid'])
        thread=self.thread_key(row)
        legacy=thread and self.conn.execute("SELECT 1 FROM visible_comments WHERE account=? AND parent=? AND display_tags='8' AND row_group(account,vid,source,url)=? LIMIT 1",
              (row['account'],thread,row['work'])).fetchone()
        self.flow(row,actions.get(row['id'],{}),bool(legacy),row['id'] in self.manual_confirmations(),decisions.get(row['id'],{}))
        row['target']=row['work']
        row['scope']=work_key(row)
        row['choices']=self.match(row)[1]
        row['suggestion']=row['choices'][0]['answer'] if row['kb']=='match' else ''
        row['template']=draft(list(map(int,row['tags'].split(','))),row['body'])
        row['ready']=bool(self.session and row['source']=='抖音授权' and row['account']==self.session[0] and row['cid'] and not row['receipt'] and row['canReply'])
        row['related']=[]
        if row['uid']:
            row['related']=rows(self.conn,'SELECT id,name,body,state,display_tags AS tags FROM visible_comments WHERE uid=? AND account=? AND id<>? AND row_group(account,vid,source,url)=? ORDER BY id DESC LIMIT 8',row['uid'],row['account'],row['id'],row['work'])
        row['thread']=[]
        if row['cid'] or row['parent']:
            pid=row['parent'] or row['cid']
            # In a busy Bilibili thread keep the root and author replies in
            # the preview even if the uploader commented after the first page.
            row['thread']=rows(self.conn,"""SELECT id,name,body,display_tags AS tags FROM visible_comments
                WHERE account=? AND id<>? AND (cid=? OR parent=?) AND row_group(account,vid,source,url)=?
                ORDER BY CASE WHEN ?='bili' THEN CASE WHEN cid=? THEN 0 WHEN display_tags='8' THEN 1 ELSE 2 END END,
                         id LIMIT 25""",row['account'],row['id'],pid,pid,row['work'],row['platform'],pid)
            row['thread'].sort(key=lambda r:r['id'])
        return row
    def latest_work(self):
        """Latest identified publication, never guessed from the newest comment."""
        if not self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='latest_config'").fetchone():
            return None,False
        cfg=self.conn.execute('SELECT owner FROM latest_config WHERE id=1').fetchone()
        if not cfg or not cfg[0]:return None,False
        for entry, in self.conn.execute('SELECT report FROM latest_runs WHERE owner=? ORDER BY rowid DESC',(cfg[0],)):
            j=json.loads(entry)
            if j.get('published') and re.fullmatch(r'dy:\d{5,24}',j.get('item','')):
                return j,True
        return None,True

    def scope_rows(self,p):
        platform=p.get('platform') or 'all'
        must(platform in PLATFORMS or platform=='all','平台不正确。')
        work=p.get('work') or ('all' if platform=='all' else 'current')
        if p.get('video') and not p.get('work'):work='all'
        options={}
        for r in reversed(self.cache):
            if platform!='all' and r['platform']!=platform:continue
            if r['work'] not in options:
                options[r['work']]=dict(key=r['work'],platform=r['platform'],account=r['account'],
                    vid=canonical_vid(r['platform'],r['vid']),url=safeurl(r.get('url')),title=r['title'] or r['vid'] or '未关联作品',scope=work_key(r))
        current=next(iter(options),'')
        identified=False
        if platform=='dy':
            j,configured=self.latest_work()
            if j:
                current=group_key('dy','抖音网页',j['item'])
                identified=True
                if current not in options:
                    options[current]=dict(key=current,platform='dy',account='抖音网页',vid=j['item'],
                        title=j.get('title') or j['item'],scope='')
            elif configured:
                current=''
        note_label=''
        if platform in ('xhs','wxv') and not self.demo:
            job=next((j for j in reversed(self.web.jobs) if isinstance(j,browser.CreatorJob) and j.platform==platform and j.bound),None)
            if job:
                account=browser.PLATFORMS[platform]+'网页'
                current=group_key(platform,account,job.item)
                note_label=('最新' if job.by_date else '所选')+job.noun
                if current not in options:
                    options[current]=dict(key=current,platform=platform,account=account,vid=job.item,
                        url=job.spec['canonical'],title=job.title or job.item,scope='')
        selected=current if work=='current' else work
        if selected!='all' and selected not in options:selected=''
        self.selection=dict(platform=platform,selected=selected,options=list(options.values()),
            platforms=[dict(id=k,label=label,region=region,browser=k in browser.WEB_SITES)
                       for region,group in PLATFORM_GROUPS.items() for k,label in group.items()],
            sites=[dict(id=k,**v) for k,v in browser.WEB_SITES.items()],
            current=current,identified=identified,noteLabel=note_label,other=any(r['platform']=='other' for r in self.cache))
        scoped=[r for r in self.cache if r['work'] in options and
                (selected=='all' or selected==r['work']) and
                (not p.get('video') or p['video']==r['vid'])]
        # New arrivals belong to the last read of this exact scope, even when
        # another platform fetched later or this read added no new rows.
        if platform=='all' and selected=='all' and not p.get('video'):
            self.recent=self.last_run
        else:
            keys={r['work'] for r in scoped}
            if selected and selected!='all':keys.add(selected)
            self.recent=max((self.runs[k] for k in keys if k in self.runs),
                            key=lambda m:m['seq'],default={})
        self.scoped=scoped
        self.totals=Counter()
        count=Counter((r['platform'],r['account'],r['uid']) for r in scoped if r['uid'])
        for r in scoped:
            r['fresh']=bool(self.recent and r['arrival']==self.recent['token'])
            r['lanes']=list(lanes(r))
            self.totals.update(r['lanes'])
            r['multi']=bool(r['uid'] and count[r['platform'],r['account'],r['uid']]>1)
        return scoped

    def work_runs(self):
        self.runs={}
        arrivals={r[0]:r[1] for r in self.conn.execute('SELECT ref,token FROM arrivals')}
        catalog={r['token']:r for r in rows(self.conn,'SELECT rowid AS seq,* FROM intake')}
        self.last_run=next(reversed(catalog.values()),{})
        if not self.last_run:
            old,refs=self.last_intake()
            if old:
                self.last_run=catalog[old['token']]=dict(old,seq=0)
                arrivals.update(dict.fromkeys(refs,old['token']))
        def remember(key,token):
            if token in catalog and self.runs.get(key,{}).get('seq',-1)<catalog[token]['seq']:
                self.runs[key]=catalog[token]
        for r in self.cache:
            r['platform']=platform_of(r)
            r['work']=group_key(r['platform'],r['account'],r['vid'])
            r['arrival']=arrivals.get(r['id'],'')
            remember(r['work'],r['arrival'])
        for key,token in self.conn.execute('SELECT work,token FROM intake_works'):
            remember(key,token)
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='latest_runs'").fetchone():
            for token,report in self.conn.execute("SELECT run,report FROM latest_runs JOIN intake ON token=run"):
                j=json.loads(report)
                if j.get('item') and j.get('published'):
                    remember(group_key('dy','抖音网页',j['item']),token)

    def scoped_check(self,p):
        if not p.get('platform'):return
        r=self.get(p['id'])
        key=group_key(platform_of(r),r['account'],r['vid'])
        must(p['platform']==platform_of(r) and p.get('target')==key,
             '请切换到原评论所属的平台和作品后操作。')
        work=p.get('work','')
        must(work in (key,'all'),'作品已切换，请重新核对原评论。')

    def filtered(self,p):
        if self.cache is not None and self.read_version!=self.conn.execute('PRAGMA data_version').fetchone()[0]:
            self.cache=self.books=None
        if self.cache is None:
            self.read_version=self.conn.execute('PRAGMA data_version').fetchone()[0]
            self.cache=rows(self.conn,"SELECT id,name,body,display_tags AS tags,state,title,vid,cid,parent,published,received,CASE WHEN display_tags='8' THEN 0 ELSE score END AS score,likes,uid,account,edited,reason,url,draft,modified,receipt,source FROM visible_comments ORDER BY id")
            self.work_runs()
            self.author_roots=self.author_threads()
            marks={m['ref']:m for m in rows(self.conn,'SELECT * FROM draft_review')}
            actions,decisions,_=self.decisions()
            legacy=self.legacy_authors()
            manual=self.manual_confirmations()
            choices=dict(self.conn.execute('SELECT ref,topic FROM inquiry_choices'))
            for r in self.cache:
                r['topicChoice']=choices.get(r['id'],'')
                r.update(self.annotated(r,marks.get(r['id'])))
                self.flow(r,actions.get(r['id'],{}),r['id'] in legacy,r['id'] in manual,decisions.get(r['id'],{}))
                r['code']='A%05d'%r['id']
                r['text']=norm(' '.join([r['name'],r['title'],r['body'],r['code'],r['cid']]))
        self.scope_rows(p)
        q=clean(p.get('q'))
        exact=q.startswith(('“','"')) and q.endswith(('”','"'))
        tags,period,status,price,repeat,words=query(q if not exact else '')
        if exact:words=[norm(q[1:-1])]
        state=p.get('state') or status
        tag=p.get('tag','')
        exact_code=re.fullmatch(r'[Aa](\d{5,})',q)
        if exact_code:words=[]
        days=int(p.get('days') or period)
        limit=(datetime.now()-timedelta(days=max(0,days-1))).strftime('%Y-%m-%d')
        topic=p.get('topic','')
        must(not topic or topic in TOPIC_LABELS,'找不到该咨询分类。')
        self.topics=Counter()
        bucket=[0]*len(LABELS);pending=0;out=[];filtered=0
        for r in self.scoped:
            # Sidebar categories open independently of the current queue and search.
            group=list(map(int,r['tags'].split(',')))
            for t in group:bucket[t]+=1
            if not kb_filter(r,p.get('knowledge','')):continue
            if exact_code and r['id']!=int(exact_code[1]):continue
            if p.get('lane') and p['lane'] not in r['lanes']:continue
            if state and r['phase']!={'已归档':'无需回复'}.get(state,state):
                if not (status=='待回复' and not p.get('state') and r['canReply']):continue
            if p.get('video') and p['video']!=r['vid']:continue
            if days and (r['published'] or r['received'])[:10]<limit:continue
            if repeat and not r['multi']:continue
            if price and not re.search('多少[钱米]|价格|什么价|怎么卖|多少钱|几块|报价|卖多少|价位|多钱|询价',r['body']):continue
            if any(t not in group for t in tags) or any(w not in r['text'] for w in words):continue
            filtered+=1
            if tag!='' and int(tag) not in group:continue
            if r['topic']:self.topics[r['topic']]+=1
            if topic and r['topic']!=topic:continue
            out.append(r)
            if r['canReply']:pending+=1
        order=p.get('order')
        out.sort(key=lambda r:(r['score'] if order=='score' else r['likes'] if order=='likes' else 0,r['published'] or r['received'],r['id']),reverse=True)
        if p.get('lane') in ('todo','ask') and not topic and order in ('score',None,''):
            rank={key:i for i,key in enumerate(TOPIC_LABELS)}
            out.sort(key=lambda r:rank.get(r['topic'],len(rank)))
        return out,bucket,pending,filtered

    def comment_page(self,out,offset):
        # Only group rows that both passed the filter. Keep the original
        # ranking of questions, exports, counts and reply eligibility intact.
        visible={r['id'] for r in out}
        replies={}
        roots=[]
        for r in out:
            parent=self.author_roots.get(r['id'])
            if parent in visible:replies.setdefault(parent,[]).append(r)
            else:roots.append(r)
        # Page breaks fall between conversations, including when one
        # unusually long thread needs a page of its own.
        starts=[0]
        ordered=[]
        for root in roots:
            children=replies.get(root['id'],())
            size=len(ordered)-starts[-1]
            if size and size+1+len(children)>60:starts.append(len(ordered))
            ordered.append(root)
            ordered.extend(children)
        page=max(i for i,s in enumerate(starts) if s<=max(0,offset))
        start=starts[page]
        previous=starts[page-1] if page else None
        following=starts[page+1] if page+1<len(starts) else None
        items=[]
        for r in ordered[start:following]:
            item={k:r[k] for k in ('id','code','name','body','tags','title','state','received','published','score','likes','edited','kb','stale','hasDraft','approved','generated','phase','fresh','inquiry','canReply','work','platform','proof','topic','hasAuthorReply')}
            parent=self.author_roots.get(r['id'])
            if parent in visible:item['threadRoot']=parent
            items.append(item)
        return dict(items=items,start=start,prevStart=previous,nextStart=following)

    def listpage(self,p):
        out,bucket,pending,filtered=self.filtered(p)
        page=self.comment_page(out,int(p.get('start',0)))
        vids={w['vid']:w['title'] for w in self.selection['options'] if w['vid']}
        keys=self.scope_keys()
        n=sum(e['scope']=='*' or e['scope'] in keys for e in self.knowledge())
        proofs=Counter(r['proof'] for r in out if r['proof'])
        return dict(**self.selection,**page,topics=dict(self.topics),topicLabels=TOPIC_LABELS,topicOrder=list(TOPIC_LABELS),proofs=dict(proofs),totals=dict(self.totals),intake=self.recent,knowledgeCount=n,total=len(out),filtered=filtered,all=len(self.scoped),bucket=bucket,pending=pending,videos=list(vids.items()),demo=self.demo,version=VER,labels=LABELS,hasAssistant=(self.root/'浏览器助手'/'manifest.json').is_file())
    def export(self,p,template=False):
        dest=self.root/'导出';dest.mkdir(exist_ok=True)
        fp=dest/(('评论导入模板' if template else '筛选结果')+'-'+stamp()+'.csv')
        def safe(v):
            s=str(v or '')
            return "'"+s if s.lstrip().startswith(('=','-','+','@')) else s
        with fp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f)
            head=['用户昵称','评论内容','发布时间','评论ID','视频标题','视频链接','视频ID','用户标识','父评论ID','点赞数','所属账号','平台']
            w.writerow(head if template else head+['分类','状态','草稿','本机编号','咨询类别'])
            if not template:
                a=self.filtered(p)[0]
                for s in a:
                    r=self.get(s['id']);vals=[r[k] for k in ['name','body','published','cid','title','url','vid','uid','parent','likes','account']]
                    w.writerow(list(map(safe,vals+[PLATFORMS[s['platform']],'、'.join(LABELS[int(t)] for t in s['tags'].split(',')),s['phase'],r['draft'],s['code'],TOPIC_LABELS.get(s['topic'],'')])))
        return fp

    def change(self,op,p):
        idx=p['id'];row=self.detail(idx);db=self.conn
        must(row['signature']==p['signature'],'当前选择已变化。')
        text=clean(p.get('draft'))
        must(len(text)<=3000,'草稿不能超过 3000 字。')
        with db:
            if op in ('state','send','save','tag','topic'):
                db.execute('BEGIN IMMEDIATE')
                row=self.detail(idx)
                must(row['signature']==p['signature'] and row['revision']==p.get('revision',0),'处理记录已变化，请刷新。')
                if op!='tag':must(row['canReply'],'已处理、锁定或待核对的评论不能再次操作。')
            if op=='topic':
                choice=p.get('topicChoice')
                must(row['inquiry'] and (choice=='' or choice in TOPIC_LABELS),'请选择有效的咨询分类。')
                must(row['topicChoice']==p.get('previousChoice'),'咨询分类已变化，请刷新。')
                if choice!=row['topicChoice']:
                    if choice:
                        db.execute('INSERT OR REPLACE INTO inquiry_choices(ref,topic) VALUES(?,?)',(idx,choice))
                    else:db.execute('DELETE FROM inquiry_choices WHERE ref=?',(idx,))
                    self.event(idx,'调整咨询分类',TOPIC_LABELS.get(choice,'自动识别'))
            if op=='tag':
                tags=sorted(set(int(t) for t in p['tags']))
                must(tags and all(0<=v<8 for v in tags) and row['tags']!='8','请选择分类。')
                db.execute("UPDATE comments SET tags=?,modified=1,score=?,edited=?,reason='人工分类' WHERE id=?",(','.join(map(str,tags)),max([88,93,100,65,78,52,10,0][i] for i in tags),now(),idx))
                self.event(idx,'调整分类','、'.join(LABELS[t] for t in tags))
            if op=='state':
                must(row['tags']!='8','作者回复仅用于上下文。')
                state=p['state'];must(state in ('已回复','已归档'),'请先核实回复结果。')
                self.record_reply(idx,'已回复' if state=='已回复' else '无需回复','人工','手动标记',text if state=='已回复' else '',kind='manual')
                db.execute('UPDATE comments SET state=?,edited=? WHERE id=?',(state,now(),idx))
                self.event(idx,'手动标记'+state,text if state=='已回复' else '')
            if op in ('save','state','send') or (op=='tag' and row['canReply']):
                if row['draft']!=text:
                    if not text:db.execute('DELETE FROM draft_review WHERE ref=?',(idx,))
                    else:db.execute("UPDATE draft_review SET checked='' WHERE ref=?",(idx,))
                db.execute('UPDATE comments SET draft=? WHERE id=?',(text,idx))
                if op=='save':self.event(idx,'保存草稿',text)
            if op=='send':
                checked=self.detail(idx)
                must(not checked['stale'],'原知识已变化，需重新审核。')
                must(checked['ready'] and text and p.get('confirm')==row['cid'] and checked['approved'] and
                     checked['basis']==p.get('basis'),'无法发送，需有效授权、可定位的原评论和逐条确认。')
                db.execute("UPDATE comments SET state='待核对',edited=? WHERE id=?",(now(),idx))
                self.record_reply(idx,'待核对',clean(p.get('operator'))[:60] or '人工','已请求发送，需核对平台回执',text)
                self.event(idx,'已请求发送，需核对平台回执',text)
        self.cache=None
        if op=='send':
            try:receipt=connect.reply(row['account'],row['vid'],self.session[1],row['cid'],text)
            except Exception:raise ValueError('未能确认发送结果。请先在抖音核实，系统不会自动重发。') from None
            with db:
                db.execute("UPDATE comments SET state='已回复',receipt=?,edited=? WHERE id=?",(receipt,now(),idx))
                self.record_reply(idx,'已回复',clean(p.get('operator'))[:60] or '人工','平台回执 '+str(receipt),text)
                self.event(idx,'平台已受理',text)
        return self.detail(idx)
    def sync(self,p):
        must(not self.demo,'先退出示例。')
        info=[clean(p.get(k)) for k in ('openid','item','token')]
        account,item,token=info
        if not token and self.session and self.session[0]==account:token=self.session[1]
        totals=Counter();self.session=None;run=secrets.token_hex(16)
        def put(batch,pid):
            vals=[dict(normal(x),parent=pid) for x in batch]
            totals.update(self.ingest(vals,dict(account=account,item=item,title=p.get('title'),url=p.get('url')),'抖音授权',True,run=run))
        try:
            connect.fetch(account,item,token,p.get('replies'),put)
            if not totals:put([],'')
            self.session=(account,token)
        except Exception as ex:
            if not totals:raise
            return dict(totals,site='dy',work=group_key('dy',account,item),warning='仅获取部分，'+str(ex))
        return dict(totals,site='dy',work=group_key('dy',account,item))
    def call(self,op,p):
        if op in ('send','save','state','tag','topic','reply.record','kb.copy','kb.generate','kb.approve','open'):
            self.scoped_check(p)
        if op.startswith('kb.'):return self.kb_call(op,p)
        if op.startswith(('web.','latest.')):return self.web.call(self,op,p)
        if op in ('sync','upgrade') and self.web.busy():raise ValueError('请先结束浏览器任务。')
        if op=='reply.record':return self.handle_reply(p)
        if op=='list':return self.listpage(p)
        if op=='detail':return self.detail(p['id'])
        if op=='sync':return self.sync(p)
        if op=='disconnect':self.session=None;return True
        if op in ('state','tag','topic','save','send'):return self.change(op,p)
        if op=='preview':
            self.preview=None
            raw=parse(p.get('text',''),p.get('file',''),p.get('base64',''))
            must(0<len(raw)<=50000,'未找到评论或超过单批 5 万条限制。')
            cfg={k:clean(p.get(k)) for k in ('url','title','account','item','platform')}
            if cfg['url']:must(safeurl(cfg['url']),'请提供支持的作品网址，或改填作品编号。')
            for x in raw:import_scope(x,cfg)
            self.preview=raw,cfg,'文件' if p.get('file') else '粘贴'
            return dict(n=len(raw),rows=raw[:8])
        if op=='import':
            must(self.preview and not self.demo,'请先预览评论。')
            data=self.preview;self.preview=None
            return self.ingest(*data,report_scope=True)
        if op=='batch':
            must(p.get('platform')!='all','请先选择回复平台，再批量处理。')
            # Earlier clients used this call for generic templates. Once a
            # library exists never fall back to a template on a missing answer.
            if self.knowledge():
                plan=self.kb_call('kb.plan',p)
                return self.kb_call('kb.batch',dict(p,token=plan['token']))
            found=self.filtered(p)[0];total=0
            with self.conn:
                for x in found:
                    tags=list(map(int,x['tags'].split(',')))
                    val=draft(tags,x['body'])
                    if val and x['canReply']:
                        total+=self.conn.execute("UPDATE comments SET draft=? WHERE id=? AND draft=''",(val,x['id'])).rowcount
            self.cache=None
            return total
        if op=='backup' or op=='migrate':return self.reveal(self.backup(op=='migrate'))
        if op in ('template','export'):return self.reveal(self.export(p,op=='template'))
        if op=='open':
            url=safeurl(self.get(p['id'])['url'])
            must(url,'此条评论没有作品链接。')
            os.startfile(url);return True
        if op=='source':
            os.startfile('https://github.com/wangbaocheng123-hash/instant-ai-finance/tree/main/%E9%98%BF%E6%9C%A8%E5%AE%A2%E6%9C%8D');return True
        if op=='records':return rows(self.conn,'SELECT * FROM batches ORDER BY id DESC LIMIT 40')
        if op=='ocr':
            data=base64.b64decode(p['base64'],validate=True)
            must(len(data)<=15*1024**2,'请使用小于 15 MB 的截图。')
            with tempfile.TemporaryDirectory(dir=self.local) as temp:
                img=Path(temp)/'input.png';img.write_bytes(data)
                ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
                result=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(HERE/'ocr.ps1'),str(img)],capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
                must(result.returncode==0,'请检查 Windows 中文 OCR 语言包，或裁剪为只含评论的截图。')
                return ocrlines(result.stdout.decode('utf8').splitlines())
        if op in ('daily.check','daily.status','check','upgrade'):
            from update import update
            return update(self,op,p)
        raise ValueError('不支持该操作。')
    def reveal(self,fp):
        subprocess.Popen(['explorer.exe','/select,',str(fp)])
        return str(fp)

def main():
    sys.stdin.reconfigure(encoding='utf8')
    sys.stdout.reconfigure(encoding='utf8')
    root=HERE.parent
    desk=Desk(root);active=desk
    for line in sys.stdin:
        i=0
        try:
            pkt=json.loads(line);i=pkt['id'];op=pkt['op'];params=pkt.get('p') or {}
            if op=='demo':
                must(not desk.web.busy(),'请先结束浏览器任务。')
                if active is not desk:active.conn.close()
                active=Desk(root,True) if params.get('on') else desk
                value=True
            else:value=active.call(op,params)
            output={'id':i,'value':value}
        except Exception as e:
            message=str(e) if type(e)==ValueError else '操作未完成，请核对文件格式、数据和可用空间。'
            if type(e)!=ValueError:
                sys.stderr.write(type(e).__name__+' at line '+str(traceback.extract_tb(e.__traceback__)[-1].lineno)+'\n')
            output={'id':i,'error':message[:250]}
        print(json.dumps(output,ensure_ascii=True),flush=True)
    desk.web.close()
    desk.conn.close()
if __name__=='__main__':main()
