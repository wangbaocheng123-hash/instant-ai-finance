import { dt, esc } from './TopicCharts';
import type { Channel, ChannelSnapshot } from './ChannelPanel';

export const states:Record<string,string>={
  unknown:'待核实',waiting:'待回传',running:'传输中',queued:'等待检测',ok:'传输成功',receipt:'已有回执',online:'心跳正常',pending:'等待传完',
  limited:'上游限流',failed:'采集异常',offline:'已断开',stale:'更新延迟',idle:'待检测',setup:'待接入',
  partial:'部分采集',recovered:'已恢复',paused:'已停用',auth:'待授权',restricted:'访问受限'
};
export const bad=(v:Channel)=>['failed','limited','partial','stale','offline','restricted'].includes(v.state);
export const busy=(v:Channel)=>['running','pending','queued'].includes(v.state);
const adhoc=(v:Channel)=>['新闻检索','平台账号'].includes(v.group)||v.id==='youtube-official';
const group=(v:Channel)=>bad(v)?'异常':v.state==='paused'?'已停用':
  ['setup','auth'].includes(v.state)?'待接入':busy(v)?'进行中':
  v.state==='online'||(v.state==='ok'&&!adhoc(v))?'正常':'按需与待查';
const tone=(v:Channel)=>bad(v)?'warn':group(v)==='正常'?'good':busy(v)?'active':'neutral';
const label=(v:Channel)=>v.state==='ok'?(adhoc(v)?'上次成功':'正常'):v.state==='online'?'在线':
  v.state==='idle'&&!adhoc(v)?(v.success?'待更新':'待首采'):states[v.state]||'待核实';
const keyNames:Record<string,string>={
  'robot:baidu-top':'百度热搜','robot:toutiao-top':'今日头条',douyin_hot:'抖音热榜',weibo_hot:'微博热榜',
  xiaohongshu_hot:'小红书热榜',worker:'抖音博主',google:'谷歌新闻',bing:'必应新闻',
  'social:tiktok':'TikTok','social:facebook':'Facebook','social:x':'X','social:instagram':'Instagram',
  'social:wechat_channels':'微信视频号','youtube-official':'YouTube 频道','direct:bilibili':'哔哩哔哩','direct:zhihu':'知乎',
  'direct:douyin':'抖音直连','weibo:':'微博直连','kuaishou:':'快手主页','direct:reddit':'Reddit'
};
const tabs=['常用','全部','正常','异常','已停用','待接入','进行中','按需与待查'];

export class ChannelHealth {
  readonly element=document.createElement('section');
  private filter='常用';
  private selected='';
  private snapshot?:ChannelSnapshot;
  private stale=false;
  private index=new Map<string,Channel>();
  private search=document.createElement('input');
  private get(selector:string){return this.element.querySelector<HTMLElement>(selector)!;}

  onRefresh?:()=>void;

  constructor(private overview:HTMLElement){
    this.element.className='ro-block rc';
    this.element.innerHTML=`
      <div class="ro-top"><h3>渠道采集状态</h3>
        <div class="rc-clock"><small role="status">正在读取…</small><button type="button">刷新状态</button></div></div>
      <div class="rc-tools"><div class="rc-tabs"></div></div>
      <div class="rc-detail" hidden></div><div class="rc-list"></div>
      <small class="rc-caption">按渠道计数，点名称查看详情。正常表示读取成功，可能没有命中机器人。</small>`;
    this.get('.rc-clock button').onclick=()=>this.onRefresh?.();
    this.search.type='search';
    this.search.placeholder='查找平台或渠道';
    this.search.setAttribute('aria-label',this.search.placeholder);
    this.search.oninput=()=>{this.filter='全部';this.reset();};
    this.get('.rc-tools').append(this.search);
    this.element.addEventListener('click',e=>{
      const button=(e.target as Element).closest('button');
      if(!button)return;
      if(button.dataset.filter){
        this.filter=button.dataset.filter;
        this.search.value='';
        this.reset();
      }
      if(button.dataset.channel){
        const id=button.dataset.channel;
        this.selected=id===this.selected?'':id;
        this.paint();
      }
    });
  }

