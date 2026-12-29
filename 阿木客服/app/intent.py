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
    after=has('退[款换货]|换货|漏发|补发|售后|没收到|没到货|快递到哪|还没发货|发错|坏了|开裂|裂了|已下单|已拍|买(的|了|过|回|到|完)|拍了|下单了|订单号|物流')
    no=has('不(想|会|要|用|准备|打算|能)?买|买不起|不是(想|要)?买|不卖|不[要想]了|别买|不用了|不需要|只想学|不打算入手')
    # “链接”也可能指木材的连接方式。“再来”需要明确的购买语境。
    link=has(r'求.{0,4}链接|[给发上挂有要买购卖].{0,4}链接|链接.{0,4}(在哪|哪里|发我|给我|有吗|怎么|求|呢)|^链接(吗|呢|在哪)?$')
    rhetorical=has(r'(再买|买个|还买|再来).{0,18}(干嘛|做什么|有啥用|干什么|更快啊)|回头再来|再来(看|学|听|欣赏)|链接(这种|这么|的?技术|的?工艺|木材|木料|木头)|不会链接')
    strong=has(r'下单|求购|求[个下]?链接|发[个下]?链接|给我来|要买|想买|订[购一两]|想要[一两\d个套]|要[一二三两\d]+[件个把套张对]|来[一两\d]+[件个把套张]|留[一两\d]|怎么买|哪[里儿]?[有能可]*买|购买|入手|再买|再来[一两二三\d个件套把张]')
    shopping=strong or link or has('多少钱|多钱|什么价|多少米|几个钱|询价|价格|价钱|报价|怎么卖|咋卖|卖[吗不嘛]|有卖|有货|有现货|购买|能买|可买|店铺|购物车|小黄车|包邮|出售|哪里拍|怎么拍|想要|能寄|运费|哪里有卖')
    cust=has('定[制做]|订[制做]|按.*(尺寸|图纸|规格)|刻[上名字]|做[个一].*(大号|小号)|帮我做|能做个|可[不以]*可以做|来图加工|能换.*颜色')
    business=has('合作|代理|加盟|批发|联名|商务|经销|品牌方|邀[请约]|带货|供货')
    topic=has('想看|下[一期次]|出[一个期]+|教程|过程|想学|教学|教[教我大家一]|怎么[做制作雕拼装]|图纸|多拍|拍[一]?[期个]|详细步骤|原理|慢动作|能讲讲|讲解|制作方法|想跟着学')
    prod=has('什么木|哪种木|材质|木料|适合|多[大长高重厚宽]|几[岁斤米]|耐用|结实|承重|尺寸|型号|规格|有毒|安全[吗嘛]|什么材料|多久能|怎么保养|能用多久|有多高')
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
