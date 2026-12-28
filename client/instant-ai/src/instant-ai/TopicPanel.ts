import { watchKind } from './WatchStatus';
import {instantApi} from './api';
import {bars, btn, cards, chart, delay, dt, empty, esc, icon, num, pct, type Point} from './TopicCharts';
import './topic.css';
import {ChannelPanel} from './ChannelPanel';

type Author = {id:string; name:string};
type Plan = {q:string; aliases:string[]; include:string[]; exclude:string[]; groups:string[][]; entities:string[]};
type Config = Plan & {platforms:Record<string,string>;mode:string; days:number; scope:string; lang:string; region:string; authors:Author[];
  group:string; group_version:string; replies:boolean; price:boolean; event:number; target:string; horizon:string};
type Watch = {id:string; cfg:Config; minutes:number; active:boolean; due:number};
type Catalog = {groups:(Author & {authors:Author[]})[]; watches:Watch[]; history:{id:string;q:string;end:number;watch:string}[];
  authors:Author[]; online:boolean};
type Ref = {url:string; seen:number; publisher:string; source:string};
type Report = Ref & {event:string; title:string; published:number; basis:string; refs:Ref[]; tags:string[]};
type Rank = {id:string; title:string; count:number; at:number};
type News = {expired?:boolean; previous?:number|null;history?:Point[];total:number|null; raw:number; events:number|null; publishers:number|null; targeted:number; fixed:number;
  denominator:number|null; observed:number; curve:Point[]; new_events:Point[]; ranks:Rank[]; breakdown:[string,number][];
  stages:{label:string;count:number;curve:Point[]}[]; reports:Report[]; hot:Report[]};
type ResponseRow = Author & {first:number|null;delay:number|null;status:string;error:string;checked_from:number;checked_until:number;
  vote:string;history:{vote:string;at:number;manual:boolean}[];count:number;cumulative:number|null;delta:number|null};
type Work = {id:string;title:string;url:string;seen:number;published:number;version:number;basis:string;author:string;excerpt:string;
  verified:boolean;direct:boolean;delta:number|null;snapshot:{comments:number|null;likes:number|null;shares:number|null;at:number}|null;
  replies:{text:string;at:number}[];comments:string[]};
type Douyin = {total:number; responders:number; confirmed:number; complete:number; missing:number; silent:number;delta:number|null;
  comparable:number;curve:Point[];votes:Record<string,number>;topics:[string,number][];audience:Record<string,number>;
  authors:ResponseRow[];works:Work[];earliest:number|null;median:number|null;early:number};
type Job = {platforms:{key:string;name:string;account:string;state:string;note:string;last_ok:number;items:{title:string;url:string;published:number;observed:number}[]}[];id:string;version:string;cfg:Config;created:number;start:number;end:number;state:string;watch:string;online:boolean;
  news:News|null;dy:Douyin|null;current:number;
  sources:{key:string;name:string;state:string;note:string;count:number;last_ok:number;full:number}[]};
const status: Record<string,string> = {pending:'等待抓取',running:'正在抓取',ok:'成功',cached:'沿用快照',limited:'等待重试',failed:'失败',partial:'部分覆盖',complete:'完整检查',unchecked:'未检查'};
const input = (k:string, label:string, value='', type='text')=>`<label>${label}<input type="${type}" name="${k}" value="${esc(value)}"></label>`;
const options = (values: [string,string][], selected='')=>values.map(([k,v])=>`<option value="${esc(k)}" ${k===selected?'selected':''}>${esc(v)}</option>`).join('');
const link = (url:string, text:string) => /^https?:\/\//i.test(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>` : esc(text);
const box = (title:string, body:string, extra='')=>`<section class="tm-box"><header><h3>${title}</h3>${extra}</header>${body}</section>`;
const fold = (title:string, body:string, key:string)=>`<details data-fold="${key}"><summary>${esc(title)}</summary>${body}</details>`;
const dateField = (val:string) => val ? val + ':00+08:00' : undefined;
const short = (t:number)=>dt(t).slice(5);

export class TopicPanel {
  readonly element = document.createElement('section');

  private catalog:Catalog={groups:[],watches:[],history:[],authors:[],online:false};
  private active:Job|null=null;
  private tab='news';
  private selected:Author[]=[];
  private group='';
  private editor:Partial<Plan>={};
  private focus='';
  private rank='count';
  private expanded=false;
  private timer=0;
  private version=0;
  private controller=new AbortController();
  private watching='';
  private follow=false;
  private platforms:Record<string,string>={};
  private savedEnd='';
  private dialog=document.createElement('dialog');

  readonly channels=new ChannelPanel((key,account)=>{
    this.platforms={...this.platforms,[key]:account};
    if(this.val('mode')==='dy'){this.field('mode').value='both';this.tab='news';}
    this.render();
    this.q.focus();
  },()=>this.authors());