  private reset(){
    this.selected='';
    this.get('.rc-list').scrollTop=0;
    this.paint();
  }
  update(data:ChannelSnapshot|undefined,stale:boolean){
    this.snapshot=data;
    this.stale=stale;
    this.index=new Map(data?.items.map(v=>[v.id,v]));
    this.paint();
    this.labels();
  }
  // Only today's source rows carry a live badge. The selected day's coverage is independent.
  labels(){
    for(const el of this.overview.querySelectorAll<HTMLElement>('[data-receipt]')){
      const v=this.index.get(el.dataset.receipt!);
      el.className='rc-tag '+(!v||this.stale?'neutral':tone(v));
      el.textContent=this.stale?'状态待核':v?label(v):this.snapshot?'暂无回执':'读取中';
      el.title=v&&!this.stale?v.note:'';
    }
  }
  private paint(){
    const data=this.snapshot;
    const time=this.get('.rc-clock small');
    time.textContent=(this.stale?'读取失败，自动重试中'+(data?' · 上次 ':''):'北京时间 ')+(data?dt(data.now).slice(5):'');
    time.classList.toggle('rc-error',this.stale);
    this.element.classList.toggle('rc-stale',this.stale);
    this.element.classList.toggle('rc-common',this.filter==='常用');
    if(!data)return;
    const {items,now}=data;
    const q=this.search.value.toLowerCase().trim();
    const featured=Object.keys(keyNames).map(k=>this.index.get(k)).filter((v):v is Channel=>!!v);
    const filtered=(tab:string)=>tab==='常用'?featured:tab==='全部'?items:items.filter(v=>group(v)===tab);
    const rows=filtered(this.filter).filter(v=>!q||[v.name,v.id,keyNames[v.id],v.group].join(' ').toLowerCase().includes(q));
    const focus=this.element.contains(document.activeElement)?document.activeElement as HTMLButtonElement:null;
    const filters=tabs.map(t=>`<button type="button" data-filter="${t}" aria-pressed="${t===this.filter}"
      class="${t==='异常'&&items.some(bad)?'rc-error':''}">${t}${t==='常用'?'':' '+filtered(t).length}</button>`).join('');
    const tabEl=this.get('.rc-tabs');
    if(tabEl.innerHTML!==filters)tabEl.innerHTML=filters;
    const selected=rows.find(r=>r.id===this.selected);
    const detail=this.get('.rc-detail');
    detail.hidden=!selected;
    if(selected){
      const v=selected;
      const date=(name:string,t?:number)=>t?`<span>${name} ${dt(t).slice(5)}</span>`:'';
      detail.innerHTML=`<b>${esc(v.name)}</b> · ${this.stale?'上次记录 · ':''}${label(v)} · ${esc(v.note)}
        <div>${date('最近检查',v.attempted)}${date('最近心跳',v.heartbeat)}
        ${date('最近成功',v.success)||(!v.heartbeat?'<span>暂无成功记录</span>':'')}
        ${date('榜单时间',v.observed)}${date('机器人库最近样本',v.projected)}${date('异常始于',v.trouble)}${date('最近恢复',v.recovered)}
        ${date(v.due&&v.due<=now?'原计划':bad(v)?'预计重试':'下次计划',v.due)}
        ${v.failures?'<span>连续异常 '+esc(v.failures)+' 次</span>':''}</div>`;
    }
    const list=this.get('.rc-list');
    const html=rows.map(v=>`<button type="button" data-channel="${esc(v.id)}" aria-pressed="${v===selected}">
      <span>${esc(keyNames[v.id]||v.name)}</span>
      <small class="rc-tag ${this.stale?'neutral':tone(v)}">${this.stale?'上次·':''}${label(v)}</small></button>`).join('');
    const content=html||'<small>没有符合条件的渠道</small>';
    if(list.innerHTML!==content)list.innerHTML=content;
    if(focus?.dataset.channel||focus?.dataset.filter){
      Array.from(this.element.querySelectorAll('button')).find(b=>b.dataset.channel===focus.dataset.channel&&
        b.dataset.filter===focus.dataset.filter)?.focus({preventScroll:true});
    }
  }
}
