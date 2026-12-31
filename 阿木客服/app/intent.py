"""Offline intent recognition: explicit signals, then a character n-gram k-NN model."""
import re, math
from collections import Counter
from functools import lru_cache
LABELS=['购买意向','定制需求','售后问题','产品咨询','商务合作','内容选题','普通互动','疑似广告','作者回复']
SEEDS=[
'求购买链接 这个怎么卖 哪儿能买到啊 求个链接 想入手一件 给宝宝买一套 有卖的吗 多少米 可以下单吗 帮我留一个 哪有同款 想带一个回家 想要一个 求个价格 求购一个',
'能不能换个尺寸 做一个大号的 可以刻上名字吗 按我的图纸做一个 专门做一个 能换个颜色吗 可以按尺寸做吗 来图加工可以吗',
'我的快递没有收到 买回去就坏了 漏发了配件 怎么退货 包裹到哪了 寄来的凳子裂开了 上次买的坏了 申请换货',
'这是什么木头 能用多久 小朋友适合玩吗 有多大尺寸 多重呢 能坐两个人吗 结实吗 用的是哪种材料 可以承重多少 容易发霉吗',
'我们想跟您合作 商务上怎么联系 可以谈谈代理吗 想邀请爷爷来参加活动 有意向做联名吗',
'能发一下详细步骤吗 想跟着学手艺 教我们怎么做吧 下期想看这个 求详细图纸 出个全过程吧 多拍一点制作过程 能慢一点教吗',
'爷爷真厉害 太漂亮了 了不起的手艺 真有意思 喜欢爷爷的视频 厉害了 加油啊',
'免费赚钱加我 兼职刷单来联系我 日入过万加群',
]
def norm(s):return re.sub(r'[\s，。、？！,.!?~…]+','',s.lower())
@lru_cache(maxsize=15000)
def feats(s):
    s=norm(s)[:180]
    d=Counter(s)
    for i in (2,3):
        for j in range(len(s)-i+1):d[s[j:j+i]]+=i
    size=math.sqrt(sum(v*v for v in d.values())) or 1
    return {k:v/size for k,v in d.items()}

def classify(text,custom=(),mine=False):
    if mine:return [8],0,'作者身份由数据源提供'
    t=norm(text)
    has=lambda p:bool(re.search(p,t))
    if has('刷单|加群赚钱|兼职日结|日入过万|涨粉互粉|加[微v]信?领|引流推广|贷款秒批'):return [7],0,'命中推广词，保留原文'
    after=has('退[款换货]|换货|漏发|补发|售后|没收到|没到货|快递到哪|还没发货|发错|坏了|开裂|裂了|已下单|已拍|买(的|了|过|回|完)|买到了|买到手|买到的|拍了|下单了|订单号|物流')
    no=has('不(想|会|要|用|准备|打算|能)?买|买不起|不是(想|要)?买|不卖|不[要想]了|别买|不用了|不需要|只想学|不打算入手')
    # “链接”也可能指木材的连接方式。“再来”需要明确的购买语境。
    link=has(r'求.{0,4}链接|[给发上挂有要买购卖].{0,4}链接|链接.{0,4}(在哪|哪里|发我|给我|有吗|怎么|求|呢)|^链接(吗|呢|在哪)?$')
    rhetorical=has(r'(再买|买个|还买|再来).{0,18}(干嘛|做什么|有啥用|干什么|更快啊)|回头再来|再来(看|学|听|欣赏)|链接(这种|这么|的?技术|的?工艺|木材|木料|木头)|不会链接')
    strong=has(r'下单|求购|求[个下]?链接|发[个下]?链接|给我来|要买|想买|订[购一两]|想要[一两\d个套]|要[一二三两\d]+[件个把套张对]|来[一两\d]+[件个把套张]|留[一两\d]|怎么买|怎么买到|[能可]以?买到|哪[里儿]?[有能可]*买|购买|入手|再买|再来[一两二三\d个件套把张]')
    shopping=strong or link or has('多少钱|多钱|什么价|多少米|几个钱|询价|价格|价钱|报价|怎么卖|咋卖|卖[吗不嘛]|有卖|有货|有现货|购买|能买|可买|店铺|购物车|小黄车|包邮|出售|哪里拍|怎么拍|想要|能寄|运费|哪里有卖')
    cust=has('定[制做]|订[制做]|按.*(尺寸|图纸|规格)|刻[上名字]|做[个一].*(大号|小号)|帮我做|能做个|可[不以]*可以做|来图加工|能换.*颜色')
    business=has('合作|代理|加盟|批发|联名|商务|经销|品牌方|邀[请约]|带货|供货')
    topic=has('想看|下[一期次]|出[一个期]+|教程|过程|想学|教学|教[教我大家一]|怎么[做制作雕拼装]|图纸|多拍|拍[一]?[期个]|详细步骤|原理|慢动作|能讲讲|讲解|制作方法|想跟着学')
    prod=has('什么木|啥木|哪种木|材质|木料|适合|多[大长高重厚宽]|几[岁斤米]|耐用|结实|承重|尺寸|型号|规格|有毒|安全[吗嘛]|什么材料|多久能|怎么保养|能用多久|有多高')
    yes=shopping and (not after or has('再买|再来|还想买')) and not no and not rhetorical
    tags=[i for i,ok in [(2,after),(1,cust and not no),(0,yes),(4,business),(3,prod),(5,topic)] if ok]
    if tags:
        score=max(({2:100,1:93,0:96 if strong else 84,4:78,3:65,5:52})[i] for i in tags)
        return tags,score,'、'.join(LABELS[i] for i in tags)+'，依据原文关键词和否定语境'
    if not no and not rhetorical and len(t)>1:
        f=feats(t); scores=[]
        train=[(s,i) for i,line in enumerate(SEEDS) for s in line.split()]+list(custom)
        for sample,i in train:
            v=feats(sample)
            score=sum(w*f.get(k,0) for k,w in v.items())
            if score>=0.25:scores.append((score,i))
        if scores:
            votes=Counter()
            for a,i in sorted(scores,reverse=True)[:3]:votes[i]+=a**2
            i,weight=votes.most_common(1)[0]
            if weight>.16 and i!=6:return [i],58,'本地相似例句模型建议，需复核'
    return [6],10,'含否定表达，未列入购买意向' if no else '未发现明确需求'

