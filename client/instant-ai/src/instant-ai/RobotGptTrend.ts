import type { RobotGptSnapshot } from './RobotGptPanel.js';

export type DayPoint = {
  day: string; news_count: number | null; event_count?: number | null; heat: number | null;
  heat_reason?: string | null; received?: string; revision?: number; state: string;
};
type Series = 'news_count' | 'event_count' | 'heat';

const DAY = 86_400_000;
const colors = { news_count: '#245fd5', event_count: '#008377', heat: '#7352c4' };
const names = { news_count: '相关报道', event_count: '去重事件', heat: '相对热度' };
const units = { news_count: '篇', event_count: '件', heat: '' };
const shortDay = (day: string) => day.slice(5).replace('-', '/');
const count = (value: number | null | undefined) => Number.isFinite(value) ? String(value) : '—';

function svg<K extends keyof SVGElementTagNameMap>(tag: K, attributes: Record<string, string | number>, text?: string) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
  if (text) node.textContent = text;
  return node;
}

export function drawGptTrend(host: HTMLElement, data: RobotGptSnapshot, heat: boolean, select: (day: string) => void) {
  const series: Series[] = heat ? ['heat'] : ['news_count', 'event_count'];
  const end = Date.parse(data.target);
  const points = data.points.filter(p => Date.parse(p.day) <= end && Date.parse(p.day) > end - data.days * DAY);
  const selected = points.find(p => p.day === data.day);
  const readout = document.createElement('div');
  readout.className = 'robot-gpt-readout';
  const guide = document.createElement('p');
  guide.className = 'robot-gpt-guide';
  const note = heat
    ? '100 为此前连续 28 个同口径完整日的平均关注度。'
    : '空心点为部分样本，缺数断线。事件不含待核实项。';
  const oldFocus = host.contains(document.activeElement);
  host.replaceChildren(readout);
  const show = (point?: DayPoint) => {
    const date = document.createElement('span');
    const day = point?.day ?? data.day;
    const inRange = Date.parse(day) > end - data.days * DAY;
    date.textContent = (day.slice(0, 4) === data.target.slice(0, 4) ? shortDay(day) : day) + (!inRange ? ' · 范围外' : !point ? ' · 无日报'
      : point.state !== 'complete' ? ' · 部分样本' : ' · 完整样本');
    date.title = day;
    readout.replaceChildren(date);
    for (const key of series) {
      const item = document.createElement('span');
      item.style.setProperty('--ink', colors[key]);
      const value = document.createElement('strong');
      value.textContent = count(point?.[key]);
      item.append(names[key], value, units[key]);
      readout.append(item);
    }
    guide.textContent = heat && point?.heat_reason ? point.heat_reason + '。' + note : '点选日期可查日报。' + note;
  };
  show(selected);

  if (!points.some(p => series.some(key => Number.isFinite(p[key])))) {
    const empty = document.createElement('div');
    empty.className = 'robot-gpt-empty';
    const title = document.createElement('strong');
    title.textContent = heat ? '这段时间暂无可比热度' : '这段时间暂无可统计的报道或事件';
    empty.append(title, heat ? '需要当日固定样本完整，且此前连续 28 个同口径完整日的平均关注占比至少为 0.1%。可切回「报道与事件」查看采集量。'
      : '可扩大时间范围或查看日报的采集状态。');
    host.append(empty);
    return;
  }

  // Trim only the empty lead-in. Internal gaps and the span to the last closed day stay on a calendar scale.
  const start = Date.parse(points[0]!.day);
  const days = Math.round((end - start) / DAY);
  const peak = Math.max(heat ? 100 : 1, ...points.flatMap(p => series.map(key => p[key] ?? 0)));
  const step = heat ? Math.ceil(peak / 100) * 25 : Math.ceil(peak / 4);
  const plot = svg('svg', { class: 'robot-gpt-plot', role: 'group',
    'aria-label': heat ? 'GPT 相对热度历史曲线' : 'GPT 相关报道与去重事件逐日曲线' });
  host.append(plot, guide);

  let drawn = false;
  const draw = () => {
    const width = plot.clientWidth;
    if (!width) return;
    const left = 12 + String(step * 4).length * 7;
    const right = width - (days >= 365 ? 30 : 24);
    const bottom = 174;
    const x = (i: number) => days ? left + 9 + (right - left - 9) * i / days : width / 2;
    const at = (p: DayPoint) => x((Date.parse(p.day) - start) / DAY);
    const y = (v: number) => bottom - v * 38 / step;
    const focused = plot.contains(document.activeElement);
    plot.replaceChildren();
    plot.setAttribute('viewBox', `0 0 ${width} 210`);
    for (let i = 0; i <= 4; i++) {
      const level = y(i * step);
      plot.append(svg('line', { x1: left, x2: width - 6, y1: level, y2: level, stroke: '#e4eaf3' }),
        svg('text', { x: left - 7, y: level + 4, 'text-anchor': 'end' }, String(i * step)));
    }
    if (heat) plot.append(svg('line', { x1: left, x2: width - 6, y1: y(100), y2: y(100),
      stroke: colors.heat, 'stroke-dasharray': '5 4' }));
    const ticks = Math.min(days, Math.max(1, Math.floor((right - left) / (days >= 365 ? 79 : 55))));
    for (let i = 0; i <= ticks; i++) {
      const offset = ticks ? Math.round(days * i / ticks) : 0;
      const day = new Date(start + offset * DAY).toISOString().slice(0, 10);
      plot.append(svg('text', { x: x(offset), y: 201, 'text-anchor': 'middle' },
        days >= 365 ? day.slice(0, 7) : shortDay(day)));
    }
    for (const key of series) {
      let run: DayPoint[] = [];
      const stroke = () => {
        if (run.length < 2) return;
        const d = 'M' + run.map(p => `${at(p)} ${y(p[key]!)}`).join(' L');
        if (key === series[0]) {
          plot.append(svg('path', { d: d + ` V${bottom} H${at(run[0]!)} Z`, fill: colors[key], opacity: 0.06 }));
        }
        plot.append(svg('path', { 'data-series': key, d, stroke: colors[key], 'stroke-width': 2.4,
          'stroke-linejoin': 'round', fill: 'none' }));
      };
      for (const p of points) {
        const last = run[run.length - 1];
        if (!Number.isFinite(p[key]) || (last && Date.parse(p.day) - Date.parse(last.day) !== DAY)) {
          stroke();
          run = [];
        }
        if (Number.isFinite(p[key])) run.push(p);
      }
      stroke();
    }

    const groups: SVGGElement[] = [];
    const slot = (right - left - 9) / Math.max(1, days);
    const focusIndex = selected ? points.indexOf(selected) : points.length - 1;
    const highlight = (index: number) => {
      plot.querySelector('.is-highlighted')?.classList.remove('is-highlighted');
      groups[index]?.classList.add('is-highlighted');
      show(points[index]);
    };
    points.forEach((p, i) => {
      const px = at(p);
      const label = series.map(key => names[key] + count(p[key]) + units[key]).join('，');
      const group = svg('g', { 'data-day': p.day, role: 'button', tabindex: i === focusIndex ? 0 : -1,
        'aria-pressed': String(selected === p), 'aria-label': `${p.day}，${label}，查看日报` });
      const half = Math.max(0.1, Math.min(slot / 2, 29));
      const hitStart = Math.max(0, px - half);
      group.append(svg('rect', { x: hitStart, y: 1, width: Math.min(width, px + half) - hitStart, height: 186, fill: 'transparent' }),
        svg('line', { x1: px, x2: px, y1: 9, y2: bottom, class: 'robot-gpt-crosshair' }));
      for (const key of series) {
        if (!Number.isFinite(p[key])) continue;
        const same = key === 'news_count' && p.news_count === p.event_count;
        const radius = slot < 7 ? 1.7 : same ? 6 : 4;
        group.append(svg('circle', { 'data-series': key, cx: px, cy: y(p[key]!), r: radius,
          fill: p.state === 'complete' ? colors[key] : '#fff', stroke: colors[key], 'stroke-width': slot < 7 ? 1 : 2 }));
        if (slot >= 46 && !(same && p.news_count === 0)) {
          const lower = key === 'event_count' ? p.event_count! <= (p.news_count ?? 0) : key === 'news_count' && p.news_count! < (p.event_count ?? 0);
          const dy = lower ? 18 : -11;
          group.append(svg('text', { x: px, y: y(p[key]!) + dy, 'text-anchor': 'middle',
            style: 'fill:' + colors[key], class: 'robot-gpt-value' }, count(p[key])));
        }
      }
      group.onpointerenter = group.onfocus = () => highlight(i);
      group.onpointerleave = group.onblur = () => highlight(selected ? focusIndex : -1);
      group.onclick = () => select(p.day);
      group.onkeydown = e => {
        if (e.key === 'Enter' || e.key === ' ') select(p.day);
        else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') groups[i + (e.key === 'ArrowRight' ? 1 : -1)]?.focus();
        else return;
        e.preventDefault();
      };
      groups.push(group);
      plot.append(group);
    });
    highlight(selected ? focusIndex : -1);
    if (focused || (oldFocus && !drawn)) groups[focusIndex]?.focus({ preventScroll: true });
    drawn = true;
  };
  const observer = new ResizeObserver(draw);
  observer.observe(plot);
  return observer;
}
