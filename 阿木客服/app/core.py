import sys, os, io, re, csv, time, json, sqlite3, hashlib, subprocess, traceback, tempfile, base64
import zipfile, shutil
from pathlib import Path
from datetime import datetime, timedelta
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from formats import normal, parse, safeurl, date_text, ocrlines
from intent import LABELS, classify, draft, norm, query
from intent import KB_CATEGORIES, AnswerIndex, WOOD_KIND, question_key
import connect, browser
from collections import Counter
VER=browser.version()
def now():return datetime.now().strftime('%Y-%m-%d %H:%M:%S')
def stamp():return datetime.now().strftime('%Y%m%d-%H%M%S-%f')
def clean(x):return str(x or '').replace('\x00','').strip()
def digest(s):return hashlib.sha256(json.dumps(s,ensure_ascii=False).encode()).hexdigest()
def rows(db,sql,*values):return [dict(r) for r in db.execute(sql,values)]
def must(ok,msg):
    if not ok:raise ValueError(msg)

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
def work_key(row):
    """A title alone (including an empty one) is never a work identifier."""
    vid=row['vid']
    if not vid:return ''
    if not vid.startswith(('dy:','xhs:')) and row.get('url'):
        try:
            page=browser.work_url(row['url'])
            if vid in (page['item'],page['canonical']):
                vid=page['platform']+':'+page['item']
        except ValueError:pass
    if vid==row['title'] or vid.startswith(('http://','https://')):return ''
    return digest([row['account'],vid])


