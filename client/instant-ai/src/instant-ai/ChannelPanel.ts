import {bad,busy,states} from './ChannelHealth';
import {instantApi} from './api';
import {esc,icon,delay} from './TopicCharts';

export type Channel = {
  id:string; name:string; group:string; state:string; note:string; success?:number; attempted?:number;
  projected?:number; observed?:number; finished?:number; trouble?:number; failed?:number; failures?:number; recovered?:number;
  waiting?:number; heartbeat?:number; due?:number; available?:number; probe?:boolean;
  platform?:string; account?:string; saved?:boolean; feed?:boolean;
};
export type ChannelSnapshot={feeds?:Record<string,string>;now:number;items:Channel[];events:{id:string;at:number;state:string;note:string}[]};
const stamp=(t?:number)=>t?new Date((t+28800)*1000).toISOString().slice(0,19).replace('T',' '):'暂无记录';
const button=(op:string,label:string,id='',cls='')=>`<button type="button" data-ch="${op}" data-id="${esc(id)}" class="${cls}">${label}</button>`;
const templates:Record<string,[string,string]>={
  feed:['公开新闻订阅','从已核验的目录中新增。随之后的「全部来源」查询和新监测运行，已建任务保持原样。'],
  youtube:['YouTube 频道','填写 UC 开头的 24 位频道 ID，使用官方公开订阅。'],
  facebook:['Facebook 主页','填写数字主页 ID，服务器需有对应主页的读取授权。'],
  weibo:['微博博主','填写用户 ID，需在服务器上接通授权订阅。'],
  xiaohongshu:['小红书博主','填写用户 ID，需在服务器上接通授权笔记订阅。'],
  kuaishou:['快手博主','填写主页 ID，需在服务器上接通授权作品订阅。'],
  douyin:['抖音博主','选择资料库博主或填写稳定 ID 和名称，保存分组，再创建题材监测。']
};
const top=['google','douyin_hot','worker','library','weibo_hot','xiaohongshu_hot'];
const groups=['重点','全部','异常','已停用','待接入','社交平台','社区讨论','新闻检索','公开热榜','博主','平台账号','财经定时','机器人','变动记录'];

