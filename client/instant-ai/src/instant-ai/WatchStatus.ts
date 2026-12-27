import { instantApi } from './api';
import { dt, esc, num } from './TopicCharts';

type Watch = {
  id:string; q:string; mode:string; scope:string; platforms?:string[]; price:boolean; target:string;
  active:boolean; days:number; minutes:number; due:number|null; end:number|null; job:string|null; state:string|null;
  news?:{total:number;ok:number;cached:number;hits:number|null};
  dy?:{total:number;complete:number;partial:number;failed:number;online:boolean;collecting:boolean};
};
type Snapshot = {now:number; watches:Watch[]};

export function watchKind(mode:string, scope:string, platforms:string[]=[]) {
  if(scope==='platform' && mode==='news' && platforms.length===1 && platforms[0]==='douyin_hot')return '抖音热榜';
  const news=scope==='platform'?'平台热点':scope==='fixed'?'固定新闻源':'新闻搜索';
  return mode==='dy'?'抖音博主情绪':mode==='both'?news+'与抖音博主情绪':news;
}

function clock(t:number, now:number) {
  return dt(t).slice(dt(t).slice(0,10)===dt(now).slice(0,10)?11:5);
}

function describe(w:Watch, now:number) {
  const n=w.news, d=w.dy;
  const overdue=w.due!=null && w.due<now-60;
  const offline=d && !d.online;
  const windowLabel=w.days>1?'近 '+w.days+' 天':'近 24 小时';
  const details:string[]=[];
  if(n && w.job){
    const hits=n.hits==null || w.scope==='platform'?'':' · '+windowLabel+'相关 '+num(n.hits)+' 篇';
    details.push(`渠道成功 ${n.ok}/${n.total}${n.cached?' · 缓存 '+n.cached+' 路':''}${hits}`);
  }
  if(d){
    const target=w.target && w.target!==w.q?w.target+' · ':'';
    const votes=w.price?'看多 / 看空':'支持 / 反对';
    details.push(`${target}${votes} · ${d.complete}/${d.total} 位已查完`);
    if(d.partial || d.failed)details.push(`部分回传 ${d.partial} 位 · 失败 ${d.failed} 位`);
    if(!d.online)details.push('抖音采集器未连接');
  }
  const issue = overdue?'调度延迟':w.state==='failed'?'抓取异常':offline?(d.complete===d.total?'采集器离线':'等待连接'):
    w.state==='done' && n && n.ok<n.total ? (n.ok?'部分覆盖':n.cached?'仅有缓存':'渠道异常'):
    d?.failed?'回传异常':d?.partial?'部分回传':'';
  const badge=!w.active?'已暂停':issue || (w.state==='pending'?'排队中':w.state==='running'||d?.collecting?'抓取中':
    d && d.complete<d.total?'待回传':!w.job || (w.due && w.due<=now)?'待调度':'等待下轮');
  const kind=watchKind(w.mode,w.scope,w.platforms);
  const label=kind+(!w.active || issue?'监测':'监测中');
  const next=w.due==null?'':(overdue?' · 原定 ':' · 下次 ')+clock(w.due,now);
  const timing=`每 ${w.minutes} 分钟${next}`;
  const tone=!w.active?'paused':issue?'warn':'ok';
  return {badge,label,details,timing,tone};
}

export class WatchStatus {
  readonly element=document.createElement('section');
  private timer?:number;
  private controller?:AbortController;
  private snapshot?:Snapshot;
  private visible=false;
  private visibility=()=>{if(document.hidden)this.cancel();else this.refresh();};

