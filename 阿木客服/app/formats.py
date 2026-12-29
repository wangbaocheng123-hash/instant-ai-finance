"""Read only the fields needed for customer support. Never evaluate cell formulas."""
import base64, csv, io, json, re, zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET
from urllib.parse import urlsplit

NAMES={
    'name':'昵称 用户昵称 用户名 评论人 评论者 客户 粉丝昵称 姓名 author_name name nickname nick_name author user_name',
    'uid':'用户标识 用户ID 用户id uid author_uid comment_user_id user_id',
    'body':'评论 评论内容 评论正文 评论文本 内容 原评论 正文 文本 text body content comment_text comment',
    'cid':'评论ID 评论id 评论编号 评论标识 cid comment_id source_comment_id',
    'parent':'父评论ID 回复目标评论ID 父评论编号 parent_id parent_source_comment_id parent_comment_id reply_to_comment_id',
    'title':'作品 作品名称 作品标题 视频 视频名称 视频标题 title video_title caption',
    'url':'作品链接 视频链接 视频地址 分享链接 来源 链接 url video_url share_url aweme_url',
    'vid':'作品ID 视频ID aweme_id video_id item_id vid',
    'account':'所属账号 账号 抖音号 运营账号 博主 account account_name',
    'published':'时间 评论时间 发布时间 发表时间 日期 published_at created_at create_time time date',
    'likes':'点赞数 点赞 获赞 点赞量 like_count likes digg_count',
    'mine':'作者本人 是否博主本人 是否作者 is_creator is_author',
}
KEY={x.lower():k for k,v in NAMES.items() for x in (v+' '+k).split()}
def normal(row):
    out={}
    for key,val in row.items():
        k=KEY.get(str(key).replace('\ufeff','').strip().lower())
        if k and isinstance(val,(str,int,float)) and str(val).strip():
            out.setdefault(k,str(val).strip())
    if isinstance(row.get('user'),dict):
        u=row['user']
        out.setdefault('name',u.get('nickname',''))
        out.setdefault('uid',u.get('uid',''))
    if row.get('kind') in ['author','author_comment','author_reply']:out['mine']='1'
    return out

def safeurl(value):
    if 'xiaohongshu.com' in str(value) or '/note/' in str(value):
        from browser import work_url
        try:return work_url(str(value).strip())['canonical']
        except ValueError:return ''
    m=re.search(r'https://[a-zA-Z0-9.-]+\.douyin\.com(?:/[^\s，。；、“”]*)?',str(value).strip())
    if not m:return ''
    link=m.group(0)
    if '\\' in link or len(link)>2000:return ''
    u=urlsplit(link)
    if u.hostname not in ('www.douyin.com','v.douyin.com','creator.douyin.com','m.douyin.com'):return ''
    v=re.search(r'(?:/video/|modal_id=)(\d+)',link)
    if v:return 'https://www.douyin.com/video/'+v.group(1)
    return 'https://'+u.hostname+(u.path or '/')

def date_text(x):
    x=str(x or '').strip()
    if not x:return ''
    try:
        if re.fullmatch(r'\d{10}|\d{13}',x):return datetime.fromtimestamp(int(x)/(1000 if len(x)==13 else 1)).strftime('%Y-%m-%d %H:%M:%S')
        if re.fullmatch(r'\d{5}(\.\d+)?',x):return (datetime(1899,12,30)+timedelta(days=float(x))).strftime('%Y-%m-%d %H:%M:%S')
        return datetime.fromisoformat(x.replace('/','-')).astimezone().strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError,OSError,OverflowError):
        return x[:55]