export class ChannelPanel {
  readonly element=document.createElement('section');
  private snapshot?:ChannelSnapshot;
  private filter='重点';
  private timer=0;
  private version=0;
  private visible=false;
  private watching=false;
  private controller?:AbortController;
  onStatus?:(snapshot:ChannelSnapshot|undefined, stale:boolean)=>void;
  private visibility=()=>{this.stop();if(!document.hidden)void this.reload();};
  private stop(){
    this.version++;
    clearTimeout(this.timer);
    this.controller?.abort();
  }
  watch(on:boolean){
    if(this.watching===on)return;
    this.watching=on;
    if(on){
      document.addEventListener('visibilitychange',this.visibility);
      if(!this.visible)void this.reload();
    }else{
      document.removeEventListener('visibilitychange',this.visibility);
      if(!this.visible)this.stop();
    }
  }
  private expanded=true;
  private explicit=false;
  private selected='';
  private pending='';
  constructor(private choose:(key:string,account:string)=>void,private authors:()=>void){
    this.element.className='ch-panel';
    this.element.innerHTML=`<header>
      ${button('expand',icon('source')+'采集渠道','','ch-title')}
      <div class="ch-summary" role="status">正在读取各渠道状态…</div>
      ${button('add','＋ 新增渠道','','tm-soft')}${button('expand','收起','','ch-fold')}
      </header>
      <div class="ch-alert" role="alert"></div><div class="ch-message" role="status"></div>
      <div class="ch-main">
        <form class="ch-add" hidden>
          <b>保存账号渠道</b>
          <select aria-label="新增渠道类型">${Object.entries(templates).map(([k,v])=>`<option value="${k}">${v[0]}</option>`).join('')}</select>
          <select aria-label="公开新闻订阅" class="ch-feed"></select>
          <input placeholder="公开账号 ID" aria-label="公开账号 ID" maxlength="96" required autocomplete="off">
          <input placeholder="显示名称（可选）" aria-label="显示名称" maxlength="40" autocomplete="off">
          <button type="submit" class="tm-primary">保存渠道</button>${button('cancel','取消')}
          <small class="ch-hint"></small>
          <small>请勿填写网址、密码或密钥。保存后可检测，再选「用于查询」并创建持续监测。新网站需先核验公开接口并增加采集程序。</small>
        </form>
        <div class="ch-tools"><div class="ch-filters"></div><input type="text" aria-label="查找渠道" placeholder="查找渠道或账号"></div>
        <div class="ch-rows"></div>
        <footer><span></span>${button('refresh','刷新状态')}</footer>
      </div>`;
    const form=this.element.querySelector('form')!;
    const select=form.querySelector('select')!;
    const [account,label]=Array.from(form.querySelectorAll('input')) as [HTMLInputElement,HTMLInputElement];
    const feed=form.querySelector<HTMLSelectElement>('.ch-feed')!;
    const hint=()=>{
      this.el('.ch-hint').textContent=templates[select.value]![1];
      const dy=select.value==='douyin';
      feed.hidden=feed.disabled=select.value!=='feed';
      account.hidden=account.disabled=label.hidden=dy||!feed.hidden;
      form.querySelector('button')!.textContent=dy?'选择博主':'保存渠道';
    };
    select.onchange=hint;
    hint();
    form.onsubmit=e=>{
      e.preventDefault();
      if(select.value==='douyin'){this.authors();return;}
      if(select.value==='feed'){void this.send('channel_feed',{id:feed.value});return;}
      void this.send('channel_save',{platform:select.value,account:account.value.trim(),label:label.value.trim()});
    };
    this.search.oninput=()=>{if(this.filter==='重点'||this.filter==='变动记录')this.filter='全部';this.paint();};
    this.element.addEventListener('click',e=>{
      const b=(e.target as HTMLElement).closest<HTMLElement>('[data-ch]');
      if(!b)return;
      const op=b.dataset.ch, id=b.dataset.id!;
      if(op==='expand'){this.explicit=!this.expanded;this.setOpen(!this.expanded);}
      if(op==='refresh')void this.reload();
      if(op==='add'){this.open();form.hidden=false;select.focus();}
      if(op==='cancel')form.hidden=true;
      if(op==='filter'){this.search.value='';this.filter=id;this.paint();}
      if(op==='check')void this.send('channel_check',{id});
      if(op==='remove')void this.send('channel_remove',{id});
      if(op==='use'){
        const r=this.snapshot?.items.find(v=>v.id===id);
        if(r?.platform){this.choose(r.platform,r.account||'');this.explicit=false;this.setOpen(false);this.message('已选择 '+r.name+'，输入题材后点「立即抓取」或「持续监测」。');}
      }
      if(op==='authors')this.authors();
    });
  }
  private get search(){return this.element.querySelector<HTMLInputElement>('.ch-tools input')!;}
  private el(selector:string){return this.element.querySelector<HTMLElement>(selector)!;}
  private message(s:string){this.el('.ch-message').textContent=s;}
  private setOpen(on:boolean){
    this.expanded=on;
    this.el('.ch-main').hidden=!on;
    this.el('.ch-fold').textContent=on?'收起':'展开';
    this.el('.ch-title').setAttribute('aria-expanded',String(on));
  }
  open(){this.explicit=true;this.setOpen(true);this.element.scrollIntoView({block:'start'});void this.reload();}
  result(active:boolean){
    if(!this.el('.ch-add').hidden)return;
    if(active && !this.explicit)this.setOpen(false);
    if(!active && !this.expanded && !this.explicit)this.setOpen(true);
  }
  show(on:boolean){
    this.visible=on;
    if(!on && !this.watching)this.stop();
    if(on && new URL(location.href).searchParams.has('query'))void this.reload();
  }
  private async send(action:string,params:object){
    try{
      const data=await instantApi.topics<{id:string}>({action,...params});
      if(action==='channel_feed'){
        this.filter='新闻检索';this.search.value='';this.selected=data.id;
        this.el('.ch-add').hidden=true;
        this.message('已添加新闻订阅，可立即检测。新查询选「全部来源」即可使用。');
      }else if(action==='channel_save'){
        this.filter='平台账号';this.search.value='';this.selected=data.id;
        this.el('.ch-add').hidden=true;
        this.message('账号已保存。请检查接入状态，保存不会自动开通授权。');
      }else if(action==='channel_check'){
        this.pending=data.id;
        this.message('已提交检测，正在等待渠道回执。');
      }else this.message('已移出常用渠道。已建监测和近期传输记录仍保留。');
      await this.reload();
    }catch(e){this.message(e instanceof Error?e.message:'暂时无法保存操作');}
  }
  async reload(){
    if((!this.visible&&!this.watching)||document.hidden)return;
    this.stop();
    const turn=this.version;
    const controller=this.controller=new AbortController();
    const timeout=window.setTimeout(()=>controller.abort(),12000);
    try{
      const data=await instantApi.topics<ChannelSnapshot>({action:'channels'},controller.signal);
      if(!Array.isArray(data.items)||!Number.isFinite(data.now))throw Error('Invalid channel status');
      if(turn!==this.version)return;
      this.snapshot=data;
      this.onStatus?.(data,false);
      const feed=this.el('.ch-feed') as HTMLSelectElement;
      if(!feed.options.length)feed.innerHTML=Object.entries(data.feeds||{}).map(([id,title])=>`<option value="${esc(id)}">${esc(title)}</option>`).join('');
      this.el('.ch-alert').textContent='';
      const result=data.items.find(r=>r.id===this.pending);
      if(result && !busy(result)){
        this.message(result.name+' · '+states[result.state]+' · '+result.note);
        this.pending='';
      }
      if(this.visible)this.paint();
    }catch{
      if(turn===this.version){
        this.el('.ch-alert').textContent='状态读取失败。下方仅保留上次结果，正在重试。';
        this.onStatus?.(this.snapshot,true);
      }
    }finally{
      clearTimeout(timeout);
      if(turn===this.version && (this.visible||this.watching))
        this.timer=window.setTimeout(()=>void this.reload(),this.pending?2000:this.visible?10000:30000);
    }
  }
  private paint(){
    const data=this.snapshot;
    if(!data)return;
    const {items,events,now}=data;
    const failures=items.filter(bad);
    this.el('.ch-summary').innerHTML=`<span>共 ${items.length} 条</span><span class="ch-green">成功 ${items.filter(i=>i.state==='ok').length}</span>
      <span>进行中 ${items.filter(busy).length}</span><span class="${failures.length?'ch-red':''}">异常 ${failures.length}</span><span>待接入 ${items.filter(i=>['setup','auth'].includes(i.state)).length}</span><span>已停用 ${items.filter(i=>i.state==='paused').length}</span>`;
    const filters=this.el('.ch-filters');
    const tabs=groups.map(g=>button('filter',g+(g==='异常'?' '+failures.length:''),g,g===this.filter?'on':'')).join('');
    if(filters.innerHTML!==tabs)filters.innerHTML=tabs;
    const q=this.search.value.trim().toLowerCase();
    let rows=items.filter(i=>(i.name+' '+i.id).toLowerCase().includes(q));
    if(this.filter==='重点')rows=top.map(id=>items.find(v=>v.id===id)!).filter(Boolean);
    else if(this.filter==='异常')rows=rows.filter(bad);
    else if(this.filter==='已停用')rows=rows.filter(v=>v.state==='paused');
    else if(this.filter==='待接入')rows=rows.filter(v=>['setup','auth'].includes(v.state));
    else if(this.filter!=='全部')rows=rows.filter(v=>v.group===this.filter);
    if(this.filter==='平台账号'||this.filter==='新闻检索')rows.sort((a,b)=>Number(b.id===this.selected)-Number(a.id===this.selected)||Number(!!b.saved)-Number(!!a.saved));
    const list=this.el('.ch-rows');
    const html=this.filter==='变动记录'?events.map(e=>`<div class="ch-event"><time>${stamp(e.at)}</time><b>${esc(items.find(i=>i.id===e.id)?.name||e.id)}</b><span class="${e.state==='recovered'?'ch-green':'ch-red'}">${states[e.state]}</span>${esc(e.note)}</div>`).join(''):
      rows.map(r=>this.row(r,now)).join('');
    const focus=list.contains(document.activeElement)?document.activeElement as HTMLElement:null;
    list.innerHTML=html||'<p>当前没有符合条件的记录</p>';
    if(focus)Array.from(list.querySelectorAll<HTMLElement>('button')).find(v=>v.dataset.id===focus.dataset.id && v.dataset.ch===focus.dataset.ch)?.focus({preventScroll:true});
    this.el('footer span').textContent=(this.filter==='变动记录'?'近 7 日最近 80 条异常与恢复':'按需线路显示最近一次实测，检测不创建订阅')+' · 北京时间 '+stamp(now)+' 更新 · 每 10 秒刷新';
  }
  private row(r:Channel,now:number){
    const tone=bad(r)?'red':busy(r)?'blue':['ok','online','receipt'].includes(r.state)?'green':'gray';
    const due=r.due||r.available;
    const title=r.group+(r.group==='新闻检索'?' · 按需':r.group==='公开热榜'?' · 每 10 分钟':'')+(r.feed&&!r.saved?' · 仅保留记录':'')+(r.saved?' · 已保存':'')+(r.account?' · '+r.account:'');
    const note=r.group==='新闻检索' && (r.id==='google'||r.id==='bing')?'检测用公开词「机器人」':'';
    const info=(label:string,t?:number)=>t?`<small>${label} ${stamp(t)}</small>`:'';
    return `<div class="ch-row ${r.id===this.selected?'ch-picked':''}">
      <div><b>${esc(r.name)}</b><small>${esc(title)}</small></div>
      <div><span class="ch-tag ch-${tone}">${states[r.state]}</span>
        ${r.failures?`<small>连续 ${r.failures} 次异常</small>`:''}</div>
      <div><span>${esc(r.note)}</span>
        ${info('榜单时间',r.observed)}${info('机器人库最近样本',r.projected)}${info('最近心跳',r.heartbeat)}
        ${r.trouble?`<small class="ch-red">${r.state==='offline'?'判定断开':'异常始于'} ${stamp(r.trouble)} · ${delay(now-r.trouble)}</small>`:''}
        ${info('等待始于',r.waiting)}${info('最近完成',r.finished && r.finished!==r.success && !busy(r)?r.finished:undefined)}${!r.trouble?info('上次异常',r.failed)+info('最近恢复',r.recovered):''}
        ${r.due?info('计划时间',r.due):due && due>now?info(bad(r)?'暂停请求至':'可再检测',due):''}
        ${r.trouble && due && due>now && bad(r)?'<small class="ch-red">退避中，暂不重复请求</small>':''}
      </div>
      <div>${info(r.state==='running'?'开始传输':'最近尝试',r.attempted)}<small>最近成功 ${stamp(r.success)}</small></div>
      <div class="ch-actions">
        ${r.probe && !busy(r) && (!due || due<=now)?button('check','立即检测',r.id,'tm-soft'):''}
        ${r.platform && r.state!=='setup'?button('use','用于查询',r.id):''}
        ${r.id==='worker'?button('authors','选择博主'):''}
        ${r.saved?button('remove',r.feed?'移出新查询':'移出常用',r.id):''}
        ${note?`<small>${note}</small>`:''}
      </div></div>`;
  }
}