TEMPLATES=[
'您好，谢谢您喜欢！想了解哪一款、要几件呢？我先帮您核实价格和现货。',
'您好，方便说一下想做的款式和大概尺寸吗？我们确认能否制作后再给您答复。',
'您好，让您费心了。请从订单页联系店铺客服说明情况，别在公开评论里留下电话或地址，我们会帮您核对。',
'您好，请问您想了解视频里的哪一款？我帮您核实一下具体规格。',
'感谢您的邀请！可以先简单介绍一下合作方向和需求吗？',
'谢谢您的建议！您最想看哪一步的细节？我们把它记到选题里。',
'谢谢您的喜欢和鼓励！','','']
def draft(tags,text):
    if 7 in tags or 8 in tags:return ''
    if 0 in tags and re.search('链接|怎么买|哪.*买|下单',text):return '谢谢您喜欢！请问您说的是视频里展示的这一款吗？我核实一下购买方式再回复您。'
    return TEMPLATES[tags[0]]

QUERIES=[
'购买意向|想买|要买|有意向|打算买|求购|准备买|有意购买|购买|买家|高意向',
'定制需求|定制|订做|定做','售后问题|售后','产品咨询|咨询产品','商务合作|合作','内容选题|选题|想看什么|想学|教程','普通互动','疑似广告|广告','作者回复']
def query(q):
    q=norm(q)
    def sub(p):
        nonlocal q
        q,num=re.subn(p,' ',q)
        return bool(num)
    done='待回复' if sub('还?没[有]?(?:回复|处理)|未回复|没回[复]?|未处理|待回复|待处理|还没有回') else ('已回复' if sub('已回复|已经回复') else '')
    period=1 if sub('今天|今日') else (7 if sub('最?近[七7]天|本周|这周') else (30 if sub('最?近(三十|30)天|本月') else 0))
    price=sub('问[过了]?(价格|价钱|价)|询价|多少钱')
    repeat=sub('(?:询问|咨询|问)过?(?:[两二2])次(?:以上)?|重复咨询')
    tags=[i for i,p in enumerate(QUERIES) if sub(p)]
    if tags or price or done or period or repeat:
        sub('东西|帮我|请把|所有|一下|找出来|筛出来|列出来|给我|找出|只看|显示|筛选|查找|最近|的客户|的人|的用户|这些|的评论|评论|有没有|问过|关于|看[看]?|把|^请|还没|还|的|和|且|并')
    return tags,period,done,price,repeat,[s for s in q.split() if s]

