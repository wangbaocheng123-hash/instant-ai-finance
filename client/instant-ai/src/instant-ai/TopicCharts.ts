export type Point = { at: number; value: number | null };
type Count = number | null;
export const esc = (v: unknown) => String(v ?? '').split('&').join('&amp;').split('<').join('&lt;').split('>').join('&gt;').split('"').join('&quot;').split("'").join('&#39;');
export const dt = (t?: number | null) => t ? new Date((t + 28800) * 1000).toISOString().slice(0,16).replace('T',' ') : '—';
export const num = (v: Count) => v == null ? '—' : v.toLocaleString('zh-CN');
export const pct = (a: number, b: Count) => b ? String(+(100*a/b).toFixed(2))+'%' : '—';
export const delay = (s: Count) => s == null ? '—' : s < 60 ? s+' 秒' : s < 3600 ? Math.floor(s/60)+' 分钟' : (s/3600).toFixed(1)+' 小时';
export const btn = (op: string, text: string, key = '', cls = '') => `<button type="button" class="${cls}" data-tm="${op}" data-key="${esc(key)}">${text}</button>`;
const paths: Record<string,string> = {
  search: 'M19 19l-4-4 M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0',
  time: 'M4 5v5h5 M4 10a8 8 0 1 1 1 7 M12 8v5l3 1',
  watch: 'M18 6a8 8 0 1 1-6-2 M16 11a4 4 0 1 1-4-3 M12 12l8-8',
  filter: 'M3 6h5m4 0h9M3 12h12m4 0h2M3 18h3m4 0h11M10 4v4m7 2v4M8 16v4',
  source: 'M4 6c0-4 16-4 16 0s-16 4-16 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0',
  news: 'M5 4h13v16H5z M8 8h7M8 12h7M8 16h4 M2 8v10q0 2 3 2',
  layers: 'M2 8l10-5 10 5-10 5z M3 12l9 5 9-5 M3 16l9 5 9-5',
  planet: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 10h6l3 3v6 M16 4l-2 5 6 1',
  trend: 'M4 20v-4m5 4v-7m5 7v-4m5 4V9 M3 11l6-6 5 5 7-7',
  people: 'M12 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M2 20q0-6 6-6t6 6 M16 5q6 4 0 7 M17 15q5 1 5 5',
  portion: 'M10 3a9 9 0 1 0 11 11H10z M14 3v7h7q-1-6-7-7',
  video: 'M3 6h12v12H3z M15 11l6-4v10l-6-4',
  chat: 'M3 5h18v13H9l-5 3v-3H3z M7 10h10m-10 4h7',
  bolt: 'M14 2L4 14h7l-1 8 10-13h-7z',
};
export const icon = (name: string) => `<svg class="tm-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
export function cards(items: [string,string,string,string,string][]) {
  return '<div class="tm-cards">'+items.map(([label,value,unit,hint,symbol])=>
    `<div><i>${icon(symbol)}</i><b>${label}</b><strong>${value}<small>${value==='—'?'':unit}</small></strong><span>${hint}</span></div>`).join('')+'</div>';
}
export const empty = (message: string) => `<div class="tm-empty">${esc(message)}</div>`;
export function chart(points: Point[], unit: string, days: number) {
  const values = points.flatMap(p=>p.value===null?[]:[p.value]);
  if (!values.length) return empty('暂无可核实的时间点，缺测不计为零');
  const peak = Math.max(...values), low = Math.min(...values), last = points[points.length-1]!.value;
  const max = Math.max(4,Math.ceil(peak/4)*4);
  const w = window.innerWidth < 670 ? 340 : 720, h = w===340 ? 185 : 230;
  const x = (i:number) => 29+(w-60)*i/Math.max(1,points.length-1);
  const y = (v:number) => h-30-(h-56)*v/max;
  let svg = `<defs><linearGradient id="tm-fill" x2="0" y2="1"><stop stop-color="#397aff" stop-opacity=".19"/><stop offset="1" stop-color="#397aff" stop-opacity=".015"/></linearGradient></defs>`;
  for(let i=0;i<5;i++) {
    const a=y(max*i/4);
    svg+=`<path d="M29 ${a}H${w-24}" stroke="#dce5f2" stroke-dasharray="4 4"/><text x="19" y="${a+4}" text-anchor="end">${max*i/4}</text>`;
  }
  let line = '', start = 0, end = 0;
  const flush = () => {
    if (line) svg+=`<path fill="url(#tm-fill)" d="${line} L${end} ${y(0)} H${start} Z"/><path fill="none" stroke="#245df4" stroke-width="3" stroke-linejoin="round" d="${line}"/>`;
    line='';
  };
  points.forEach(({value},i)=>{
    if (value===null) {flush();return;}
    if (!line) start=x(i);
    line+=(line?' L':'M')+x(i)+' '+y(value);
    end=x(i);
  });
  flush();
  const selected = new Set([points.findIndex(p=>p.value===peak),points.findIndex(p=>p.value===low),points.length-1]);
  const steps = Math.min(points.length-1, w===340 ? 3 : 6);
  const ticks = new Set(Array.from({length:steps+1},(_,j)=>Math.round(j*(points.length-1)/Math.max(1,steps))));
  points.forEach(({at,value},i)=>{
    const label=dt(at).slice(5);
    if (ticks.has(i)) svg+=`<text text-anchor="middle" x="${x(i)}" y="${h-7}">${days===1?label.slice(6):label.slice(0,5)}</text>`;
    if (value==null) return;
    const focus=selected.has(i), cy=y(value);
    svg+=`<g tabindex="0" class="tm-point" aria-label="${label} ${value}${unit}"><title>${label} 北京时间 · ${value}${unit}</title>
      <circle cx="${x(i)}" cy="${cy}" r="${focus?4.8:2.8}" stroke="#245df4" stroke-width="2.5" fill="${focus?'white':'#245df4'}"/>
      ${focus?`<text x="${x(i)}" y="${cy-11}" class="tm-value" text-anchor="middle">${value}</text>`:''}
      <circle cx="${x(i)}" cy="${cy}" r="10" fill="transparent"/></g>`;
  });
  return `<div class="tm-chart-meta"><span>单位 · ${unit}</span><b>最高 ${peak}</b><b>最低 ${low}</b><b>最新 ${num(last)}</b></div>
    <svg viewBox="0 0 ${w} ${h}" class="tm-plot" role="img" aria-label="趋势，单位${unit}">${svg}</svg>
    <small class="tm-reading">北京时间 · 悬停或点按查看数值 · 缺测断线</small>`;
}
export function bars(rows: [string,number][], unit:string) {
  const top = Math.max(1,...rows.map(r=>r[1]));
  return rows.length ? rows.map(([k,n])=>`<div class="tm-bar"><span>${esc(k)}</span><progress max="${top}" value="${n}"></progress><b>${num(n)} ${unit}</b></div>`).join('') : empty('暂无可统计的记录');
}
