"""Read only the fields needed for customer support. Never evaluate cell formulas."""
import base64, csv, io, json, re, zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET
from urllib.parse import parse_qs, urlsplit

NAMES={
    'name':'昵称 用户昵称 用户名 评论人 评论者 客户 粉丝昵称 姓名 author_name name nickname nick_name author user_name',
    'uid':'用户标识 用户ID 用户id uid author_uid comment_user_id user_id',
    'body':'评论 评论内容 评论正文 评论文本 内容 原评论 正文 文本 text body content comment_text comment',
    'cid':'评论ID 评论id 评论编号 评论标识 cid comment_id source_comment_id',
    'parent':'父评论ID 回复目标评论ID 父评论编号 parent_id parent_source_comment_id parent_comment_id reply_to_comment_id',
    'title':'作品 作品名称 作品标题 视频 视频名称 视频标题 title video_title caption',
    'url':'作品链接 视频链接 视频地址 分享链接 来源 链接 url video_url share_url aweme_url',
    'vid':'作品ID 视频ID 作品编号 视频编号 笔记ID aweme_id video_id note_id item_id vid',
    'platform':'平台 平台名称 所属平台 来源平台 platform platform_name',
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

# Region is for navigation. Local imports and knowledge use stable platform IDs
# regardless of which region is selected or whether a browser adapter exists.
PLATFORM_GROUPS={
    'cn':{
        'dy':'抖音','xhs':'小红书','wxv':'视频号','bili':'哔哩哔哩',
        'weibo':'微博','baijia':'百家号','penguin':'企鹅号','wechat':'微信公众号',
        'sohu':'搜狐视频','toutiao':'今日头条',
    },
    'global':{'tiktok':'TikTok','youtube':'YouTube','facebook':'Facebook','instagram':'Instagram'},
}
PLATFORMS={k:label for group in PLATFORM_GROUPS.values() for k,label in group.items()}
# Only sites with a browser adapter may enter the tab picker and permission list.
WEB_SITES={
    'dy':dict(label=PLATFORMS['dy'],host='www.douyin.com',builtin=True,kind='作品',hint='使用视频或图文作品的完整网址。'),
    'xhs':dict(label=PLATFORMS['xhs'],host='www.xiaohongshu.com',builtin=True,kind='笔记',hint='从创作后台获取最新发布的笔记，也可以选择其他笔记。'),
    'wxv':dict(label=PLATFORMS['wxv'],host='channels.weixin.qq.com',builtin=False,kind='作品',hint='使用带 objectId 或 feedId 的网页作品详情。只有分享卡片、播放器或未显示评论区时，请改用导入。'),
    'bili':dict(label=PLATFORMS['bili'],host='www.bilibili.com',builtin=False,kind='视频',hint='打开视频后使用地址栏的 BV 或 av 完整链接。若发生跳转，请用最终地址。'),
}
# Before 0.9 only the four original prefixes were reserved. An unclassified
# import could legitimately have a work number such as "weibo:12".
NEW_PREFIXES=set(PLATFORMS)-{'dy','xhs','wxv','bili'}
WORK_PREFIXES=tuple(k+':' for k in PLATFORMS)
_PREFIX=re.compile(r'^('+'|'.join(map(re.escape,PLATFORMS))+r'):(.+)$')
PLATFORMS['other']='未归类'
_PLAT_NAMES={alias.lower():k for k,v in PLATFORMS.items() for alias in (k,v)}
_PLAT_NAMES.update({'douyin':'dy','xiaohongshu':'xhs','微信视频号':'wxv','b站':'bili','bilibili':'bili',
                    '公众号':'wechat','头条':'toutiao','tk':'tiktok','yt':'youtube','fb':'facebook','ig':'instagram'})
_SOURCES={label+suffix:k for k,label in PLATFORMS.items() for suffix in ('','浏览器','授权','导入')}
_BVID=re.compile(r'BV[A-Za-z0-9]{10}|av[0-9]{1,24}')
_DY_HOSTS=('www.douyin.com','m.douyin.com','creator.douyin.com','v.douyin.com')

def _text(x):
    return '' if x is None else str(x).strip()

def work_link(value):
    """Return platform, work ID, and an allowlisted public URL. Never resolve redirects."""
    s=_text(value)
    if len(s)>4096 or '\\' in s or s.count('://')!=1:return None
    m=re.search(r'(?:^|[\s，。；、“”])(?P<link>https://[^\s，。；、“”]+)',s)
    if not m:return None
    try:
        u=urlsplit(m['link'])
        host=u.hostname
        if not host or u.netloc.lower()!=host or not host.isascii():return None
        params=parse_qs(u.query,keep_blank_values=True,max_num_fields=128)
    except ValueError:return None
    if host in _DY_HOSTS:
        if host=='v.douyin.com':
            if re.fullmatch(r'/[A-Za-z0-9_-]{1,100}/?',u.path):return 'dy','','https://'+host+u.path
            return None
        detail=re.fullmatch(r'/(?:share/)?(video|note)/([0-9]{5,24})/?',u.path)
        if detail:
            kind,item=detail.groups()
            if 'modal_id' in params and params['modal_id']!=[item]:return None
        elif len(params.get('modal_id',[]))==1 and re.fullmatch(r'[0-9]{5,24}',params['modal_id'][0]):
            kind,item='video',params['modal_id'][0]
        else:return None
        return 'dy',item,'https://www.douyin.com/'+kind+'/'+item
    if host=='www.xiaohongshu.com':
        note=re.fullmatch(r'/(?:explore|discovery/item|search_result|user/profile/[A-Za-z0-9_-]{1,100})/([a-fA-F0-9]{16,32})/?',u.path)
        if note:return 'xhs',note[1].lower(),'https://www.xiaohongshu.com/explore/'+note[1].lower()
    if host in ('www.bilibili.com','m.bilibili.com','bilibili.com'):
        video=re.fullmatch(r'/video/([^/]+)/?',u.path)
        if video and _BVID.fullmatch(video[1]):return 'bili',video[1],'https://www.bilibili.com/video/'+video[1]
    if host=='channels.weixin.qq.com' and u.path.rstrip('/')=='/web/pages/feed':
        keys=[k for k in ('objectId','feedId') if k in params]
        if len(keys)==1 and len(params[keys[0]])==1:
            item=params[keys[0]][0]
            if re.fullmatch(r'[0-9]{1,24}',item):
                return 'wxv',item,'https://channels.weixin.qq.com/web/pages/feed?'+keys[0]+'='+item
    return None

def safeurl(value):
    info=work_link(value)
    return info[2] if info else ''

def platform_of(row):
    """Read old records without rewriting their identifiers or signatures."""
    vid=_text(row.get('vid'))
    prefix=_PREFIX.fullmatch(vid)
    origin=_text(row.get('source'))
    source=_SOURCES.get(origin)
    if prefix and (prefix[1] not in NEW_PREFIXES or not origin or source==prefix[1]):
        return prefix[1]
    if source:return source
    for value in (row.get('url'),vid if vid.startswith('https://') else ''):
        if value:
            info=work_link(value)
            if info:return info[0]
    return _PLAT_NAMES.get(_text(row.get('platform')).lower(),'other')

def import_scope(row,defaults):
    """Validate one manual row against its import defaults. Return (vid, url)."""
    return import_record(row,defaults)[:2]

def import_record(row,defaults):
    """Also return the platform so new local imports can mark their origin."""
    title=_text(row.get('title')) or _text(defaults.get('title'))
    platforms=set()
    ids=set()
    urls=[]
    for obj in (row,defaults):
        raw=_text(obj.get('platform')).lower()
        if raw and raw not in ('all','auto','全部平台','自动识别'):
            if raw not in _PLAT_NAMES:raise ValueError('无法识别平台，请核对平台列。')
            platforms.add(_PLAT_NAMES[raw])
    explicit=bool(platforms)
    tagged=False
    labels=set()
    def add_link(value):
        info=work_link(value)
        if not info:raise ValueError('请核对作品链接。不支持的链接可留空，并手动填写平台和作品编号。')
        k,item,url=info
        if not item:raise ValueError('请先打开短链接，复制作品完整网址，或留空并手动填写作品编号。')
        platforms.add(k)
        ids.add(item)
        urls.append(url)
    for obj in (row,defaults):
        link=_text(obj.get('url'))
        if link:add_link(link)
    for raw in (_text(row.get('vid')),_text(defaults.get('item'))):
        if not raw:continue
        if raw.startswith('https://'):
            add_link(raw)
            continue
        prefix=_PREFIX.fullmatch(raw)
        if prefix and prefix[1] in NEW_PREFIXES and platforms=={'other'}:
            # Round-trip a pre-0.9 unclassified work exported with its original ID.
            prefix=None
        if prefix:
            tagged=True
            platforms.add(prefix[1])
            raw=prefix[2]
            if raw.startswith('~'):
                labels.add(raw[1:])
                continue
        elif raw==title:continue
        ids.add(raw)
    if len(platforms)>1:raise ValueError('平台、编号前缀或作品链接不一致，请核对。')
    if len(ids)>1 or len(set(urls))>1 or len(labels)>1 or (labels and ids):
        raise ValueError('导入行与所选作品编号或链接不一致，请核对。')
    k=next(iter(platforms),'other')
    item=next(iter(ids),'')
    url=urls[0] if urls else ''
    if k=='other':
        if '://' in item:raise ValueError('请填写作品编号，链接需使用支持的平台网址。')
        return item or title,'',k
    if not item:
        # Local-only group. Never treat a title or an empty label as a knowledge scope.
        return k+':~'+next(iter(labels),title),'',k
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}',item):
        raise ValueError('请填写有效的作品编号，或使用对应平台的完整作品链接。')
    if not tagged and not explicit and url and k in ('dy','xhs'):
        # Pre-0.6 CSV files had no platform column. Preserve the old signature.
        old=_text(row.get('vid')) or _text(defaults.get('item'))
        if old.startswith('https://'):return url,url,k
        return (item if old or '/video/' in url else url),url,k
    if not url:
        if k=='dy' and re.fullmatch(r'[0-9]{15,22}',item):url='https://www.douyin.com/video/'+item
        if k=='xhs' and re.fullmatch(r'[a-fA-F0-9]{16,32}',item):url='https://www.xiaohongshu.com/explore/'+item
        if k=='bili' and _BVID.fullmatch(item):url='https://www.bilibili.com/video/'+item
    return k+':'+item,url,k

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

def jsonrows(obj,parent='',context=None):
    scope=('platform','account','vid','title','url')
    if isinstance(obj,dict):
        outer=normal(obj)
        if not outer.get('body'):
            for key in ['comments','list','rows','data','items','threads']:
                if isinstance(obj.get(key),(dict,list)):
                    inherited=dict(context or {})
                    inherited.update({k:outer[k] for k in scope if outer.get(k)})
                    yield from jsonrows(obj[key],parent,inherited);return
            raise ValueError('JSON 中未找到评论内容。')
        obj=[obj]
    if not isinstance(obj,list):raise ValueError('请提供评论列表。')
    for item in obj:
        if not isinstance(item,dict):continue
        objrow=normal(item)
        for k,v in (context or {}).items():
            if parent and objrow.get(k) and objrow[k]!=v and k!='title':
                raise ValueError('楼内回复的平台、所属账号或作品与主评论不一致。')
            objrow.setdefault(k,v)
        if parent:objrow.setdefault('parent',parent)
        yield objrow
        for k in ['replies','reply_comments','reply_comment']:
            if isinstance(item.get(k),list):
                inherited={key:objrow[key] for key in scope if objrow.get(key)}
                yield from jsonrows(item[k],objrow.get('cid',''),inherited)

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