# Local question matching. Retain content-bearing modifiers (prices, parts,
# dimensions and negations). Similarity alone never authorizes an answer.
KB_CATEGORIES = ['木材知识','木工工艺','工具知识','作品知识','产品知识','评论回复']
WOOD_KIND = 'topic:wood-kind'
WOOD_NOUN = r'(?:木头|木材|木料|木种|树种|木质|木|树|材质|材料)'
WOOD_ASK = re.compile(
    r'(?:视频里|视频中|作品里|画面里)?(?:这|那)?(?:一)?(?:块|个|根|种|段|些)?(?:红色的?|红红的|红的)?'
    r'(?:所?用的?|做的)?(?:是|叫|属于|用的是|用)?(?:什么|啥|哪一种|哪种|哪个|哪类|何种)(?:样的|的)?'
    +WOOD_NOUN+r'(?:做的|制作的|做成的|制成的|名称|名字)?'
    r'|(?:这|那)?(?:个|块|种|根|段)?(?:红色的?)?'+WOOD_NOUN+
    r'(?:是|叫|叫什么|属于|用的|用的是)(?:什么|啥|哪种|哪一种|哪个)?(?:木头|木料|木材|木种|树种|树|木|材质|品种|材料|名字|名称|名)'
    r'|(?:这|那)?(?:个|块|种|根)?(?:木头|木料|木材)(?:叫什么|叫啥|叫啥名|学名是什么)')
ASK = re.compile(r'什么|哪[儿里种个]|怎么|如何|为啥|多久|多[长宽高大厚重少]|几[天米块斤年]|多少钱|吗|么|[?？]|请问|求[个发购教]|想[买要订]|有没|能否|可否|啥|能不能|是不是|是否|叫啥|咋[卖做]|求链接|有链接|价格|报价|求教|定制|有卖')

@lru_cache(maxsize=20000)
def question_key(text):
    s=norm(re.sub(r'\[(?:赞|比心|玫瑰|微笑|抱拳|鼓掌|捂脸|呲牙|大笑|爱心|思考|疑问)\]','',text.strip()))
    if not s or len(s)>300:return ''
    s=re.sub(r'^(?:(?:阿木)?爷爷|师傅|老师傅|老师|您好|你好|麻烦|请教一下|请问一下|请问|请教|问一下|想问下|想问一下|请问下|请告诉我|请问您|您|你){1,5}','',s)
    s=re.sub(r'(?:谢谢您|谢谢|感谢|呀|啊|呢|哇|哦|哈|嘞|呐|啦|嘛|吗|哟|吧|喔|了呀){1,5}$','',s)
    wood=re.sub(r'(?:油性(?:这么|那么|真|特别|很)?好|(?:每次看(?:你)?都?是?这个颜色的?)?(?:而且)?看?质地(?:也)?(?:很|比较|真)?坚硬|纹理(?:这么|那么|真|特别|很)?漂亮)$','',s)
    wood=re.sub(r'^视频上','视频里',wood)
    if WOOD_ASK.fullmatch(wood):
        return WOOD_KIND
    # Only a small set of interchangeable phrases, without dropping the item.
    s=re.sub('怎么样才能|要怎样|怎样|如何|咋样|咋','怎么',s)
    s=re.sub('价钱是多少|价格是多少|什么价钱|什么价格|售价多少|卖多少钱|价格多少|多少块钱|多钱','多少钱',s)
    s=re.sub('从哪里买|在哪儿买|在哪里买|哪里能买|哪里可以买|哪儿买','哪里买',s)
    s=re.sub('定做|订做|订制','定制',s)
    s=s.replace('榫卯结构','榫卯').replace('木料','木材').replace('木头','木材')
    return 'q:'+s if s else ''

def question_like(body,tags):
    return bool(ASK.search(body) or question_key(body)==WOOD_KIND or set(tags.split(',')) & {'0','1','2','4','5'})

class AnswerIndex:
    """Index only confirmed questions, using a separate key space per work."""
    def __init__(self, entries):
        self.by_key={}
        for e in entries:
            if e['enabled']:
                for k in set(map(question_key,e['questions'].splitlines())):
                    if k:self.by_key.setdefault((e['scope'],k),[]).append(e)

    def lookup(self,scope,body,tags):
        if {'7','8'} & set(tags.split(',')):return 'skip',[]
        key=question_key(body)
        matches=self.by_key.get((scope,key),[]) if scope else []
        if not matches and key!=WOOD_KIND:
            matches=self.by_key.get(('*',key),[])
        if not matches:
            return ('missing' if question_like(body,tags) else 'none'),[]
        return ('match' if len({e['answer'] for e in matches})==1 else 'conflict'),matches


