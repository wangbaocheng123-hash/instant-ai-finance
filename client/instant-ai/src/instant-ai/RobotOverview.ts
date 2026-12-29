import { ChannelHealth } from './ChannelHealth';
import { dt, esc, icon } from './TopicCharts';
import type { RobotSnapshot, RobotEvidencePage, RobotEvidenceScope } from './RobotPanel';
import { instantApi } from './api.js';
import { RobotOpinionPanel, type OpinionEvidence } from './RobotOpinionPanel';

const DAY = 86400000;
const metrics = ['综合热度', '新闻量', '上榜话题', '讨论量'];
const units = ['分', '篇', '个', '条'];
const newsScopes = [
  ['expanded', '扩展新闻'], ['professional', '专业与科研'], ['search', '检索线索'],
] as const;
type EvidenceView = { offset: number; page?: RobotEvidencePage; error?: boolean };
const short = (day:string) => day.slice(5).replace('-', '/');
const fmt = (value?:number|null) => value == null ? '—' : value.toLocaleString('zh-CN', {maximumFractionDigits:2});
const source = (url:string, label:string) => /^https?:\/\//i.test(url)
  ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>` : esc(label);
type Reading = number | undefined | null;
type Trace = { day:string; cohort?:string; values:Reading[]; incomplete:boolean[] };

function timeline(data:RobotSnapshot, range:number):Trace[] {
  const heat = new Map(data.activity?.map(p=>[p.day,p]));
  const news = new Map(data.series?.expanded?.map(p=>[p.day,p]));
  const hot = new Map(data.hotlist?.map(p=>[p.day,p]));
  const discussion = new Map<string, {total:number; complete:number}>();
  for (const row of data.opinion?.days ?? []) {
    if (!row.observed || (row.posts == null && row.replies == null)) continue;
    const sum = discussion.get(row.day) ?? {total:0,complete:0};
    sum.total += (row.posts ?? 0) + (row.replies ?? 0);
    if (row.state === 'complete' && !row.issue && row.posts!=null && row.replies!=null) sum.complete++;
    discussion.set(row.day,sum);
  }
  const first = [data.today, ...heat.keys(), ...discussion.keys(), ...hot.keys(), ...(data.hot_platforms??[]).map(row=>row.day),
    ...Object.values(data.series??{}).flatMap(points=>points.map(row=>row.day))].sort()[0]!;
  const end = Date.parse(data.today);
  const count = range || 1 + (end - Date.parse(first))/DAY;
  return Array.from({length:count}, (_, i) => {
    const day = new Date(end - (count-i-1)*DAY).toISOString().slice(0,10);
    const a = heat.get(day), n = news.get(day), h = hot.get(day), d = discussion.get(day);
    return {day, cohort:a?.cohort, values:[a?.value,n?.effective,h?.topics,d?.total],
      incomplete:[a?.state !== 'complete', n?.state !== 'complete' && n?.state !== 'observed', day === data.today || !!h?.partial,
        d?.complete !== data.opinion?.platforms.length]};
  });
}

function draw(canvas:HTMLCanvasElement, rows:Trace[], metric:number, selected:number, pick:(index:number)=>void) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  const ratio = Math.min(devicePixelRatio || 1, 2);
  canvas.width = w*ratio;
  canvas.height = h*ratio;
  const ctx = canvas.getContext('2d')!;
  ctx.scale(ratio,ratio);
  const values = rows.map(row=>row.values[metric]);
  const valid = values.filter((v):v is number=>v!=null);
  const color = '#215ce2';
  const volume = metric===0 && rows.some(row=>row.values[1]!=null);
  const left = 38, right = w-(volume?38:19), top = 15, bottom = h-29;
  const x = (i:number) => rows.length===1 ? (left+right)/2 : left+(right-left)*i/(rows.length-1);
  const high = Math.max(...valid,0);
  const low = 0, ticks = 4;
  const raw=high/ticks;
  const scale=10**Math.floor(Math.log10(raw||1));
  const nice=([1,1.5,2,2.5,3,4,5,6,8,10].find(s=>s*scale>=raw)??10)*scale;
  const step = metric===0 ? Math.max(.01,nice) : Math.max(1,Math.ceil(nice));
  const y = (v:number) => bottom-(v-low)*(bottom-top)/(ticks*step);
  ctx.font = '12px Arial, sans-serif';
  ctx.fillStyle='#63738e';
  ctx.textAlign='right';
  for(let i=0;i<=ticks;i++){
    const val = low+i*step;
    ctx.fillText(fmt(val),left-8,y(val)+4);
    ctx.fillStyle='#e5ebf3'; ctx.fillRect(left,y(val),right-left,1); ctx.fillStyle='#63738e';
  }
  const labels = Math.min(rows.length,Math.max(2,Math.floor(w/78)));
  ctx.textAlign='center';
  for(let i=0;i<labels;i++){
    const k = Math.round((rows.length-1)*i/Math.max(1,labels-1));
    ctx.fillText(short(rows[k]!.day),x(k),h-5);
  }
  if(volume){
    const articles=rows.map(r=>r.values[1]);
    const limit=Math.max(1,Math.ceil(Math.max(...articles.map(v=>v??0))/ticks))*ticks;
    const bw=Math.max(1,Math.min(13,(right-left)/rows.length*.6));
    ctx.fillStyle='#667d99';
    ctx.textAlign='left';
    for(let i=0;i<=ticks;i++)ctx.fillText(fmt(i*limit/ticks),right+6,y(i*step)+4);
    ctx.textAlign='center';
    ctx.fillStyle='#d8e3f2';
    articles.forEach((v,i)=>{
      if(v==null)return;
      const rise=Math.max(1,v/limit*(bottom-top));
      ctx.fillRect(x(i)-bw/2,bottom-rise,bw,rise);
    });
  }
  const fill = ctx.createLinearGradient(0,top,0,bottom);
  fill.addColorStop(0,color+'40'); fill.addColorStop(1,color+'03');
  let previous = -1;
  values.forEach((v,i)=>{
    if(v==null){
      previous=-1;
      return;
    }
    // Never draw a move across a change in the platform sample.
    if(metric===0 && previous>=0 && rows[previous]!.cohort!==rows[i]!.cohort)previous=-1;
    const partial = rows[i]!.incomplete[metric];
    if(previous>=0){
      const before = y(values[previous]!);
      ctx.beginPath(); ctx.moveTo(x(previous),before); ctx.lineTo(x(i),y(v));
      ctx.strokeStyle=color; ctx.lineWidth=2.6; ctx.lineCap='round'; ctx.stroke();
      ctx.lineTo(x(i),bottom); ctx.lineTo(x(previous),bottom); ctx.closePath();
      ctx.fillStyle=fill; ctx.fill();
    }
    if(previous<0 || partial || rows.length<=10){
      ctx.beginPath(); ctx.arc(x(i),y(v),partial ? 3 : 2,0,2*Math.PI);
      ctx.strokeStyle=color; ctx.lineWidth=1.4; ctx.stroke();
      ctx.fillStyle=partial ? 'white' : color; ctx.fill();
    }
    previous=i;
  });
  if(valid.length===1 && rows.length>1){
    ctx.fillStyle='#526789'; ctx.fillText(metrics[metric]+'仅有 1 天，待连续采样',w/2,h/2);
  }
  if(!valid.length){
    ctx.fillStyle='#526789'; ctx.fillText(metrics[metric]+'暂无可核对的样本',w/2,h/2);
  }
  if(selected>=0){
    const at = x(selected);
    ctx.strokeStyle=color+'aa'; ctx.lineWidth=1;
    ctx.setLineDash([3,3]); ctx.beginPath(); ctx.moveTo(at,top); ctx.lineTo(at,bottom); ctx.stroke(); ctx.setLineDash([]);
    const v=values[selected];
    if(v!=null){
      ctx.fillStyle=color; ctx.beginPath(); ctx.arc(at,y(v),4.6,0,Math.PI*2); ctx.fill();
      ctx.strokeStyle='white';ctx.lineWidth=1.5;ctx.stroke();
    }
  }
  const indexAt = (offset:number) => Math.max(0, Math.min(rows.length-1,Math.round((offset-left)/(right-left)*(rows.length-1))));
  canvas.onclick = e=>pick(indexAt(e.clientX-canvas.getBoundingClientRect().left));
  canvas.onpointermove = e=>{
    const i=indexAt(e.clientX-canvas.getBoundingClientRect().left);
    const v=values[i];
    canvas.title=rows[i]!.day+' · '+(v==null ? '缺数' : fmt(v)+units[metric]);
  };
  canvas.onkeydown = e=>{
    if(e.key==='ArrowLeft' || e.key==='ArrowRight'){
      e.preventDefault();
      pick(Math.max(0,Math.min(rows.length-1,selected+(e.key==='ArrowLeft'?-1:1))));
    }
  };
}

export class RobotOverview {
  readonly element = document.createElement('section');
  private chart = document.createElement('canvas');
  private observer = new ResizeObserver(()=>this.paint());
  private rows:Trace[]=[];
  private selected = -1;
  private metric = 0;
  readonly health:ChannelHealth;
  private tab = 0;
  private snapshot!:RobotSnapshot;
  private opinion?:OpinionEvidence;
  private opinionRequest = 0;
  private opinionError = false;
  private trends = new RobotOpinionPanel();
  private renderedTrends?: RobotSnapshot;
  private newsScope:RobotEvidenceScope='expanded';
  private pages=new Map<RobotEvidenceScope,EvidenceView>();
  private counts?:RobotEvidencePage['counts'];
  private get(selector:string) {return this.element.querySelector<HTMLElement>(selector)!;}

  constructor(private select:(day:string)=>void, private changeRange:(range:number)=>void,
              private open:(action:string)=>void) {
    this.element.className='ro ro-waiting';
    this.element.innerHTML=`
      <div class="ro-grid">
        <section class="ro-block ro-chart">
          <div class="ro-top"><h3>机器人产业综合热度</h3><div class="ro-ranges"></div></div>
          <div class="ro-metrics"></div>
          <div class="ro-line-label"></div>
          <div class="ro-canvas"></div>
          <div class="ro-flow"></div>
          <div class="ro-note"></div>
        </section>
      </div>
      <section class="ro-block ro-day">
        <div class="ro-top"><h3>舆情监测 <small></small></h3>
          <div class="ro-actions">
          <button data-open="overview">返回舆情</button>
          <button data-open="channels">${icon('source')}采集渠道</button>
          <button data-open="query">${icon('search')}新闻与博主抓取</button></div>
        </div>
        <div class="ro-results">
          <div class="ro-tabs"></div>
          <div class="ro-sources"></div>
        </div>
      </section>`;
    this.trends.element.hidden=true;
    this.get('.ro-results').append(this.trends.element);
    this.health=new ChannelHealth(this.element);
    this.get('.ro-day').before(this.health.element);
    this.chart.tabIndex=0;
    this.chart.setAttribute('role','img');
    this.get('.ro-canvas').append(this.chart);
    this.element.addEventListener('click',e=>{
      if((e.target as Element).closest('.ro-tools,.robot-opinion'))return;
      const target=(e.target as Element).closest('button')?.dataset;
      if(!target)return;
      if(target.range)this.changeRange(Number(target.range));
      if(target.open)this.open(target.open);
      if(target.retry==='opinion')void this.loadOpinion();
      const scope=newsScopes.find(([key])=>key===target.newsScope);
      if(scope){
        this.newsScope=scope[0];
        this.sources();
      }
      if(target.newsOffset!==undefined){
        const cohort=this.tab===5?'fixed':this.newsScope;
        void this.loadNews(cohort,Number(target.newsOffset));
        this.sources();
      }

      if(target.metric){
        this.open('overview');
        this.metric=Number(target.metric);
        if(this.metric===1)this.newsScope='expanded';
        this.tab=[5,1,0,2][this.metric]!;
        this.update();
      }
      if(target.tab){this.tab=Number(target.tab); this.sources();}
      if(target.step)this.pick(this.selected+Number(target.step));
    });
  }
  mountTools(tools:HTMLElement){
    this.get('.ro-day').append(tools);
  }
  manage(active:boolean){
    const day=this.get('.ro-day');
    day.classList.toggle('ro-managing',active);
    day.scrollIntoView({block:'start'});
    const target=active?'[data-open="overview"]':'.ro-tabs [aria-pressed="true"]';
    (day.querySelector<HTMLElement>(target)??this.get('[data-open="query"]')).focus({preventScroll:true});
  }
  hide(){
    this.observer.disconnect();
    this.trends.hide();
    this.renderedTrends=undefined;
    ++this.opinionRequest;
    this.pages.clear();
  }
  render(data:RobotSnapshot,range:number,day:string,ranges:[number,string][]){
    this.element.classList.remove('ro-waiting');
    const firstLoad=!this.snapshot;
    this.snapshot=data;
    this.rows=timeline(data,range);
    if(firstLoad)this.tab=5;
    this.get('.ro-ranges').innerHTML=ranges.map(([d,name])=>
      `<button data-range="${d}" aria-pressed="${range===d}">${name}</button>`).join('');
    this.observer.observe(this.chart);
    this.day(day);
  }
  day(day:string){
    this.pages.clear();
    this.counts=undefined;
    this.selected=this.rows.findIndex(r=>r.day===day);
    if(this.selected<0){
      // A manual date can precede the earliest archived record in the all-history view.
      this.get('.ro-tabs').replaceChildren();
      this.trends.element.hidden=true;
      this.get('.ro-sources').hidden=false;
      this.get('.ro-sources').textContent=day+' 无可追溯的归档数据';
      this.get('.ro-day > .ro-top h3 small').textContent=short(day);
      this.get('.ro-line-label').textContent=day+' · 早于首条记录，可在图中另选日期';
      for(const part of ['.ro-metrics','.ro-flow','.ro-note'])this.get(part).replaceChildren();
      this.paint();
      return;
    }
    if(this.opinion?.day!==day)this.opinion=undefined;
    void this.loadOpinion();
    this.update();
  }
  private async loadNews(cohort:RobotEvidenceScope,offset:number){
    const day=this.rows[this.selected]?.day;
    if(!day)return;
    const view:EvidenceView={offset};
    this.pages.set(cohort,view);
    try{
      view.page=await instantApi.robotEvidence(day,offset,cohort);
    }catch{
      view.error=true;
    }
    // A date change or refresh discards outstanding pages for the previous snapshot.
    if(this.pages.get(cohort)!==view)return;
    if(view.page?.counts)this.counts=view.page.counts;
    if(cohort===(this.tab===5?'fixed':this.tab===1?this.newsScope:null))this.sources();
  }
  private async loadOpinion(){
    const day=this.rows[this.selected]?.day;
    if(!day)return;
    const request=++this.opinionRequest;
    if(this.opinionError){
      this.opinionError=false;
      this.sources();
    }
    try{
      const data=await instantApi.robotOpinionEvidence(day);
      if(data.day!==day)throw new Error('舆情日期不符');
      if(request!==this.opinionRequest || this.rows[this.selected]?.day!==day)return;
      this.opinion=data;
    }catch{
      if(request!==this.opinionRequest || this.rows[this.selected]?.day!==day)return;
      this.opinionError=true;
    }
    this.sources();
  }
  private pick = (i:number)=>{
    if(this.rows[i] && i!==this.selected)this.select(this.rows[i]!.day);
  };
  private paint(){
    if(!this.rows.length)return;
    draw(this.chart,this.rows,this.metric,this.selected,this.pick);
  }
  private update(){
    const row=this.rows[this.selected];
    if(!row)return;
    const day=row.day;
    const p=this.snapshot.activity?.find(a=>a.day===day);
    this.get('.ro-metrics').innerHTML=metrics.map((label,i)=>{
      const v=row.values[i];
      const unit=i===0 ? ' / 100' : v==null ? '' : ' '+units[i];
      return `<button data-metric="${i}" aria-pressed="${this.metric===i}"><span>${label}</span>
        <strong class="${i===0?'robot-activity-score':''}">${fmt(v)}<small>${v==null?'':unit}</small></strong></button>`;
    }).join('');
    this.chart.setAttribute('aria-label',this.metric===0?'机器人产业综合热度曲线，单位分':metrics[this.metric]+'逐日曲线，单位'+units[this.metric]);
    const state=day===this.snapshot.today?'实时累计':row.incomplete[this.metric]?'部分样本':'已归档';
    this.get('.ro-line-label').innerHTML=`<b>${this.metric===0 && this.rows.some(r=>r.values[1]!=null)?'热度（分）<i></i>新闻（篇）':metrics[this.metric]+'（'+units[this.metric]+'）'}</b>
      <span><button data-step="-1" aria-label="前一天" ${this.selected===0?'disabled':''}>‹</button>
      ${esc(day)} · ${row.values[this.metric]==null?'缺数':state}
      <button data-step="1" aria-label="后一天" ${this.selected===this.rows.length-1?'disabled':''}>›</button></span>`;
    const tick=this.snapshot.last_tick;
    const updated=tick && Number.isFinite(Date.parse(tick))?'最近汇总 '+dt(Date.parse(tick)/1000)+' 北京时间':'暂无汇总时间';
    const flow=this.get('.ro-flow');
    flow.hidden=this.metric!==0;
    flow.innerHTML=`<span>固定新闻 <b>${fmt(p?.news_count)} / ${fmt(p?.news_total)}</b> 篇</span>
      <span>平台覆盖 <b>${fmt(p?.platform_count)} / ${fmt(p?.platform_total)}</b> 路</span>
      <span>扩展新闻 <b>${fmt(row.values[1])}</b> 篇</span>
      <small>蓝线取固定新闻占比与平台平均占比，各占一半。题材抓取匹配的新闻计入灰柱，博主与社区讨论单列。</small>
      ${day===this.snapshot.today?'<small>'+esc(updated)+(this.snapshot.state==='stale'?' · 汇总延迟':'')+'</small>':''}`;
    const sparse=this.metric===0 && this.rows.filter(r=>r.values[0]!=null).length<2;
    const notes=[
      `新闻占比 ${p?.news_share==null?'—':fmt(p.news_share)+'%'} · 平台平均占比 ${p?.platform_share==null?'—':fmt(p.platform_share)+'%'}`,
      '扩展新闻按标题与链接去重，含题材检索命中的报道。',
      '同一平台当日去重，跨平台分别计数，含第三方快照。',
      '公开社区的帖子与回复，按条目去重。'
    ];
    const note=this.get('.ro-note');
    const expanded=note.querySelector('details')?.open;
    const since=this.snapshot.platform_sources?.find(s=>s.key==='douyin_hot')?.composite_from;
    const scope=since?esc(since)+' 起纳入抖音热榜，之前的分值沿用旧范围。跨口径不连线。':'';
    note.innerHTML=`<details ${expanded?'open':''}><summary>${sparse?'综合热度不足两天 · ':''}${notes[this.metric]} <b>口径</b></summary>
      <p>综合热度 = 固定新闻占比 × 50% + 平台平均占比 × 50%。固定新闻为 CNBC 两路与 IEEE Spectrum，机器人报道 ${fmt(p?.news_count)} / ${fmt(p?.news_total)} 篇。平台覆盖 ${fmt(p?.platform_count)} / ${fmt(p?.platform_total)}，各自按匹配条目除以观测位置后等权平均。${scope}抖音按第三方公开榜位计量。微博、小红书补充榜、定向检索和博主观点单独统计。</p>
      <p>灰柱按右轴展示去重后的扩展新闻篇数，含题材抓取中匹配机器人的报道，不改变蓝线权重。按北京时间归档。空心点表示当日累计或覆盖有限，缺数断线。点击图或用方向键选日期。</p></details>`;
    this.get('.ro-day > .ro-top h3 small').textContent=short(day);
    this.sources();
    this.paint();
  }
  private douyin(day:string, ranked:boolean):string {
    const s=this.snapshot.platform_sources?.find(item=>item.key==='douyin_hot');
    if(!s)return '';
    const row=this.snapshot.hot_platforms?.find(item=>item.src===s.key && item.day===day);
    const has=!!row?.slots && row.observations!=null;
    const active=s.composite!==false && (!s.composite_from || day>=s.composite_from);
    const live=day===this.snapshot.today;
    const issue=live && (s.error || s.state==='stale');
    const state=issue?(s.state==='stale'?'已过期':s.error?.includes('限流')?'限流':'异常'):
      !has?'缺采':!active && !ranked?'未纳入':row.hours+' 小时段';
    const share=has?fmt(100*row.observations!/row.slots!)+'%':'—';
    const value=ranked?(has?fmt(row.topics)+' 个':'—'):share;
    const time=row?.last_sample?.slice(11,16);
    const lines=(this.opinion?.ranked??[]).filter(r=>r.src===s.key).map(r=>
      `<article>${source(r.url,r.title)}<small>最高第 ${fmt(r.best_rank)} 名 · ${r.hours} 个小时段${r.peak_heat==null?'':' · 榜单峰值 '+fmt(r.peak_heat)}</small></article>`);
    const open=this.get('.ro-sources').querySelector<HTMLDetailsElement>('.ro-douyin')?.open;
    return `<details class="ro-douyin" ${open?'open':''}>
      <summary class="ro-row"><div><b>抖音热榜</b>${live?'<small data-receipt="douyin_hot"></small>':''}</div><span>${has?fmt(row.observations)+' / '+fmt(row.slots):'—'}</span>
        <strong>${value}</strong><span class="${issue||!has?'ro-missing':''}">${state}</span></summary>
      <div class="ro-douyin-info">
        <div>${source(s.url,'第三方公开榜单')}${time?' · 最近一期 '+esc(time)+' 北京时间':''}</div>
        ${issue?'<p class="ro-warning">'+esc(s.error||'榜单已超过两小时未更新')+(has?'，保留当日已核实记录。':'。')+'</p>':''}
        <p>${has?'采到 '+fmt(row.samples??row.hours)+' 期，覆盖 '+row.hours+' 个小时段，命中 '+fmt(row.topics)+' 个不同话题。':'该日没有有效榜位，不按零计算。'}
        ${active?'按相关榜位占比参与平台平均。':'该日仅供对照，未纳入综合热度。'}榜位不代表全站发帖量或指定博主观点。</p>
        ${lines.join('') || (has && row.observations===0?'<p>有效榜位中没有命中机器人主题。</p>':'')}
        <button data-open="douyin">按题材查最新抖音热榜</button>
      </div></details>`;
  }
  private sources(){
    const current=this.rows[this.selected];
    if(!current)return;
    const {day}=current;
    const data=this.snapshot;
    const menu=['热榜','新闻','讨论','博主','搜索与社区','热度构成','平台趋势'];
    const tabs=this.get('.ro-tabs');
    if(!tabs.childElementCount)tabs.innerHTML=[5,0,1,2,3,4,6].map(i=>`<button data-tab="${i}" aria-pressed="${this.tab===i}">${menu[i]}</button>`).join('');
    tabs.querySelectorAll('button').forEach(btn=>btn.setAttribute('aria-pressed',String(Number(btn.dataset.tab)===this.tab)));
    this.trends.element.hidden=this.tab!==6;
    this.get('.ro-sources').hidden=this.tab===6;
    if(this.tab===6){
      if(this.renderedTrends!==data){
        this.trends.render(data,this.rows.map(r=>r.day),(picked,tab)=>{
          this.tab=tab;
          if(this.rows[this.selected]?.day===picked)this.sources();
          else this.select(picked);
        });
        this.renderedTrends=data;
      }
      return;
    }
    const cohort=this.tab===5?'fixed':this.tab===1?this.newsScope:null;
    if(cohort && !this.pages.has(cohort))void this.loadNews(cohort,0);
    const view=cohort?this.pages.get(cohort):undefined;
    const news=view?.page;
    let table='', items='', hint='', controls='';
    const line=(name:string, label:string, value:string, info:string, missing=false,id='')=>{
      const status=id && day===data.today?`<small data-receipt="${esc(id)}"></small>`:'';
      table+=`<div class="ro-row"><div><b>${esc(name)}</b>${status}</div><span>${esc(label)}</span><strong>${esc(value)}</strong>
        <span class="${missing?'ro-missing':''}">${esc(info)}</span></div>`;
    };
    const board=(key:string)=>key.endsWith('_hot')?key:'robot:'+key;
    const article=(label:string,title:string,url:string,text='')=>{
      items+=`<article><small>${esc(label)}</small>${source(url,title)}${text?'<p>'+esc(text)+'</p>':''}</article>`;
    };
    if(this.tab===5){
      const p=data.activity?.find(a=>a.day===day);
      const pct=(value?:number|null)=>value==null?'—':fmt(value)+'%';
      const ratio=(a?:number|null,b?:number|null)=>a==null||!b?'—':fmt(a)+' / '+fmt(b);
      line('固定新闻',ratio(p?.news_count,p?.news_total),pct(p?.news_share),'权重 50%');
      line('平台平均',ratio(p?.platform_count,p?.platform_total)+' 路',pct(p?.platform_share),'权重 50%');
      for(const s of data.platform_sources??[]){
        if(s.key==='douyin_hot'){table+=this.douyin(day,false);continue;}
        if(s.composite===false)continue;
        const r=data.hot_platforms?.find(h=>h.day===day&&h.src===s.key);
        const title=s.kind==='trending-search'?'谷歌热搜 · '+s.label:s.label;
        line(title,ratio(r?.observations,r?.slots),pct(r?.slots&&r.observations!=null?100*r.observations/r.slots:null),
          r?.hours?r.hours+' 小时段':'缺采',!r?.hours,board(s.key));
      }
      for(const r of news?.items??[])article(r.name,r.title,r.url);
      for(const r of this.opinion?.ranked??[])if(data.platform_sources?.some(s=>s.key===r.src && s.composite!==false && (!s.composite_from || day>=s.composite_from)))
        article(r.name+(r.best_rank?' · 最高第 '+r.best_rank+' 名':''),r.title,r.url);
      hint='统计来源|命中 / 样本|占比|权重与覆盖';
    }else if(this.tab===0 || this.tab===4){
      const ranked=this.tab===0;
      const sources=data.platform_sources?.filter(s=>(s.kind==='hotlist')===ranked)??[];
      for(const s of sources){
        if(s.key==='douyin_hot'){table+=this.douyin(day,true);continue;}
        const r=data.hot_platforms?.find(h=>h.day===day && h.src===s.key);
        const issue=day===data.today && s.error;
        const status=issue?(issue.includes('限流')?'限流':'异常'):r?.hours?r.hours+' 小时段':'缺采';
        line(s.kind==='trending-search'?'谷歌热搜 · '+s.label:s.label,r?.slots?`${r.observations} / ${r.slots}`:'—',r?.topics==null?'—':r.topics+' 个',status,!!issue||!r?.hours,board(s.key));
      }
      for(const r of this.opinion?.ranked??[])if((r.kind==='hotlist')===ranked){
        article(r.name+(r.best_rank?' · 最高第 '+r.best_rank+' 名':'')+' · '+r.hours+' 个小时段',r.title,r.url);
      }
      hint='渠道|命中 / 观测位|去重话题|覆盖';
    }else if(this.tab===1){
      controls=`<div class="ro-news-scopes" role="group" aria-label="当日来源记录">
        ${newsScopes.map(([key,label])=>`<button data-news-scope="${key}" aria-pressed="${this.newsScope===key}">${label} ${fmt(this.counts?.[key])}</button>`).join('')}
        <small>按出处计数，扩展新闻含固定来源。曲线按报道去重。</small></div>`;
      const seen=new Map<string,{name:string,count:number}>();
      for(const r of news?.items??[]){
        const name=r.name;
        const channel=data.sources?.find(s=>s.key===r.src)?.channel;
        const id=channel==='topic'?r.src.slice(6):channel==='instant-ai'?'wire:'+r.src:'robot:'+r.src;
        seen.set(id,{name,count:(seen.get(id)?.count??0)+1});
        article([r.publisher,name,r.published.length>10?dt(Date.parse(r.published)/1000).slice(11):''].filter(Boolean).join(' · '),r.title,r.url);
      }
      for(const [id,v] of seen)line(v.name,'出处',v.count+' 条','已读',false,id);
      hint='本页渠道|口径|记录量|状态';
    }else if(this.tab===2){
      for(const platform of data.opinion?.platforms??[]){
        const row=data.opinion?.days.find(r=>r.day===day && r.source===platform.key);
        const state=row?.observed?(row.issue?'部分':row.state==='live'?'累计':row.state==='partial'?'部分':'已采'):'缺采';
        line(platform.name,fmt(row?.posts),fmt(row?.replies),state,!row?.observed||!!row.issue,'discussion:'+platform.key);
        for(const e of this.opinion?.discussion?.find(d=>d.source===platform.key)?.examples??[]){
          article(platform.name+' · '+(e.kind==='reply'?'回复所在话题':'主帖')+' · '+dt(e.stamp).slice(11),e.title,e.url);
        }
      }
      const samples=this.opinion?.post_counts??[];
      if(samples.length){
        const total=samples.reduce((sum,row)=>sum+row.total,0);
        table+='<h4>补充讨论样本</h4>';
        for(const sample of samples)line(sample.name,fmt(sample.total),'—','单独统计');
        table+='<p>共 '+fmt(total)+' 条，列出 '+fmt(this.opinion?.posts?.length)+' 条出处。讨论量曲线仅统计上方社区。</p>';
      }
      for(const post of this.opinion?.posts??[]){
        article(post.name+' · '+dt(Date.parse(post.published)/1000),post.title,post.url);
      }
      for(const ref of this.opinion?.references??[]){
        items+=`<article><small>${esc(ref.name)} · 按引用日展示，原帖内容和发布时间待核</small>
          ${source(ref.url,'被引用的作品')}${source(ref.citing_url,'引用出处 · '+ref.citing_title)}</article>`;
      }
      hint='来源|发帖 / 提问|评论 / 回答|状态';
    }else{
      const bloggers=this.opinion?.bloggers;
      for(const b of bloggers?.items??[])article(b.author+' · '+b.kind+' · '+dt(b.at).slice(11),b.title||'抖音原作',b.url,b.excerpt);
      table=`<p>题材库 · ${bloggers?.online?'采集端在线':'实时覆盖待核'} · 当日匹配 ${fmt(bloggers?.total)} 条</p>
        <button data-open="authors">选择博主并查询</button>`;
    }
    const headers=hint?'<div class="ro-row ro-head">'+hint.split('|').map(s=>'<span>'+s+'</span>').join('')+'</div>':'';
    const empty=this.tab===1 ? (news?'当日暂未收录该类记录':'正在读取出处') :
        !this.opinion?'当日来源待加载':this.tab===3?(this.opinion.bloggers?'暂无符合条件的作品或本人回复':'博主资料暂不可读取'):'当日样本暂无可展示的相关条目';
    const retry=(this.opinionError && this.tab!==1?
      '<p>部分出处读取失败</p><button data-retry="opinion">重试读取出处</button>':'')+
      (view?.error?`<p>新闻出处读取失败</p><button data-news-offset="${view.offset}">重试读取新闻</button>`:'');
    let pager='';
    if(view && news){
      const start=view.offset;
      const end=start+news.items.length;
      const label=cohort==='fixed'?'固定新闻出处':'出处';
      pager=`<div class="ro-news-pager">
        <small>${label} ${start||end<news.total?`${start+1}–${end} / `:''}${fmt(news.total)} 条</small>
        ${start>0?`<button data-news-offset="${Math.max(0,start-80)}">上一页</button>`:''}
        ${end<news.total && end>start?`<button data-news-offset="${end}">下一页</button>`:''}
      </div>`;
    }
    this.get('.ro-sources').innerHTML=`${controls}<div>${headers}${table||'<p>当日样本待补充</p>'}</div>
      <div class="ro-links"><h4>当日出处</h4>${pager}${retry}${items||(retry?'':'<p>'+empty+'</p>')}</div>`;
    this.health.labels();
  }
}