  constructor(private strip:HTMLElement, private open:(id?:string,job?:string|null)=>void){
    this.element.className='ro-block ro-watch';
    this.element.innerHTML=`<div class="ro-top"><h3>我的持续监测</h3><button class="rw-manage">管理</button></div>
      <div class="rw-list" aria-live="polite">正在读取监测任务…</div><small class="rw-time"></small>`;
    this.element.querySelector('.rw-manage')!.addEventListener('click',()=>open());
    const click=(e:Event)=>{
      const button=(e.target as HTMLElement).closest<HTMLElement>('[data-watch]');
      if(!button)return;
      const w=this.snapshot?.watches.find(item=>item.id===button.dataset.watch);
      if(w)this.open(w.id,w.job);
    };
    this.element.addEventListener('click',click);
    this.strip.addEventListener('click',click);
  }
  show(on:boolean){
    if(this.visible===on)return;
    this.visible=on;
    if(on){
      document.addEventListener('visibilitychange',this.visibility);
      this.refresh();
    }else{
      document.removeEventListener('visibilitychange',this.visibility);
      this.cancel();
    }
  }
  private cancel(){
    clearTimeout(this.timer);
    this.controller?.abort();
    this.controller=undefined;
  }
  refresh(){
    this.cancel();
    if(!this.visible || document.hidden)return;
    const controller=this.controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),12000);
    void instantApi.topics<Snapshot>({action:'watch_status'},controller.signal).then(data=>{
      if(this.controller!==controller)return;
      if(!Array.isArray(data.watches) || !Number.isFinite(data.now))throw Error('Invalid watch snapshot');
      this.snapshot=data;
      this.render(false);
    }).catch(()=>{
      if(this.controller===controller)this.render(true);
    }).finally(()=>{
      clearTimeout(timeout);
      if(this.controller===controller)this.timer=window.setTimeout(()=>this.refresh(),20000);
    });
  }
  private render(stale:boolean){
    const list=this.element.querySelector<HTMLElement>('.rw-list')!;
    const data=this.snapshot;
    const note=this.element.querySelector<HTMLElement>('.rw-time')!;
    const stamp=data?'北京时间 '+dt(data.now).slice(5):'';
    note.textContent=stale?'状态更新失败，自动重试中 '+stamp:stamp+' 更新';
    note.classList.toggle('rw-error',stale);
    const cards:string[]=[], chips:string[]=[];
    for(const w of data?.watches??[]){
      const {badge,label,details,timing,tone}=describe(w,data!.now);
      const title=esc(w.q), id=esc(w.id);
      const text=stale?'状态待更新':badge;
      const kind=stale?watchKind(w.mode,w.scope,w.platforms):label;
      const style=stale?'warn':tone;
      const when=stale?'上次记录':timing;
      cards.push(`<button class="rw-item ${style}" data-watch="${id}">
        <span class="rw-title"><strong>${title}</strong><b>${text}</b></span>
        <span class="rw-kind">${kind}</span>
        ${details.map(detail=>'<span>'+esc(detail)+'</span>').join('')}
        <span class="rw-when">${when}</span>
        <span class="rw-bottom">${w.end?'本轮截至 '+clock(w.end,data!.now):'暂无近期记录'}<em>${w.job?'查看结果':'查看设置'} ›</em></span>
        </button>`);
      chips.push(`<button type="button" data-watch="${id}" class="${style}">${title} · ${kind} · ${text}</button>`);
    }
    const empty=stale?'暂时无法确认监测状态':'暂无持续监测';
    const html=cards.join('')||`<div class="rw-empty"><strong>${empty}</strong>${stale?'':'在「新闻与博主抓取」里输入题材，选择渠道，再点「持续监测」。'}</div>`;
    this.update(list,html);
    const strip=chips.join('')||(stale?empty:'');
    this.strip.hidden=!strip;
    this.update(this.strip,strip);
  }
  private update(container:HTMLElement,html:string){
    if(container.innerHTML===html)return;
    const focus=container.contains(document.activeElement)?(document.activeElement as HTMLElement).dataset.watch:null;
    container.innerHTML=html;
    if(focus)Array.from(container.querySelectorAll<HTMLElement>('[data-watch]'))
      .find(button=>button.dataset.watch===focus)?.focus({preventScroll:true});
  }
}