def reply_evidence(r,record,manual=False,author=False):
    """Classify a customer's reply evidence without changing the stored state.

    record is the last non-note action. manual denotes a validated historical
    confirmation. author denotes evidence in the same account, work and thread.
    An empty phase defers to the ordinary draft/lock/archive workflow.
    """
    unchanged=('','')
    if str(r.get('tags',''))=='8':return unchanged
    receipt=str(r.get('receipt') or '').strip()
    if (receipt.lower() not in ('','0','false','null','none','undefined','-','{}','[]')
            and not re.search(r'\s',receipt)):
        return '已回复','平台回执'
    state=r.get('state')
    kind=record.get('kind') or ''
    phase=record.get('phase')
    if kind=='release' or state=='已归档' or phase in ('已归档','无需回复'):
        return unchanged
    if manual:
        return '已回复','人工确认'
    linked=kind=='author' or bool(record.get('evidence'))
    if phase=='已回复' and not linked:
        # v0.5 manual confirmations saved the actual text. A note could copy
        # the status, but had no content. A platform log alone is not a receipt.
        operator=str(record.get('operator') or '').strip()
        legacy=(not kind and operator and operator not in ('系统','作品作者')
                and str(record.get('content') or '').strip()
                and not str(record.get('note') or '').startswith('平台回执'))
        if kind=='manual' or legacy:
            return '已回复','人工确认'
    if linked or author:
        return '待核对','检测到作者回复'
    if state=='已回复' or phase=='已回复':
        return '待核对','旧标记待核实'
    return unchanged


# Topic routing is separate from knowledge matching. A loose transcription
# match can put a question in the right queue, but never selects an answer.
def _topic_text(body):
    return re.sub(r'\[[^\]]{1,18}\]|\s+','',body or '')

_WOOD_QUERY=re.compile(
    r'(?:什么|啥|哪[一种个类]+|何种)(?:样的|的)?(?:木|树)'
    r'|(?:木头|木料|木材|树种|木种|木质|木纹).{0,8}(?:叫什么|叫啥|哪种|什么|啥名|学名|品种|树种|材质)'
    r'|(?:是|用的|用的是|是不是)(?:红花梨|花梨|黄花梨|红木|紫檀|松木|橡木|榉木|榆木|胡桃木|樟木|杉木|柚木|檀木|楠木)')
_TECH_PART=re.compile(
    r'榫|暗[隼笋损]|[隼笋损][卯铆冒头眼槽]|[加做开留凿插打](?:一?个|一?道)?[隼笋损]|卯眼|卯槽|开卯'
    r'|[楔锲契]子|木楔|[打加]楔|[楔锲契]入|木销|插销|柄头|斧[头柄把]|[锛錛]|[奔犇笨本][头頭柄把]|装奔|锤[头柄把]'
    r'|手柄|木柄|木把|斧子|锛子|刨子|凿子|把手|把子|锯条|锯片|刃口|刀刃|锉刀|钻头|刨刀'
    r'|工艺|接头|结构|机关|角度|受力|摩擦力|木纹|胶水|胶合|木工胶|钉子')
_TECH_ACTION=re.compile(
    r'拼接|连接|锁住|固定|松动|紧固|拆卸|安装|装配|装上|拆开|拿下来|拔出|卸下|嵌入|加固|衔接|卡住'
    r'|开槽|切削|切割|打磨|打孔|打眼|钻孔|凿孔|锯开|开孔|上漆|上蜡|上胶|用胶|磨刃|抛光|打蜡|找平|放样'
    r'|开裂|劈裂|防裂|断裂|变形|干燥|烘干|热胀冷缩|含水率|开刃|磨刀')
_TECH_ASK=re.compile(
    r'怎么|如何|怎样|为什么|为啥|咋[做弄接装拆开用锁磨切打]|什么原理|啥原理|哪一步|有何作用|[有起]什么作用|怎么回事|有没有|有啥用|有何用|有什么用|哪里受力'
    r'|会不会|能不能|要不要|需不需要|可不可以|行不行|对不对|稳不稳|能否|合不合理|是否|可否|是不是|牢不牢|结不结实|能[撑用]多久'
    r'|多[深厚宽粗大]|多长(?!时间|的?时候)|角度(?:是|要|在)?多少|多少[度寸毫厘公米]|几[度寸毫厘公米]|[吗嘛][？?。！!啊呀呢，,]*$|(?<![这那什怎多])么[？?。！!]*$')