  constructor() {
    this.element.className='finance-panel tm-panel';
    this.element.id='topic-monitor';
    this.element.hidden=true;
    this.element.innerHTML=`
      <header class="panel-header tm-header"><div class="panel-heading"><h2>新闻与博主抓取</h2></div>
        <div class="tm-tabs">${btn('tab','新闻热度','news','on')}${btn('tab','抖音博主','dy')}</div>
        ${btn('sources',icon('source')+'来源与口径','','tm-desktop')}
      </header>
      <div class="tm-body">
        <div class="tm-mobile">${btn('new','＋ 新查询')}${btn('history','历史查询')}${btn('watches','持续监测')}${btn('sources','来源与口径')}</div>
        <div class="tm-watch-strip" aria-label="已保存监测" hidden></div>
        <form class="tm-search">
          <label>${icon('search')}<input type="search" placeholder="输入事件、人物、企业、行业或一句话" aria-label="自由题材" maxlength="120" required autocomplete="off"></label>
          ${btn('plan',icon('filter')+'检索条件')}${btn('watch',icon('watch')+'持续监测','','tm-soft')}
          <button class="tm-primary" type="submit">${icon('bolt')}立即抓取</button>
        </form>
        <div class="tm-filter">
          <select name="days" aria-label="时间窗">${options([['1','近 24 小时'],['7','近 7 日'],['30','近 30 日'],['0','自选时间']])}</select>
          <select name="mode" aria-label="抓取渠道">${options([['news','新闻 / 平台'],['dy','仅抖音博主'],['both','两个渠道']])}</select>
          <select name="lang" aria-label="语言">${options([['all','全部语言'],['zh','含中文'],['en','含英文']])}</select>
          <select name="scope" aria-label="新闻来源">${options([['all','全部来源'],['fixed','固定样本'],['search','定向检索'],['platform','仅查所选平台']])}</select>
          ${btn('authors',icon('people')+'选择博主','','tm-authors')}
          ${btn('platforms',icon('layers')+'平台通道','','tm-platforms')}
          <span class="tm-state" role="status"></span>
        </div>
        <div class="tm-sentiment" hidden>
          <button type="button" data-tm="sentiment"></button>
        </div>
        <div class="tm-custom" hidden>${input('start','起始时间','','datetime-local')}${input('end','截止时间','','datetime-local')} 北京时间</div>
        <div class="tm-options" hidden>
          ${input('region','标题含地点')}${input('event','事件发生时间','','datetime-local')}${input('target','观点目标')}${input('horizon','期限')}
          <input type="checkbox" name="price"><input type="checkbox" name="replies">
        </div>
        <div class="tm-msg" role="alert"></div><div class="tm-result"></div>
      </div>`;
    this.el('.tm-result').before(this.channels.element);
    this.dialog.className='tm-dialog';
    this.element.append(this.dialog);
    this.el('form').onsubmit=e=>{e.preventDefault();void this.run();};
    this.element.addEventListener('click',e=>{
      const b=(e.target as Element).closest<HTMLElement>('[data-tm]');
      if(b) void this.action(b.dataset.tm!,b.dataset.key||'').catch(err=>this.error(err));
    });
    this.q.oninput=()=>{this.setLocation();this.follow=false;this.watching='';this.editor={};this.savedEnd='';this.cancel();this.active=null;this.render();};
    this.field('days').onchange=()=>{
      this.el('.tm-custom').hidden=this.days!==0;
      this.savedEnd='';
      if(this.days && this.active) void this.run();
    };
    this.field('mode').onchange=()=>{
      const mode=this.val('mode');
      if(mode!=='both') this.tab=mode;
      this.render();
    };
    for(const k of ['lang','scope']) this.field(k).onchange=()=>{if(this.active)void this.run();};
    this.element.addEventListener('change',e=>{
      const target=e.target as HTMLSelectElement;
      if(target.name==='sort'){this.rank=target.value;this.render();}
      if(target.name==='pickGroup') this.pickGroup(target.value);
    });
    const tooltip = (e:Event)=>{
      const g=(e.target as Element).closest('.tm-point');
      const read=g?.closest('.tm-box')?.querySelector('.tm-reading');
      if(read) read.textContent=g?.querySelector('title')?.textContent||'';
    };
    for(const ev of ['pointerover','focusin','click']) this.element.addEventListener(ev,tooltip);
  }
  private el(s:string) {return this.element.querySelector<HTMLElement>(s)!;}
  private field(k:string) {return this.element.querySelector<HTMLInputElement>(`[name="${k}"]`)!;}
  private val(k:string) {return this.field(k).value.trim();}
  private get days(){return Number(this.val('days'));}
  private get q(){return this.element.querySelector<HTMLInputElement>('input[type=search]')!;}
  private cancel(){
    clearTimeout(this.timer);
    this.controller.abort();
    this.controller=new AbortController();
    this.version++;
  }
  private error(err:unknown){
    if(err instanceof Error && err.name==='AbortError') return;
    const message=err instanceof Error?err.message:'连接失败，请重试';
    const spot=this.dialog.open?this.el('.tm-dialog .tm-error'):this.el('.tm-msg');
    if(spot) spot.textContent=message;
  }
  openWatch(id?:string, job?:string|null){
    this.follow=!!id;
    if(id && job){
      void this.read(job,true).catch(e=>this.error(e));
    }else{
      void this.action('manage','').catch(e=>this.error(e));
    }
  }
  openDouyinBoard(){
    void this.action('new','');
    this.q.value='机器人';
    this.field('mode').value=this.tab='news';
    this.field('scope').value='platform';
    this.platforms={douyin_hot:''};
    this.render();
  }
  openRobotQuery(day:string, authors:boolean){
    void this.action('new','');
    this.q.value='机器人';
    this.field('mode').value=authors?'both':'news';
    this.tab=authors?'dy':'news';
    this.field('replies').checked=true;
    this.platforms={douyin_hot:'',weibo_hot:'',xiaohongshu_hot:''};
    const today=dt(Date.now()/1000).slice(0,10);
    if(day<=today && Date.parse(today)-Date.parse(day)<30*86400000){
      this.field('days').value='0';
      this.el('.tm-custom').hidden=false;
      this.field('start').value=day+'T00:00';
      this.field('end').value=day===today ? dt(Date.now()/1000).replace(' ','T')
        : new Date(Date.parse(day)+86400000).toISOString().slice(0,10)+'T00:00';
    }else{
      this.el('.tm-msg').textContent='该日已超出抓取窗口，可在上方查看归档。当前查询为近 24 小时。';
    }
    this.render();
    if(authors)void this.loadCatalog().then(()=>this.authors()).catch(e=>this.error(e));
  }
  show(on:boolean){
    this.element.hidden=!on;
    this.channels.show(on);
    this.element.classList.toggle('is-active',on);

    if(on){
      this.render();
      const id=new URL(location.href).searchParams.get('query');
      if(id && /^[a-f0-9]{32}$/.test(id) && !this.active){
        void this.loadCatalog().then(()=>this.read(id,true)).catch(e=>this.error(e));
      }else{
        if(this.active)this.setLocation(this.active.id);
        void this.refresh();
      }
    }
    else {this.cancel();this.dialog.close();}
  }
  returnToOverview(){
    this.show(false);
    this.setLocation();
  }
  private setLocation(id=''){
    const url=new URL(location.href);
    if(!['topic-monitor','robot-monitor'].includes(url.searchParams.get('section') || ''))return;
    url.searchParams.set('section','robot-monitor');
    if(id)url.searchParams.set('query',id);
    else url.searchParams.delete('query');
    window.history.replaceState(window.history.state,'',url);
  }
  private async call<T>(action:string,data:object={},signal?:AbortSignal) {
    return instantApi.topics<T>({action,...data},signal);
  }
  private async loadCatalog(){
    const data=await this.call<Catalog>('catalog',{},this.controller.signal);
    if(!data.history) return;
    this.catalog=data;
  }
  private history(n:number){
    return this.catalog.history.slice(0,n).map(h=>btn('load',icon('time')+`<span>${esc(h.q)}</span>${n>7?'<small>'+short(h.end)+'</small>':''}`,h.id,h.id===this.active?.id?'on':'')).join('')||'<small>暂无查询记录</small>';
  }
  async refresh(){
    void this.channels.reload();
    try{
      await this.loadCatalog();
      if(this.active) await this.read(this.active.id,false);
    }catch(e){this.error(e);}
  }
  private schedule(){
    clearTimeout(this.timer);
    const j=this.active;
    if(!j || this.element.hidden) return;
    const fetching=['pending','running'].includes(j.state);
    if(fetching || j.dy || (j.watch && this.follow)) this.timer=window.setTimeout(async()=>{
      if(this.dialog.open || document.hidden) return this.schedule();
      try{
        if(j.watch && this.follow && !fetching){
          await this.loadCatalog();
          const newer=this.catalog.history.find(h=>h.watch===j.watch);
          if(newer && newer.end>j.end) return void this.read(newer.id,true);
        }
        await this.read(j.id,false);
      }catch(e){this.error(e);this.schedule();}
    },fetching?1200:20000);
  }
  private config(){
    return {...this.editor,platforms:this.platforms,q:this.q.value.trim(),mode:this.val('mode'),days:this.days,scope:this.val('scope'),
      lang:this.val('lang'),authors:this.selected,group:this.group,region:this.val('region'),
      target:this.val('target'),horizon:this.val('horizon'),price:this.field('price').checked,replies:this.field('replies').checked,
      event:dateField(this.val('event')),start:this.days?undefined:dateField(this.val('start')),
      end:this.days?this.savedEnd||undefined:dateField(this.val('end'))};
  }
  private async run(watch=false,replace='',minutes=60){
    this.cancel();
    const version=this.version;
    this.el('.tm-msg').textContent='';
    this.active=null;this.setLocation();this.focus='';this.expanded=false;this.render();
    this.el('.tm-state').textContent='正在建立查询…';
    try{
      const job=await this.call<Job>(watch?'watch':'query',{...this.config(),replace,minutes},this.controller.signal);
      if(version!==this.version) return;
      this.active=job;this.savedEnd='';
      if(job.cfg.mode!=='both')this.tab=job.cfg.mode;
      this.setLocation(job.id);
      this.follow=watch;
      this.watching=watch?job.watch:'';
      if(watch)this.element.dispatchEvent(new Event('watch-changed'));
      this.render();this.schedule();
      void this.loadCatalog().catch(e=>this.error(e));
    }catch(e){
      if(version===this.version){this.render();this.error(e);}
    }
  }
  private async read(id:string, restore:boolean){
    if(restore){this.cancel();this.active=null;this.focus='';this.expanded=false;this.render();}
    const version=this.version;
    const job=await this.call<Job>('view',{id},this.controller.signal);
    if(version!==this.version) return;
    if(restore){
      this.restore(job.cfg);this.watching=job.watch;
      this.field('start').value=dt(job.start).replace(' ','T');
      this.field('end').value=dt(job.end).replace(' ','T');
    }
    const finished=this.active && this.active.state !== 'done' && job.state==='done';
    this.active=job;this.setLocation(job.id);this.render();this.schedule();
    if(finished)this.element.dispatchEvent(new Event('topic-complete'));
    if(job.watch && (finished || job.state==='failed'))this.element.dispatchEvent(new Event('watch-changed'));
  }
  private restore(c:Config){
    this.q.value=c.q;this.platforms=c.platforms||{};
    this.editor={aliases:c.aliases,include:c.include,exclude:c.exclude,groups:c.groups};
    this.group=c.group;this.selected=c.authors;
    this.tab=c.mode==='both'?this.tab:c.mode;
    for(const k of ['days','mode','lang','scope','region','target','horizon'] as const)this.field(k).value=String(c[k]);
    for(const k of ['price','replies'] as const)this.field(k).checked=c[k];
    this.field('event').value=c.event?dt(c.event).replace(' ','T'):'';
    this.el('.tm-custom').hidden=!!c.days;
  }
  private modal(title:string,content:string){
    this.dialog.innerHTML=`<header><h3>${esc(title)}</h3>${btn('close','关闭')}</header><div class="tm-error" role="alert"></div>${content}`;
    if(!this.dialog.open)this.dialog.showModal();
  }
  private pickGroup(key:string){
    const group=this.catalog.groups.find(g=>g.id===key);
    this.field('groupName').value=group?.name??'';
    this.field('bulk').value=(group?.authors??[]).map(a=>a.id+','+a.name).join('\n');
    this.dialog.querySelectorAll<HTMLInputElement>('[name=creator]').forEach(b=>b.checked=false);
  }
  private authors(){
    const list=this.catalog.authors.map(a=>`<label><input type="checkbox" name="creator" value="${esc(a.id)}">${esc(a.name)}</label>`).join('');
    this.modal('管理抖音博主',`<p>选择已有分组，或从资料库勾选。删除文本中的一行即可移除该账号。</p>
      <select name="pickGroup" aria-label="选择分组">${options([['','临时选择'],...this.catalog.groups.map((g):[string,string]=>[g.id,g.name])],this.group)}</select>
      ${input('groupName','组名',this.catalog.groups.find(g=>g.id===this.group)?.name)}
      <div class="tm-checks">${list}</div>
      <label>批量导入 · 每行一个稳定账号 ID 和名称，用逗号分开<textarea rows="6" name="bulk">${esc(this.selected.map(a=>a.id+','+a.name).join('\n'))}</textarea></label>
      <footer>${btn('remove-group','删除分组')}${btn('save-group','保存分组')}${btn('apply-group','使用所选博主','','tm-primary')}</footer>`);
  }
  private chosen(){
    const map=new Map<string,Author>();
    for(const line of this.val('bulk').split('\n').filter(Boolean)){
      const [id,name]=line.trim().split(/[,，\t]/);
      if(!id || !name?.trim() || !/^[\w-]{1,160}$/.test(id))throw Error('请输入账号 ID,名称，每行一组');
      map.set(id,{id,name:name.trim()});
    }
    for(const b of this.dialog.querySelectorAll<HTMLInputElement>('[name=creator]:checked')){
      const a=this.catalog.authors.find(a=>a.id===b.value);
      if(a)map.set(a.id,a);
    }
    return [...map.values()];
  }
  private async action(op:string,k:string):Promise<void>{
    const job=this.active;

    if(op==='close') return this.dialog.close();

    if(op==='new'||op==='search'){
      if(op==='new'){
        this.field('days').value='1';this.field('scope').value='all';this.field('lang').value='all';
        this.el('.tm-custom').hidden=true;
        this.cancel();this.setLocation();this.q.value='';this.editor={};this.active=null;this.watching='';this.savedEnd='';
        for(const n of ['target','region','event','horizon'])this.field(n).value='';
        this.field('price').checked=this.field('replies').checked=false;
        this.el('.tm-msg').textContent='';this.render();
      }
      this.q.focus();return;
    }
    if(op==='history')return this.modal('历史查询',`<div class="tm-history">${this.history(150)}</div>`);
    if(op==='load'){this.follow=false;this.dialog.close();await this.read(k,true);return;}
    if(op==='sentiment'){
      this.dialog.close();
      this.cancel();this.setLocation();this.follow=false;this.active=null;this.watching='';this.savedEnd='';
      if(this.goldIntent()){
        this.q.value='黄金';this.editor={};
        this.field('target').value='';this.field('horizon').value='';
      }
      if(this.val('mode')!=='both' || this.q.value==='黄金')this.field('mode').value='dy';
      this.tab='dy';
      this.field('price').checked=true;
      this.render();
      await this.loadCatalog();
      this.authors();
      return;
    }
    if(op==='authors')return this.authors();
    if(op==='platforms'){
      const defs=[['youtube','YouTube','频道 ID（UC 开头），留空用独立搜索密钥'],['facebook','Facebook','数字主页 ID，需另外授权主页读取'],['xiaohongshu','小红书','用户 ID，需已授权的笔记订阅'],['kuaishou','快手','主页 ID，需已授权的作品订阅'],['weibo','微博','留空读热搜，填用户 ID 读授权订阅']];
      this.modal('独立平台通道',`<p>可随新闻查询，也可在来源中选「仅查所选平台」。每个平台分别计数。抖音使用博主分组和独立的采集任务。</p>
        <h4>第三方公开榜单 · 热搜线索</h4>
        ${[['weibo_hot','微博'],['douyin_hot','抖音'],['xiaohongshu_hot','小红书']].map(([key,name])=>`<label><input name="platform" type="checkbox" value="${key}" ${key! in this.platforms?'checked':''}>${name}热榜</label>`).join('')}
        <h4>指定账号和平台检索</h4>
        <article><b>抖音</b> · ${this.selected.length} 人 · ${this.catalog.online?'采集器在线':'采集器未连接'} ${btn('authors','管理博主')}</article>
        ${defs.map(([key,name,hint])=>`<article><label><input type="checkbox" name="platform" value="${key}" ${key! in this.platforms?'checked':''}>${name}</label>
        <input name="ch-${key}" aria-label="${name}账号" value="${esc(this.platforms[key!])}" placeholder="${hint}"><small>${hint}</small></article>`).join('')}
        <footer>${btn('set-platforms','应用通道','','tm-primary')}</footer>`);return;
    }
    if(op==='set-platforms'){
      this.platforms=Object.fromEntries([...this.dialog.querySelectorAll<HTMLInputElement>('[name=platform]:checked')].map(b=>[b.value,b.value.endsWith('_hot')?'':this.val('ch-'+b.value)]));
      this.dialog.close();this.render();
      if(job?.news)await this.run();
      return;
    }
    if(op==='save-group'||op==='apply-group'){
      const authors=this.chosen();
      let group=this.val('pickGroup');
      if(op==='save-group'){
        const res=await this.call<{id:string}>('group',{id:group,authors,name:this.val('groupName')});
        group=res.id;await this.loadCatalog();
      }
      this.group=group;this.selected=authors;this.dialog.close();
      if(!job && this.savedEnd && this.q.value && authors.length)return this.action('plan','');
      if(job?.dy && authors.length){
        this.savedEnd=dt(job.end).replace(' ','T')+':00+08:00';await this.run();
      }else{if(job?.dy)this.active=null;this.render();}
      return;
    }
    if(op==='remove-group'){
      const id=this.val('pickGroup');
      if(id && confirm('删除分组？既有监测和历史仍保留当时的组员。')){
        await this.call('remove_group',{id});if(this.group===id)this.group='';
        await this.loadCatalog();this.authors();
      }return;
    }
    if(op==='tab'||op==='reaction'){
      this.tab=op==='reaction'?'dy':k;this.focus='';this.expanded=false;
      if(this.val('mode')!=='both') this.field('mode').value=this.tab;
      if(op==='reaction'&&job?.news){
        const event=job.news.ranks.find(r=>r.id===k)!;
        this.q.value=event.title.slice(0,120);
        const words=event.title.match(/[A-Za-z][A-Za-z0-9-]{3,}|[一-龥]{2,}/g)??[];
        const keys=words.filter(s=>!['this','that','from','with','into','after','over','will','have','says'].includes(s.toLowerCase())).slice(0,3);
        this.editor={aliases:[this.q.value,...keys.slice(0,1)],include:keys.slice(1)};
        this.field('mode').value='dy';this.savedEnd=dt(job.end).replace(' ','T')+':00+08:00';
        this.active=null;this.cancel();this.setLocation();this.render();
        if(!this.selected.length) return this.authors();
        return this.action('plan','');
      }
      this.render();return;
    }
    if(op==='plan'){
      if(!this.q.value.trim()){this.q.focus();return;}
      const p=await this.call<Plan>('plan',{...this.editor,q:this.q.value},this.controller.signal);
      this.modal('检索条件',`<p>识别到的实体 · ${esc(p.entities.join('、')||'按输入检索')}。同组词满足一项即可，组之间须同时匹配。</p>
        ${input('aliases','主词与别名 · 逗号分隔',p.aliases.join(', '))}
        ${input('groups','附加别名组 · 组间用分号',p.groups.map(g=>g.join(',')).join(';'))}
        ${input('include','必须包含全部词',p.include.join(', '))}${input('exclude','排除任一词',p.exclude.join(', '))}
        ${input('regionEdit','标题含地点',this.val('region'))}
        ${input('eventEdit','事件发生时间 · 北京时间，有可靠出处时填写',this.val('event'),'datetime-local')}
        ${input('targetEdit','观点目标',this.val('target'))}${input('horizonEdit','期限',this.val('horizon'))}
        <label><input type="checkbox" name="priceEdit" ${this.field('price').checked?'checked':''}>博主看多 / 看空</label>
        <label><input type="checkbox" name="repliesEdit" ${this.field('replies').checked?'checked':''}>计入有作者标记的本人回复</label>
        <footer>${btn('apply-plan','应用并抓取','','tm-primary')}</footer>`);
      return;
    }
    if(op==='apply-plan'){
      const terms=(s:string)=>s.split(/[,，、]/).map(x=>x.trim()).filter(Boolean);
      this.editor={aliases:terms(this.val('aliases')),groups:this.val('groups').split(/[;；]/).map(terms).filter(g=>g.length),include:terms(this.val('include')),exclude:terms(this.val('exclude'))};
      for(const name of ['region','event','target','horizon'])this.field(name).value=this.val(name+'Edit');
      for(const name of ['price','replies'])this.field(name).checked=this.field(name+'Edit').checked;
      this.dialog.close();await this.run();return;
    }
    if(op==='watch'||op==='watches'||op==='manage'){
      await this.loadCatalog();
      const watches=this.catalog.watches.map(w=>`<article><b>${esc(w.cfg.q)}</b> · ${watchKind(w.cfg.mode,w.cfg.scope,Object.keys(w.cfg.platforms??{}))} · 每 ${w.minutes} 分钟 · ${w.active?'下次 '+dt(w.due):'已暂停'}
        <footer>${btn('edit-watch','查看 / 编辑',w.id)}${btn('toggle',w.active?'暂停':'恢复',w.id)}</footer></article>`).join('');
      const mode=this.val('mode');
      const kind=watchKind(mode,this.val('scope'),Object.keys(this.platforms));
      const authors=mode==='news'?'':(this.field('price').checked?' · 看多 / 看空':' · 支持 / 反对')+' · '+this.selected.length+' 位博主';
      const suggest=mode==='news' && this.goldIntent();
      this.modal('持续监测',`${op!=='manage' && this.q.value.trim()?`<p>${esc(this.q.value)} · ${kind}${authors}。按滚动时间窗运行。</p>
        ${!this.days?'<label>单次日期已选，持续监测改用<select name="rolling"><option value="1">近 24 小时</option><option value="7">近 7 日</option><option value="30">近 30 日</option></select></label>':''}
        ${suggest?btn('sentiment','改为「黄金」抖音博主看多 / 看空监测，选择博主 ›'):''}
        <label>监测频率<select name="freq">${options([15,30,60,180,360,720,1440].map(m=>[String(m),'每 '+m+' 分钟']),String(this.catalog.watches.find(w=>w.id===this.watching)?.minutes||60))}</select></label>
        <footer>${this.watching?btn('subscribe','替换当前监测',this.watching):''}${btn('subscribe',this.watching?'另存为新监测':'开始持续监测','','tm-primary')}</footer>`:'<p>输入题材后可创建监测。单次查询不会自动订阅。</p>'}${watches}`);
      return;
    }
    if(op==='subscribe'){
      const m=Number(this.val('freq'));
      if(!this.days){
        this.field('days').value=this.val('rolling');
        this.savedEnd='';
        this.el('.tm-custom').hidden=true;
      }
      this.dialog.close();
      await this.run(true,k,m);
      return;
    }
    if(op==='toggle'){
      await this.call('toggle',{id:k,active:!this.catalog.watches.find(w=>w.id===k)?.active});
      this.element.dispatchEvent(new Event('watch-changed'));
      return this.action('manage','');
    }
    if(op==='edit-watch'){
      this.follow=true;this.dialog.close();this.watching=k;
      const recent=this.catalog.history.find(h=>h.watch===k);
      if(recent) await this.read(recent.id,true);
      else {this.cancel();this.active=null;this.restore(this.catalog.watches.find(w=>w.id===k)!.cfg);this.render();}
      return;
    }
    if(op==='sources')return this.modal('来源与口径',this.sources());
    if(op==='expand')this.expanded=!this.expanded;
    if(op==='focus')this.focus=this.focus===k?'':k;
    if(op==='days'){this.field('days').value=k;this.el('.tm-custom').hidden=k!=='0';if(k!=='0')await this.run();return;}
    if(op==='import'&&job?.dy){
      this.modal('导入授权历史快照',`<label>选择账号<select name="account">${options(job.cfg.authors.map(a=>[a.id,a.name]))}</select></label>
      <label>选择作品 JSON 文件<input type="file" name="file" accept=".json"></label><p>仅导入本人有权使用的资料，不会标为已完整检查。</p>${btn('do-import','导入','','tm-primary')}`);return;
    }
    if(op==='do-import'&&job){
      const file=this.field('file').files?.[0];
      if(!file||file.size>950000) throw Error('请选择小于 950 KB 的 JSON 文件');
      const data=JSON.parse(await file.text());
      const res=await this.call<{items:{ok:boolean;error:string}[]}>('import',{job_id:job.id,author_id:this.val('account'),works:data.works??data});
      this.dialog.close();this.el('.tm-msg').textContent='导入确认 '+res.items.filter(i=>i.ok).length+' 条，失败 '+res.items.filter(i=>!i.ok).length+' 条';
      await this.read(job.id,false);return;
    }
    if(op==='correct'&&job?.dy){
      this.modal('修订本人观点',`<p>按作品记录，保留此版本的修订历史。</p><select name="vote">${options(Object.keys(job.dy.votes).map(v=>[v,v]),'未明')}</select> ${btn('save-vote','确认修订',k,'tm-primary')}`);return;
    }
    if(op==='save-vote'&&job){
      await this.call('correct',{id:job.id,work:k,vote:this.val('vote')});this.dialog.close();await this.read(job.id,false);return;
    }
    this.render();
  }
  private sources(){
    const j=this.active;
    return `<p>新闻按公开标题、链接与时间匹配。固定样本为英国广播公司世界新闻和卫报新闻站点地图，仅在两者覆盖整个区间时计算占比。定向检索、即时 AI 历史库和平台榜单独立处理。</p>
      <p>新闻明细保留 72 小时，长窗口缺少的时段留空。发布时间决定归属，采集时刻单列。检索使用公开元数据，点击出处到原站阅读。</p>
      ${j?`<p>题材 · ${esc(j.cfg.q)}　${dt(j.start)} 至 ${dt(j.end)}（北京时间，截止点不含）</p>
        <p>命中任一 · ${esc(j.cfg.aliases.join('、'))}　同时包含 · ${esc([...j.cfg.groups.map(g=>g.join(' / ')),...j.cfg.include].join('、')||'不限')}　排除 · ${esc(j.cfg.exclude.join('、')||'无')}</p>
        <p>查询版本 ${esc(j.version)} · 组版本 ${esc(j.cfg.group_version)} · 任务 ${esc(j.id)}</p>
        ${j.sources.map(s=>`<article><b>${esc(s.name)}</b> · ${status[s.state]} · ${esc(s.note)} · 窗口内 ${s.count} 条<br>最后成功 ${dt(s.last_ok)} · 延迟 ${delay(s.last_ok?Math.max(0,j.current-s.last_ok):null)}</article>`).join('')}
        ${this.platformView(j)}`:'<p>当前尚未查询。可在「平台通道」按需选择独立来源。</p>'}
      <p>抖音按稳定账号 ID 统计。只有覆盖整个时间窗的账号进入回应率分母，历史作品单列。单次快照不计算评论增量。</p>`;
  }
  private platformView(j:Job){
    return (j.platforms||[]).map(p=>`<article><b>${esc(p.name)} · ${esc(p.account||(p.key==='weibo'?'公开热搜':'平台检索'))}</b>　${status[p.state==='cached'&&!p.last_ok?'limited':p.state]} · ${esc(p.note)} · 最近成功 ${dt(p.last_ok)}
      ${p.items.map(i=>`<p>${link(i.url,i.title)} · ${i.published?'发布 '+dt(i.published):'榜单观察 '+dt(i.observed)}</p>`).join('')}</article>`).join('');
  }
  private ranges(){
    return `<div class="tm-tabs tm-range">${['1','7','30','0'].map((k,i)=>btn('days',['24 小时','7 日','30 日','自选'][i]!,k,this.days===Number(k)?'on':'')).join('')}</div>`;
  }
  private goldIntent(){
    const q=this.q.value.trim();
    return /^(黄金|金价)$/.test(q) || (/黄金|金价/.test(q) && /抖音|博主|情绪|看[多空涨跌热]/.test(q));
  }
  private render(){
    const suggestion=this.el('.tm-sentiment');
    suggestion.hidden=!this.q.value.trim() || (!this.goldIntent() && this.val('mode')==='news') || this.field('price').checked && this.val('mode')!=='news';
    this.el('[data-tm=sentiment]').textContent=this.goldIntent()?'按「黄金」监测抖音博主看多 / 看空，选择博主 ›':
      '按看多 / 看空监测，选择抖音博主 ›';
    const j=this.active, dy=this.tab==='dy';
    this.channels.result(!!j);
    this.el('.tm-authors').innerHTML=icon('people')+(this.selected.length?this.selected.length+' 位博主':'选择博主');
    const keys=Object.keys(this.platforms);
    this.el('.tm-platforms').innerHTML=icon('layers')+(keys.length===1 && keys[0]==='douyin_hot'?'抖音热榜':'平台通道'+(keys.length?' · '+keys.length:''));
    for(const b of this.element.querySelectorAll<HTMLElement>('[data-tm=tab]')){
      b.classList.toggle('on',b.dataset.key===this.tab);
      b.setAttribute('aria-pressed',String(b.dataset.key===this.tab));
    }
    const state=this.el('.tm-state');
    const result=this.el('.tm-result');
    const opened=[...result.querySelectorAll<HTMLDetailsElement>('details[open]')].map(d=>d.dataset.fold);
    if(!j){
      state.textContent='';
      result.innerHTML=`<div class="tm-intro">${icon(dy?'people':'search')}<h3>${dy?'查看博主对同一事件的回应':'想了解什么题材？'}</h3>
      <p>${dy?'先选择博主，再输入题材。已有作品可用于回查。':'输入题材后按回车，先查看已有报道，再看各来源的抓取结果。'}</p>
      ${dy?btn('authors','管理博主','','tm-soft'):btn('history','查看历史查询','','tm-soft')}</div>`;
      return;
    }
    const platformOnly=!dy&&j.cfg.scope==='platform';
    const live=platformOnly?j.platforms:j.sources.filter(s=>s.key!=='archive');
    const done=live.filter(s=>s.state!=='pending').length;
    const ok=live.filter(s=>s.state==='ok').length;
    const fetching=j.state==='pending'||j.state==='running';
    const partial=dy?(!j.online||!!j.dy?.missing):ok<live.length || j.platforms?.some(p=>p.state!=='ok') || (!platformOnly&&!j.news?.denominator);
    const label=fetching?'正在抓取':j.state==='failed'?'抓取异常':dy&&!j.online?'历史快照 · 采集器未连接':partial?'部分覆盖':'本次完成';
    state.innerHTML=`<b class="${partial?'tm-amber':''}">● ${label} ${!dy&&live.length?(fetching?done:ok)+'/'+live.length:''}</b> 截至 ${short(j.end)} 北京时间`;
    if(dy?!j.dy:!j.news){
      this.savedEnd=dt(j.end).replace(' ','T')+':00+08:00';
      result.innerHTML=empty('本次未查询此渠道。保留题材和截止点，选择渠道后点「立即抓取」。');return;
    }
    const plat=this.platformView(j);
    const last=Math.max(0,...live.map(s=>s.last_ok||0));
    const note=dy ? '完整检查 '+(j.dy?.complete||0)+' / '+j.cfg.authors.length+' 位 · '+(j.online?'采集器有心跳，覆盖以逐人回执为准':'历史快照 · 采集器未连接') :
      (last?'最近采集成功 '+short(last)+' · 延迟 '+delay(Math.max(0,j.current-last)):'暂无成功采集')+
      (j.news?.expired?' · 历史数量已保留，部分报道已到期':!platformOnly&&this.days!==1?' · 标题只保留近 72 小时，早期缺测留空':'')+
      (j.news?.previous!=null?' · 同口径前期 '+j.news.previous+' 篇':'');
    result.innerHTML='<div class="tm-coverage">'+esc(note)+'</div>'+(dy?this.douyin(j.dy!):platformOnly?'':this.news(j.news!))+
      (!dy&&plat?box('平台通道 · 单独计量',plat,btn('platforms','选择平台')):'')+
      fold('来源覆盖、采集日志与查询版本',this.sources(),'sources');
    result.querySelectorAll<HTMLDetailsElement>('details').forEach(d=>{if(opened.includes(d.dataset.fold))d.open=true;});
  }
  private news(n:News){
    const event=n.ranks.find(e=>e.id===this.focus);
    const reports=event?n.reports.filter(r=>r.event===event.id):n.reports;
    const series=event?n.curve.map((p,i)=>{
      const v=reports.filter(r=>r.published>=p.at&&r.published<(n.curve[i+1]?.at??this.active!.end)).length;
      return {...p,value:v|| (p.value===null?null:0)};
    }):n.curve;
    const rows=n.ranks.slice(0,this.expanded?undefined:5).map((e,i)=>`<li class="${this.focus===e.id?'selected':''}">
      ${btn('focus',`<i>${i+1}</i><span>${esc(e.title)}</span><b>${e.count} 篇</b>`,e.id)}
      ${btn('reaction','查回应',e.id,'tm-reaction')}</li>`).join('');
    const stages=n.stages.map(s=>fold(s.label+' · '+s.count+' 篇 · '+pct(s.count,n.total),chart(s.curve,'篇',this.days),'stage'+s.label)).join('');
    const evidence=reports.map(r=>`<article><b>${link(r.url,r.title)}</b><p>${esc(r.publisher)} · 发布 ${dt(r.published)} · 命中 ${esc(r.basis)} · ${esc(r.tags.join('、'))}</p>
      ${r.refs.map(ref=>`<small>${link(ref.url,ref.publisher)} · ${ref.source==='google'||ref.source==='bing'?'定向检索':ref.source==='archive'?'历史库':'公开来源'} · 采集 ${dt(ref.seen)}</small>`).join('')}</article>`).join('');
    const eventBars=n.new_events.map(p=>`<div><b>${num(p.value)}</b><svg viewBox="0 0 20 80"><rect x="1" width="18" rx="2" y="${80-(p.value??0)*74/Math.max(...n.new_events.map(x=>x.value||1))}" height="${(p.value??0)*74/Math.max(...n.new_events.map(x=>x.value||1))}" fill="#6cc8bb"/></svg><small>${this.days===1?dt(p.at).slice(11,13):dt(p.at).slice(8,10)}</small></div>`).join('');
    return cards([['有效报道',num(n.total),'篇','原始命中 '+n.raw+' 篇 · 已去重','news'],['独立事件',num(n.events),'项','按实体、动作和时间归并估计','layers'],
      ['报道来源',num(n.publishers),'家','定向检索命中 '+n.targeted+' 篇','planet'],['固定样本关注度',pct(n.fixed,n.denominator),'',n.denominator?n.fixed+' 篇相关 / '+n.denominator+' 篇总报道':'分母不完整 · 已见 '+n.observed+' 篇','trend']])+
      `<div class="tm-grid">
       ${box('有效报道趋势',(event?btn('focus','×　'+esc(event.title),event.id,'tm-filtered'):'')+chart(series,'篇',this.days),this.ranges())}
       ${box('相关热点排行','<p>按去重报道数排序 · 点击事件查看曲线和出处</p>'+(rows?'<ol>'+rows+'</ol>':empty('当前样本未见相关报道')),n.ranks.length>5?btn('expand',this.expanded?'收起':'查看全部 ›'):'')}
       ${box('各时段新增事件',n.ranks.length?'<div class="tm-columns">'+eventBars+'</div><small>按首次报道时间归入各时段 · 缺测为横线</small>':empty('暂无已知事件'))}
       ${box('报道来源构成',bars(n.breakdown.slice(0,5),'篇')+'<small>按首个发布方归类，每篇计一次</small>')}
       </div>`+
      `<details data-fold="reports" ${event?'open':''}><summary>报道与出处 · ${reports.length} 篇</summary>${evidence||empty('没有匹配报道')}</details>`+
      (n.history?.length?fold('同期逐日观察 · 独立于当前新闻明细',chart(n.history,'篇',this.days),'history'):'')+
      fold('前沿技术 · 方向趋势与占比',stages+'<p>按标题中的阶段词计数，允许交叉。报道量不能证明技术水平或预测价格。</p>','tech')+
      fold('公开榜单补充 · '+n.hot.length+' 条',n.hot.map(r=>`<p>${link(r.url,r.title)} · 观察 ${dt(r.seen)}</p>`).join('')||empty('未观察到相关榜位，覆盖见采集日志'),'hot');
  }
  private douyin(d:Douyin){
    const cfg=this.active!.cfg;
    const focus=d.authors.find(a=>a.id===this.focus);
    const sort:[string,string][]=[['count','相关作品量'],['delta','评论增量'],['cumulative','累计评论'],['first','最早回应']];
    const key=this.rank as 'count'|'first'|'delta'|'cumulative';
    const list=d.authors.filter(a=>a[key]!=null&&(key!=='count'||a.first)).sort((a,b)=>(a[key]!-b[key]!)*(key==='first'?1:-1));
    const ranking=list.slice(0,this.expanded?undefined:5).map((a,i)=>`<li class="${focus?.id===a.id?'selected':''}">${btn('focus',`<i>${i+1}</i><span>${esc(a.name)}</span><b>${key==='first'?short(a.first!):num(a[key])+(key==='count'?' 条作品':' 条')}</b>`,a.id)}</li>`).join('');
    const votes=Object.entries(d.votes);
    const detail=(a:ResponseRow)=>`<article><b>${esc(a.name)} · ${esc(a.id)}</b>　${status[a.status]} ${esc(a.error)}<p>检查范围 ${dt(a.checked_from)} 至 ${dt(a.checked_until)} · 首次发声 ${dt(a.first)} · 回应时差 ${delay(a.delay)} · ${a.count} 条作品 · 评论增量 ${num(a.delta)}</p>
      <p>观点 · ${a.history.map(v=>esc(v.vote)+(v.manual?'（人工）':'')+' '+short(v.at)).join(' → ')||(a.status==='complete'?'未见发声':'覆盖不足')}</p>
      ${d.works.filter(w=>w.author===a.id).map(w=>fold(w.title||w.id,`<p>${link(w.url,'查看作品')} · 发布 ${dt(w.published)} · 采集 ${dt(w.seen)} · 第 ${w.version} 版</p>
      <p>${esc(w.basis)} · ${w.verified?'已确认文字':'标题或未确认文字'} · ${esc(w.excerpt)}</p>
      ${w.snapshot?`<p>快照 ${dt(w.snapshot.at)} · 评论 ${num(w.snapshot.comments)} · 点赞 ${num(w.snapshot.likes)} · 分享 ${num(w.snapshot.shares)} · 评论增量 ${num(w.delta)}</p>`:''}
      ${w.replies.map(r=>`<p>本人 · ${dt(r.at)} · ${esc(r.text)}</p>`).join('')}
      ${w.comments.map(t=>`<p>受众 · ${esc(t)}</p>`).join('')}${btn('correct','修订观点',w.id)}`,w.id)).join('')}</article>`;
    const known=d.complete||d.responders;
    return cards([['回应博主',num(known?d.responders:null),'人','完整覆盖中 '+d.confirmed+' 人 · 线索 '+(d.responders-d.confirmed)+' 人','people'],
      ['博主回应率',pct(d.confirmed,d.complete),'',d.complete+' 人查全 · '+d.missing+' 人缺采','portion'],
      ['相关作品',num(known?d.total:null),'条','同一作品只计一次','video'],['评论增量',num(d.delta),'条','可比作品 '+d.comparable+' 条','chat']])+
      `<div class="tm-grid">
       ${box('首次回应趋势',chart(d.curve,'人',this.days),this.ranges())}
       ${box('博主热度排行','<p>按'+sort.find(x=>x[0]===key)![1]+'排序 · 点按查看个人依据</p>'+(ranking?'<ol>'+ranking+'</ol>':empty('此指标暂无可比数据'))+(list.length>5?btn('expand',this.expanded?'收起':'查看全部 ›'):''),`<select name="sort" aria-label="博主排行指标">${options(sort,key)}</select>`)}
       ${box('博主观点分布',`<p>${esc([cfg.target,cfg.horizon].filter(Boolean).join(' · ')||'最近可核实的明确判断')} · 每人一票</p><svg class="tm-votes" viewBox="0 0 100 4" preserveAspectRatio="none">${votes.map(([,v],i)=>`<rect x="${100*votes.slice(0,i).reduce((s,x)=>s+x[1],0)/(d.responders||1)}" width="${100*v/(d.responders||1)}" height="4" fill="${['#235beb','#0a8983','#8166d1','#93a2b6'][i]}"/>`).join('')}</svg>
       <div class="tm-vote-labels">${votes.map(([v,n])=>`<span>${esc(v)}<b>${n} 人</b></span>`).join('')}</div><p>${d.silent} 人查全未见回应 · 缺采账号不作沉默判断</p>`)}
       ${box('博主关注热点',bars(d.topics.slice(0,5),'人')+'<small>按提及各子话题的独立博主计数</small>')}
       </div>`+
      (focus?box('单人查看',detail(focus),btn('focus','返回全组',focus.id)):'')+
      box('覆盖与回应速度',`<p>${cfg.event?'事前讨论 '+d.early+' 人 · 最早回应 '+delay(d.earliest)+' · 中位时差 '+delay(d.median):'未指定可靠的事件发生时间，仅显示首次发声时间。'} ${cfg.replies?'含已标记的本人回复':'仅统计相关作品'}</p>
      ${fold('逐人核对作品、原文和观点变化',d.authors.map(detail).join(''),'authors')}`,btn('import','导入历史快照'))+
      fold('受众评论 · 与作者观点分开统计',bars(Object.entries(d.audience),'条'),'audience');
  }
}
