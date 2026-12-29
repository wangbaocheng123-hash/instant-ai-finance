import sys, os, io, re, csv, time, json, sqlite3, hashlib, subprocess, traceback, tempfile, base64
import zipfile, shutil
from pathlib import Path
from datetime import datetime, timedelta
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from formats import normal, parse, safeurl, date_text, ocrlines
from intent import LABELS, classify, draft, norm, query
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
        CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, ts TEXT,label TEXT,added INT,duplicate INT,skipped INT);
        """)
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
    def ingest(self,raw,defaults,source='文件',official=False):
        db=self.conn;added=dups=bad=0
        samples=[(x[0],int(x[1].split(',')[0])) for x in db.execute('SELECT body,tags FROM comments WHERE modified=1 ORDER BY edited DESC LIMIT 150') if not x[1].startswith('8')]
        moment=now()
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
                db.execute("""UPDATE comments AS c SET state='已回复',edited=? WHERE state='待回复' AND cid<>'' AND
                 EXISTS (SELECT 1 FROM comments r WHERE r.account=c.account AND r.vid=c.vid AND r.parent=c.cid AND r.tags='8')""",(moment,))
            db.execute('INSERT INTO batches(ts,label,added,duplicate,skipped) VALUES(?,?,?,?,?)',(moment,source,added,dups,bad))
        self.cache=None
        return dict(added=added,duplicate=dups,skipped=bad)
    def get(self,idx):
        r=self.conn.execute('SELECT * FROM comments WHERE id=?',(int(idx),)).fetchone()
        must(r,'找不到原评论，请刷新。')
        return dict(r)
    def detail(self,idx):
        row=self.get(idx)
        row['code']='A%05d'%row['id']
        row['history']=rows(self.conn,'SELECT ts,event,detail FROM history WHERE ref=? ORDER BY id DESC LIMIT 10',row['id'])
        row['suggestion']=draft(list(map(int,row['tags'].split(','))),row['body'])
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
            self.cache=rows(self.conn,'SELECT id,name,body,tags,state,title,vid,cid,published,received,score,likes,uid,account,edited,reason FROM comments')
            count=Counter((r['account'],r['uid']) for r in self.cache if r['uid'])
            for r in self.cache:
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
        items=[{k:r[k] for k in ('id','code','name','body','tags','title','state','received','published','score','likes','edited')} for r in out[start:start+60]]
        vids={r['vid']:r['title'] or r['vid'] for r in self.cache if r['vid']}
        return dict(items=items,total=len(out),filtered=filtered,all=len(self.cache),bucket=bucket,pending=pending,start=start,videos=list(vids.items()),demo=self.demo,version=VER,labels=LABELS,hasAssistant=(self.root/'浏览器助手'/'manifest.json').is_file())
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
                db.execute('UPDATE comments SET draft=? WHERE id=?',(text,idx))
                if op=='save':self.event(idx,'保存草稿',text)
            if op=='send':
                must(self.detail(idx)['ready'] and text and p.get('confirm')==row['cid'],'无法发送，需有效授权、可定位的原评论和逐条确认。')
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
        if op.startswith('web.'):return self.web.call(self,op,p)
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
            found=self.filtered(p)[0];total=0
            with self.conn:
                for x in found:
                    tags=list(map(int,x['tags'].split(',')))
                    val=draft(tags,x['body'])
                    if val and x['state']=='待回复':
                        total+=self.conn.execute("UPDATE comments SET draft=? WHERE id=? AND draft=''",(val,x['id'])).rowcount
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