_TECH_FAILURE=re.compile(r'断|折|裂|劈|崩|碎|松(?!木|树)|掉|脱|滑|甩|散|伤|摇晃|磨损|不牢|牢固|耐用|结实|安全|强度')
_ORDER_ISSUE=re.compile(r'退[款换货]|换货|漏发|发错|补发|售后|没收到|没到货|快递|物流|还没发货|订单号|保修|维修|买[了回的过]|收到的|到手|刚买|已经?(?:下单|拍)')
_SALE_ASK=re.compile(r'价格|多少钱|多钱|什么价|怎么卖|哪里买|怎么买|能买到|有卖|求购|求.{0,3}链接|有链接|发个链接|要买|想买|订购|购买|下单|小黄车|有货|运费')
_CUSTOM_ASK=re.compile(r'定[制做]|订[制做]|来图加工|帮我做|按.{0,8}(?:图纸|尺寸|规格).{0,5}(?:加工|定做|做)')


def technical_question(body):
    """Recognise woodworking questions even where a rhetorical filter sees 不就."""
    s=_topic_text(body)
    if not s or _ORDER_ISSUE.search(s) or _SALE_ASK.search(s) or _CUSTOM_ASK.search(s):
        return False
    if re.search(r'我(?:已经|终于|总算)?(?:知道|看懂|学会|明白).{0,6}(?:怎么|如何|为什么)|无论如何|不管怎么|怎么这么|怎么那么|谁还|多此一举|何必',s):
        return False
    # Reject a retort, reported speech or a self-answered explanation.
    if re.search(r'你.{0,4}(?:见过|用过|听过).{0,22}[吗嘛么?？].{0,20}我.{0,4}(?:见过|用过|听过)'
                 r'|怎么(?:可能|会)?像你|怎么(?:会|可能)有你|问题是.{0,40}怎么.{0,40}(?:没|不).{0,8}(?:作用|用处)'
                 r'|没(?:有)?起到什么作用',s):
        return False
    part=_TECH_PART.search(s)
    action=_TECH_ACTION.search(s)
    if not part and not action:
        # Short follow-ups may refer to the part shown in the video.
        return bool(re.fullmatch(r'(?:那|这样|这|那样|这下)?(?:还|岂)?不就(?:断|折|裂|劈|碎|松|脱|散)(?:开|掉)?了?[吗么嘛][?？。！!]*',s))
    # Material identity is a separate topic, even for a specific component.
    if _WOOD_QUERY.search(s) and not action and not _TECH_FAILURE.search(s):return False
    if re.search(r'真(?:棒|厉害|漂亮|好看)|太(?:棒|厉害|漂亮|好看)|好手艺|巧夺天工|了不起',s) and not action and not _TECH_FAILURE.search(s):
        return False
    if _TECH_ASK.search(s):return True
    if part and re.search(r'岂不|不怕|难道',s) and _TECH_FAILURE.search(s):return True
    return bool(re.search(r'[?？]',s) and (_TECH_FAILURE.search(s) or action or '原理' in s))


def inquiry_topic(body,tags,modified=False):
    """Choose one display topic for an inquiry. No tags or replies are changed."""
    labels=set(t.strip() for t in (tags or '').split(','))
    if labels & {'7','8'}:return 'other'
    if modified:
        for tag,topic in [('2','service'),('1','custom'),('0','buy'),('3','product')]:
            if tag in labels:return topic
        return 'other'
    s=_topic_text(body)
    if _ORDER_ISSUE.search(s):return 'service'
    if _CUSTOM_ASK.search(s):return 'custom'
    if _SALE_ASK.search(s) and not re.search('不想买|不是要买|不打算买|不用买|不需要买',s):return 'buy'
    if technical_question(s):return 'tech'
    if question_key(s)==WOOD_KIND or _WOOD_QUERY.search(s):return 'wood'
    if '1' in labels:return 'custom'
    if '0' in labels:return 'buy'
    if '2' in labels:return 'service'
    if '3' in labels:return 'product'
    return 'other'