def excel(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist())>60_000_000:raise ValueError('表格偏大，请另存为 CSV 分批导入。')
        def xml(path):
            raw=z.read(path)
            if b'<!DOCTYPE' in raw.upper():raise ValueError('仅支持标准 XLSX。')
            return ET.fromstring(raw)
        def strings(e):return ''.join(k.text or '' for k in e.findall('.//{*}t'))
        ss=[strings(e) for e in xml('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
        sheets=sorted(f for f in z.namelist() if re.fullmatch('xl/worksheets/sheet[0-9]+.xml',f))
        if not sheets:raise ValueError('未找到数据表。')
        for row in xml(sheets[0]).findall('.//{*}row'):
            vals=[]
            for cell in row.findall('{*}c'):
                pos=0
                for c in re.match('[A-Z]*',cell.get('r','')).group():pos=pos*26+ord(c)-64
                if pos>512:break
                vals.extend(['']*max(0,pos-len(vals)-1))
                val=cell.findtext('{*}v','')
                if cell.get('t')=='s':val=ss[int(val)]
                if cell.get('t')=='inlineStr':val=strings(cell)
                vals.append(val)
            if any(vals):yield vals

def table(rows,header_required):
    first=next(rows,[])
    keys=[KEY.get(s.strip().lower().lstrip('\ufeff')) for s in first]
    if 'body' not in keys:
        if header_required:raise ValueError('表头需要“评论内容”列，请使用模板。')
        keys=['name','body','published','cid','title','url']
        yield dict(zip(keys,first))
    for r in rows:
        if any(r):yield {k:v for k,v in zip(keys,r) if k and v.strip()}

def jsonrows(obj,parent=''):
    if isinstance(obj,dict):
        if not normal(obj).get('body'):
            for key in ['comments','list','rows','data','items','threads']:
                if isinstance(obj.get(key),(dict,list)):
                    yield from jsonrows(obj[key],parent);return
            raise ValueError('JSON 中未找到评论内容。')
        obj=[obj]
    if not isinstance(obj,list):raise ValueError('请提供评论列表。')
    for item in obj:
        if not isinstance(item,dict):continue
        objrow=normal(item)
        if parent:objrow.setdefault('parent',parent)
        yield objrow
        for k in ['replies','reply_comments','reply_comment']:
            if isinstance(item.get(k),list):yield from jsonrows(item[k],objrow.get('cid',''))

def parse(text='',filename='',encoded=''):
    ext=filename.rsplit('.',1)[-1].lower()
    if encoded:
        data=base64.b64decode(encoded,validate=True)
        if len(data)>15*1024**2:raise ValueError('单个文件限 15 MB，请分批导入。')
        if ext=='xlsx':return list(table(excel(data),True))
        try:text=data.decode('utf-8-sig')
        except UnicodeError:text=data.decode('gb18030')
    text=text.strip().lstrip('\ufeff')
    if not text:raise ValueError('还没有评论。')
    if ext=='json' or re.match(r'^(?:\[\s*\{|\{\s*")',text):
        return list(jsonrows(json.loads(text)))
    if '\t' in text.splitlines()[0] or ext in ('csv','tsv') or (',' in text.splitlines()[0] and 'body' in [KEY.get(z.strip('" ')) for z in text.splitlines()[0].split(',')]):
        sep='\t' if '\t' in text.splitlines()[0] else ','
        return list(table(csv.reader(io.StringIO(text),delimiter=sep),ext in ('csv','tsv')))
    lines=[s.strip() for s in text.splitlines() if s.strip()]
    if any(re.match(r'^(?:\d+(?:秒|分钟|小时|天|周|月)前|昨天|刚刚|\d{1,2}-\d{1,2}).{0,16}(?:$|回复)',s) for s in lines):
        return [single(line) for line in ocrlines(lines).splitlines() if line]
    return [single(line) for line in lines]

def single(line):
    m=re.match(r'^([^:：]{1,24})[：:]\s*(.+)$',line)
    return {'name':m[1].strip(),'body':m[2].strip()} if m else {'body':line}

def ocrlines(lines):
    """Split common Douyin screenshot rows; the result is always editable before import."""
    parts=[]; block=[]
    def flush():
        if not block:return
        if len(block)==1:parts.append(block[0])
        else:parts.append(block[0]+'：'+''.join(block[1:]))
        block.clear()
    for line in lines:
        line=re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])','',line.strip())
        if re.search(r'^(?:昨天|今天|刚刚|\d+\s*(?:秒|分钟|小时|天|周|月|年)前|\d{1,2}[-/]\d{1,2}(?:\D|$)|\d{4}[-/]\d\d[-/]\d\d|回复$)',line):
            flush();continue
        if not line or re.fullmatch(r'(?:共?\d*条?评论.*|展开.*回复|作者|赞|置顶|全部评论|[♡♥…]+)',line):continue
        if not block and line.isdigit():continue
        if re.match(r'^.{1,18}[：:]',line):flush();parts.append(line);continue
        block.append(line)
    flush()
    return '\n'.join(parts)