def kb_filter(r,choice):
    pending=r['state']=='待回复'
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
        self.db=self.local/'阿木客服.sqlite3'
        self.conn=db=sqlite3.connect(':memory:' if demo else self.db,timeout=6)
        db.row_factory=sqlite3.Row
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
        CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, ts TEXT,label TEXT,added INT,duplicate INT,skipped INT);
        """)
        self.books=None
        self.preview=None;self.session=None;self.cache=None;self.web=browser.Tasks()
        if demo:
            self.ingest([dict(name=n,body=b,uid=n,cid=str(200+i),published=now(),title='一块木头做成的鲁班凳' if i!=9 else '木制鲁班锁') for i,(n,b) in enumerate(DEMO)],{},'示例')
    def backup(self,migrate=False):
        must(not self.demo,'请先退出示例。')
        out=self.root/('迁移包' if migrate else '备份');out.mkdir(exist_ok=True)
        file=out/('阿木客服-'+stamp()+'.zip')
        with tempfile.TemporaryDirectory(dir=self.local) as td:
            ptr=Path(td)/self.db.name
            temp=sqlite3.connect(ptr)
            try:
                self.conn.backup(temp)
                must(temp.execute('PRAGMA integrity_check').fetchone()[0]=='ok','数据库校验没有通过。')
            finally:temp.close()
            h=hashlib.sha256(ptr.read_bytes()).hexdigest()
            with zipfile.ZipFile(file.with_suffix('.tmp'),'w',zipfile.ZIP_DEFLATED) as z:
                z.write(ptr,'资料/'+ptr.name)
                z.writestr('资料/校验.txt',h)
                if migrate:
                    for name in ['阿木客服.exe','使用说明.txt','创建桌面快捷方式.cmd']:
                        z.write(self.root/name,name)
                    for folder in ['程序','运行库','界面组件']:
                        must((self.root/folder).is_dir(),'组件不齐，未生成迁移包。')
                        for f in (self.root/folder).rglob('*'):
                            if f.is_file() and '__pycache__' not in f.parts:
                                z.write(f,f.relative_to(self.root).as_posix())
            with zipfile.ZipFile(file.with_suffix('.tmp')) as z:must(z.testzip() is None,'压缩包校验失败。')
            file.with_suffix('.tmp').rename(file)
        return file
    def event(self,key,action,detail=''):
        self.conn.execute('INSERT INTO history(ref,ts,event,detail) VALUES (?,?,?,?)',(key,now(),action,detail))
    def ingest(self,raw,defaults,source='文件',official=False,preserve=False):
        db=self.conn;added=dups=bad=0
        samples=[(x[0],int(x[1].split(',')[0])) for x in db.execute('SELECT body,tags FROM comments WHERE modified=1 ORDER BY edited DESC LIMIT 150') if not x[1].startswith('8')]
        moment=now()
        floor=db.execute('SELECT coalesce(max(id),0) FROM comments').fetchone()[0] if preserve else 0
        with db:
            for x in raw:
                x={k:clean(v) for k,v in x.items()}
                body=x.get('body','')
                if not body or len(body)>12000 or any(len(v)>12000 for v in x.values()):bad+=1;continue
                name=x.get('name') or '未提供昵称'
                account=defaults.get('account') or x.get('account') or '阿木爷爷'
                title=x.get('title') or defaults.get('title') or ''
                url=safeurl(x.get('url') or defaults.get('url',''))
                vid=defaults.get('item') or x.get('vid') or (url.split('/')[-1] if '/video/' in url else '') or url or title
                if not url and re.fullmatch(r'\d{15,22}',vid):url='https://www.douyin.com/video/'+vid
                cid=x.get('cid','');parent=x.get('parent') or ''
                if parent=='0':parent=''
                uid=x.get('uid') or ''
                pub=date_text(x.get('published'))
                sig=digest([bool(official),account,vid,cid] if cid else [False,account,vid,parent,uid or name,body,pub])
                try:likes=int(float(x.get('likes',0)))
                except (ValueError,OverflowError):likes=0
                old=db.execute('SELECT id,body,uid FROM comments WHERE signature=?',(sig,)).fetchone()
                if old:
                    if old['body']!=body or (uid and old['uid'] and old['uid']!=uid):bad+=1;continue
                    db.execute("UPDATE comments SET likes=max(likes,?),url=coalesce(nullif(url,''),?),title=coalesce(nullif(title,''),?) WHERE id=?",(likes,url,title,old['id']))
                    dups+=1;continue
                mine=x.get('mine','').lower() in ('1','是','true') or (official and account==uid)
                tags,score,reason=classify(body,samples,mine)
                db.execute('''INSERT INTO comments(signature,source,account,vid,title,url,cid,parent,uid,name,body,likes,published,received,tags,score,reason,state)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(sig,source,account,vid,title,url,cid,parent,uid,name,body,likes,pub,moment,','.join(map(str,tags)),score,reason,'已归档' if mine or 7 in tags else '待回复'))
                added+=1
            if added:
                db.execute("""UPDATE comments AS c SET state='已回复',edited=? WHERE c.id>? AND state='待回复' AND cid<>'' AND
                 EXISTS (SELECT 1 FROM comments r WHERE r.account=c.account AND r.vid=c.vid AND r.parent=c.cid AND r.tags='8')""",(moment,floor))
            db.execute('INSERT INTO batches(ts,label,added,duplicate,skipped) VALUES(?,?,?,?,?)',(moment,source,added,dups,bad))
        self.cache=None
        return dict(added=added,duplicate=dups,skipped=bad)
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

    def kb_call(self,op,p):
        idx=int(p.get('id') or 0)
        entries=self.knowledge()
        if op=='kb.list':
            self.filtered({})
            counts=Counter(i for r in self.cache for i in r['refs'])
            return dict(categories=KB_CATEGORIES,works=list(self.works().values()),
                entries=[dict(e,hits=counts[e['id']]) for e in entries])
        if op in ('kb.put','kb.delete','kb.preview'):
            old=next((e for e in entries if e['id']==idx),None)
            if idx:must(old and old['revision']==p.get('revision'),'条目已变化，请重新打开知识库。')
            if op!='kb.delete':
                item=self.edit_entry(p)
                if op=='kb.preview':
                    self.filtered({})
                    probe=AnswerIndex([dict(item,id=idx,enabled=1)]+[e for e in entries if e['id']!=idx])
                    samples=[];n=conflict=0
                    for r in self.cache:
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
            found=self.filtered(p)[0]
            targets=[r for r in found if r['state']=='待回复' and r['kb']=='match' and not r['hasDraft']]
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
        if op=='kb.copy':
            must(row['draft'] and not row['stale'],'原知识已更改，请重新生成或核对后审核通过。')
            return row['draft']
        must(row['state']=='待回复' and row['kb']!='skip','只能为待回复的用户评论准备回复。')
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
        row['code']='A%05d'%row['id']
        row['history']=rows(self.conn,'SELECT ts,event,detail FROM history WHERE ref=? ORDER BY id DESC LIMIT 10',row['id'])
        mark=self.conn.execute('SELECT basis,checked FROM draft_review WHERE ref=?',(row['id'],)).fetchone()
        row.update(self.annotated(row,dict(mark) if mark else None))
        row['scope']=work_key(row)
        row['choices']=self.match(row)[1]
        row['suggestion']=row['choices'][0]['answer'] if row['kb']=='match' else ''
        row['template']=draft(list(map(int,row['tags'].split(','))),row['body'])
        row['ready']=bool(self.session and row['source']=='抖音授权' and row['account']==self.session[0] and row['cid'] and not row['receipt'] and row['state']=='待回复' and row['tags']!='8')
        row['related']=[]
        if row['uid']:
            row['related']=rows(self.conn,'SELECT id,body,state FROM comments WHERE uid=? AND account=? AND id<>? ORDER BY id DESC LIMIT 8',row['uid'],row['account'],row['id'])
        row['thread']=[]
        if row['cid'] or row['parent']:
            pid=row['parent'] or row['cid']
            row['thread']=rows(self.conn,'SELECT id,name,body FROM comments WHERE account=? AND vid=? AND id<>? AND (cid=? OR parent=?) ORDER BY id LIMIT 25',row['account'],row['vid'],row['id'],pid,pid)
        return row
    def filtered(self,p):
        if self.cache is None:
            self.cache=rows(self.conn,'SELECT id,name,body,tags,state,title,vid,cid,published,received,score,likes,uid,account,edited,reason,url,draft FROM comments')
            count=Counter((r['account'],r['uid']) for r in self.cache if r['uid'])
            marks={m['ref']:m for m in rows(self.conn,'SELECT * FROM draft_review')}
            for r in self.cache:
                r.update(self.annotated(r,marks.get(r['id'])))
                r['code']='A%05d'%r['id']
                r['multi']=count[(r['account'],r['uid'])]>1 if r['uid'] else False
                r['text']=norm(' '.join([r['name'],r['title'],r['body'],r['code'],r['cid']]))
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
        bucket=[0]*len(LABELS);pending=0;out=[];filtered=0
        for r in self.cache:
            if not kb_filter(r,p.get('knowledge','')):continue
            if exact_code and r['id']!=int(exact_code[1]):continue
            if state and r['state']!=state:continue
            if p.get('video') and p['video']!=r['vid']:continue
            if days and (r['published'] or r['received'])[:10]<limit:continue
            if repeat and not r['multi']:continue
            if price and not re.search('多少[钱米]|价格|什么价|怎么卖|多少钱|几块|报价|卖多少|价位|多钱|询价',r['body']):continue
            group=list(map(int,r['tags'].split(',')))
            if any(t not in group for t in tags) or any(w not in r['text'] for w in words):continue
            filtered+=1
            for t in group:bucket[t]+=1
            if tag!='' and int(tag) not in group:continue
            out.append(r)
            if r['state']=='待回复':pending+=1
        order=p.get('order')
        out.sort(key=lambda r:(r['score'] if order=='score' else r['likes'] if order=='likes' else 0,r['published'] or r['received'],r['id']),reverse=True)
        return out,bucket,pending,filtered
    def listpage(self,p):
        out,bucket,pending,filtered=self.filtered(p)
        start=max(0,min(int(p.get('start',0)),max(0,(len(out)-1)//60*60)))
        items=[{k:r[k] for k in ('id','code','name','body','tags','title','state','received','published','score','likes','edited','kb','stale','hasDraft','approved','generated')} for r in out[start:start+60]]
        vids={r['vid']:r['title'] or r['vid'] for r in self.cache if r['vid']}
        return dict(knowledgeCount=len(self.knowledge()),items=items,total=len(out),filtered=filtered,all=len(self.cache),bucket=bucket,pending=pending,start=start,videos=list(vids.items()),demo=self.demo,version=VER,labels=LABELS,hasAssistant=(self.root/'浏览器助手'/'manifest.json').is_file())
    def export(self,p,template=False):
        dest=self.root/'导出';dest.mkdir(exist_ok=True)
        fp=dest/(('评论导入模板' if template else '筛选结果')+'-'+stamp()+'.csv')
        def safe(v):
            s=str(v or '')
            return "'"+s if s.lstrip().startswith(('=','-','+','@')) else s
        with fp.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f)
            head=['用户昵称','评论内容','发布时间','评论ID','视频标题','视频链接','视频ID','用户标识','父评论ID','点赞数','所属账号']
            w.writerow(head if template else head+['分类','状态','草稿','本机编号'])
            if not template:
                a=self.filtered(p)[0]
                for s in a:
                    r=self.get(s['id']);vals=[r[k] for k in ['name','body','published','cid','title','url','vid','uid','parent','likes','account']]
                    w.writerow(list(map(safe,vals+['、'.join(LABELS[int(t)] for t in r['tags'].split(',')),r['state'],r['draft'],s['code']])))
        return fp

    def change(self,op,p):
        idx=p['id'];row=self.get(idx);db=self.conn
        must(row['signature']==p['signature'],'当前选择已变化。')
        text=clean(p.get('draft'))
        must(len(text)<=3000,'草稿不能超过 3000 字。')
        with db:
            if op=='tag':
                tags=sorted(set(int(t) for t in p['tags']))
                must(tags and all(0<=v<8 for v in tags) and row['tags']!='8','请选择分类。')
                db.execute("UPDATE comments SET tags=?,modified=1,score=?,edited=?,reason='人工分类' WHERE id=?",(','.join(map(str,tags)),max([88,93,100,65,78,52,10,0][i] for i in tags),now(),idx))
                self.event(idx,'调整分类','、'.join(LABELS[t] for t in tags))
            if op=='state':
                must(row['tags']!='8','作者回复仅用于上下文。')
                state=p['state'];must(state in ('待回复','已回复','已归档'),'未知状态。')
                db.execute('UPDATE comments SET state=?,edited=? WHERE id=?',(state,now(),idx))
                self.event(idx,'手动标记'+state,text if state=='已回复' else '')
            if op in ('save','state','tag','send'):
                if row['draft']!=text:
                    if not text:db.execute('DELETE FROM draft_review WHERE ref=?',(idx,))
                    else:db.execute("UPDATE draft_review SET checked='' WHERE ref=?",(idx,))
                db.execute('UPDATE comments SET draft=? WHERE id=?',(text,idx))
                if op=='save':self.event(idx,'保存草稿',text)
            if op=='send':
                checked=self.detail(idx)
                must(not checked['stale'],'原知识已变化，需重新审核。')
                must(checked['ready'] and text and p.get('confirm')==row['cid'],'无法发送，需有效授权、可定位的原评论和逐条确认。')
                db.execute("UPDATE comments SET state='待核对',edited=? WHERE id=?",(now(),idx))
                self.event(idx,'已请求发送，需核对平台回执',text)
        self.cache=None
        if op=='send':
            try:receipt=connect.reply(row['account'],row['vid'],self.session[1],row['cid'],text)
            except Exception:raise ValueError('未能确认发送结果。请先在抖音核实，系统不会自动重发。') from None
            with db:
                db.execute("UPDATE comments SET state='已回复',receipt=?,edited=? WHERE id=?",(receipt,now(),idx))
                self.event(idx,'平台已受理',text)
        return self.detail(idx)
    def sync(self,p):
        must(not self.demo,'先退出示例。')
        info=[clean(p.get(k)) for k in ('openid','item','token')]
        account,item,token=info
        if not token and self.session and self.session[0]==account:token=self.session[1]
        totals=Counter();self.session=None
        def put(batch,pid):
            vals=[dict(normal(x),parent=pid) for x in batch]
            totals.update(self.ingest(vals,dict(account=account,item=item,title=p.get('title'),url=p.get('url')),'抖音授权',True))
        try:
            connect.fetch(account,item,token,p.get('replies'),put)
            self.session=(account,token)
        except Exception as ex:
            if not totals:raise
            return dict(totals,warning='仅获取部分，'+str(ex))
        return dict(totals)
    def call(self,op,p):
        if op.startswith('kb.'):return self.kb_call(op,p)
        if op.startswith(('web.','latest.')):return self.web.call(self,op,p)
        if op in ('sync','upgrade') and self.web.busy():raise ValueError('请先结束浏览器任务。')
        if op=='list':return self.listpage(p)
        if op=='detail':return self.detail(p['id'])
        if op=='sync':return self.sync(p)
        if op=='disconnect':self.session=None;return True
        if op in ('state','tag','save','send'):return self.change(op,p)
        if op=='preview':
            self.preview=None
            raw=parse(p.get('text',''),p.get('file',''),p.get('base64',''))
            must(0<len(raw)<=50000,'未找到评论或超过单批 5 万条限制。')
            cfg={k:clean(p.get(k)) for k in ('url','title','account')}
            must(not cfg['url'] or safeurl(cfg['url']),'请提供抖音或小红书作品网址，或留空。')
            self.preview=raw,cfg,'文件' if p.get('file') else '粘贴'
            return dict(n=len(raw),rows=raw[:8])
        if op=='import':
            must(self.preview and not self.demo,'请先预览评论。')
            data=self.preview;self.preview=None
            return self.ingest(*data)
        if op=='batch':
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
                    if val and x['state']=='待回复':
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
        if op=='check' or op=='upgrade':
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
