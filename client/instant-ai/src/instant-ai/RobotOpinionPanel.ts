import { instantApi } from './api.js';
import type { RobotSnapshot } from './RobotPanel.js';

type Platform = { key: string; name: string; url: string; scope: string };
type DiscussionDay = {
  source: string; day: string; version: string; state: 'complete' | 'partial' | 'live' | null;
  posts: number | null; replies: number | null; observed: string | null; checked: string; issue: string | null;
};
export interface OpinionSnapshot {
  platforms: Platform[];
  days: DiscussionDay[];
  backfill_days: number;
}
export interface PlatformHotDay {
  src: string; day: string; checks: number; hours: number; slots: number | null;
  topics: number | null; observations: number | null; score: number | null; best_rank: number | null;
}
export interface OpinionEvidence {
  day: string;
  discussion: Array<{
    source: string; issue: string | null;
    examples: { kind: 'post' | 'reply'; stamp: number; title: string; url: string }[];
  }>;
  ranked: Array<{ src: string; name: string; title: string; url: string; best_rank: number; hours: number }>;
}

type Point = { value: number; partial: boolean };
type Line = { label: string; values: Map<string, Point> };
const DAY_MS = 86_400_000;
const COLORS = ['#1e5fad', '#b65c11', '#207760'];
const HOT_LABELS: Record<string, string> = { 'baidu-top': '百度热搜', 'hn-top': 'Hacker News 热榜', 'bluesky-top': 'Bluesky 热榜' };

function el<K extends keyof HTMLElementTagNameMap>(tag: K, text?: string, className?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const fmt = (value: number | null | undefined): string => value == null ? '—'
  : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
const dayMs = (day: string): number => Date.parse(`${day}T00:00:00Z`);
const stamp = (time: string): string => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });

function sourceLink(url: string, text: string): HTMLElement {
  if (!url.startsWith('https://')) return el('span', text);
  const link = el('a', text);
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

export class RobotOpinionPanel {
  readonly element = el('section', undefined, 'robot-section robot-opinion');
  private readonly details = el('div', undefined, 'robot-opinion-details');
  private readonly evidence = el('div', undefined, 'robot-opinion-evidence');
  private readonly dateInput = el('input');
  private observers: ResizeObserver[] = [];
  private snapshot: RobotSnapshot | null = null;
  private selected = '';
  private evidenceDay = '';
  private request = 0;

  hide(): void {
    this.observers.forEach(observer => observer.disconnect());
    this.observers = [];
  }

  render(data: RobotSnapshot, range: number, setRange: (value: number) => void): void {
    this.snapshot = data;
    this.hide();
    const platforms = data.opinion?.platforms ?? [];
    const dates = [
      ...(data.opinion?.days ?? []).map(row => row.day),
      ...(data.hot_platforms ?? []).map(row => row.day),
      ...(data.series?.fixed ?? []).map(row => row.day),
    ];
    const last = dayMs(data.today);
    const first = range ? last - (range - 1) * DAY_MS : dates.reduce((old, day) => Math.min(old, dayMs(day)), last);
    const plotDates = Array.from({ length: Math.round((last - first) / DAY_MS) + 1 },
      (_, i) => new Date(first + DAY_MS * i).toISOString().slice(0, 10));
    if (!this.selected || this.selected > data.today) this.selected = plotDates[plotDates.length - 2] ?? data.today;
    this.dateInput.type = 'date';
    this.dateInput.max = data.today;
    this.dateInput.value = this.selected;
    this.dateInput.setAttribute('aria-label', '舆情日期（北京时间）');
    this.dateInput.onchange = () => { if (this.dateInput.value) this.select(this.dateInput.value); };
    const rangeControl = el('select');
    rangeControl.setAttribute('aria-label', '舆情曲线日期范围');
    for (const [value, label] of [[7, '7日'], [20, '20日'], [30, '30日'], [90, '90日'], [182, '半年'], [365, '一年'], [0, '全部']] as const) {
      const option = el('option', label);
      option.value = String(value);
      rangeControl.append(option);
    }
    rangeControl.value = String(range);
    rangeControl.onchange = () => setRange(Number(rangeControl.value));
    const controls = el('div', undefined, 'robot-controls');
    const inspect = el('button', '查看当日明细');
    inspect.type = 'button';
    inspect.onclick = () => this.revealDay();
    this.details.tabIndex = -1;
    controls.append(this.dateInput, rangeControl, inspect);
    const grid = el('div', undefined, 'robot-opinion-charts');
    const discussionLines = (key: 'posts' | 'replies') => platforms.map(platform => ({
      label: platform.name,
      values: new Map((data.opinion?.days ?? []).flatMap(row => {
        const value = row[key];
        return row.source === platform.key && value !== null
          ? [[row.day, {value, partial: row.state !== 'complete'}] as const] : [];
      })),
    }));
    const hotLines = (key: 'topics' | 'observations' | 'score' | 'share') => Object.entries(HOT_LABELS).map(([id, label]) => ({
      label,
      values: new Map((data.hot_platforms ?? []).flatMap(row => {
        const count = key === 'share' ? row.observations : row[key];
        let value = count;
        if (key === 'share') value = count !== null && row.slots ? 100 * count / row.slots : null;
        if (key === 'score' && count !== null && row.hours > 0) value = count / row.hours;
        return row.src === id && value !== null
          ? [[row.day, {value, partial: row.day === data.today || row.hours < 20}] as const] : [];
      })),
    }));
    const fixedNews = [{
      label: '固定新闻样本',
      values: new Map((data.series?.fixed ?? []).flatMap(row => row.share != null && row.state !== 'partial'
        ? [[row.day, {value: row.share, partial: row.state === 'live'}] as const] : [])),
    }];
    grid.append(
      this.chart('逐日公开主帖与提问', '条', plotDates, discussionLines('posts')),
      this.chart('逐日公开评论与回答', '条', plotDates, discussionLines('replies')),
      this.chart('逐日上榜话题数', '个', plotDates, hotLines('topics')),
      this.chart('逐日上榜观测次数', '次', plotDates, hotLines('observations')),
      this.chart('逐日排名热度（每观测小时）', '分／小时', plotDates, hotLines('score')),
      this.chart('逐日机器人占观测榜位比例', '%', plotDates, hotLines('share')),
      this.chart('逐日机器人新闻占比', '%', plotDates, fixedNews),
    );
    const info = el('p', '北京时间逐日统计。实心点为覆盖达标的样本，空心点为当天累计或覆盖不足。曲线断开表示该日缺数。');
    const scope = el('p', '公开讨论覆盖已接入的样本平台。百度、Hacker News、Bluesky 的榜单按实际观测小时统计。排名热度按 1 ÷ 名次加权，再除以已观测小时。');
    this.element.replaceChildren(el('h3', '全球机器人舆情'), scope, controls, info, grid, this.details, this.evidence);
    this.showDay();
    if (this.evidenceDay !== this.selected) void this.loadEvidence();
  }

  private select(day: string): void {
    this.selected = day;
    this.dateInput.value = day;
    this.showDay();
    if (this.evidenceDay !== day) void this.loadEvidence();
  }

  private revealDay(): void {
    this.details.scrollIntoView({ block: 'nearest' });
    this.details.focus({ preventScroll: true });
  }

  private showDay(): void {
    const data = this.snapshot!;
    const day = this.selected;
    const list = el('ul', undefined, 'robot-list');
    const news = data.series?.fixed?.find(row => row.day === day);
    list.append(el('li', news
      ? `固定新闻样本 · 机器人报道 ${fmt(news.effective)} / 全部报道 ${fmt(news.denominator)} · ${news.state === 'partial' ? '覆盖不足' : `${fmt(news.share)}%`}`
      : '固定新闻样本 · 当日暂无可核对数据'));
    for (const platform of data.opinion?.platforms ?? []) {
      const row = data.opinion?.days.find(item => item.day === day && item.source === platform.key);
      const recorded = row?.observed
        ? `主帖或提问 ${fmt(row.posts)} · 评论或回答 ${fmt(row.replies)} · ${row.state === 'complete' ? '该平台样本已读齐' : row.state === 'live' && day === data.today ? '当天累计' : '样本覆盖有限'}`
        : '当日暂无可核对数据';
      const li = el('li');
      li.append(sourceLink(platform.url, platform.name), el('small', `${recorded}${row?.issue ? ' · '+row.issue : ''}`),
        el('small', `${platform.scope}${row?.checked ? ' · 最近检查 ' + stamp(row.checked) : ''}`));
      list.append(li);
    }
    for (const [source, label] of Object.entries(HOT_LABELS)) {
      const row = data.hot_platforms?.find(item => item.day === day && item.src === source);
      const recorded = row?.hours
        ? `${fmt(row.topics)} 个上榜话题 · ${fmt(row.observations)} 次观测上榜 · 采集 ${row.hours} 小时段 / 24 · 共观察 ${fmt(row.slots)} 个榜位 · 最高 ${row.best_rank == null ? '—' : '第 ' + row.best_rank + ' 名'}`
        : row ? `缺数 · ${row.checks} 个检查时段没有完整快照` : '当日无历史榜单快照';
      list.append(el('li', `${label} · ${recorded}`));
    }
    this.details.replaceChildren(el('h4', `${day} 日度明细`), list);
  }

  private async loadEvidence(): Promise<void> {
    const day = this.selected;
    const request = ++this.request;
    this.evidenceDay = day;
    this.evidence.replaceChildren(el('p', '正在读取当日舆情出处…'));
    try {
      const data = await instantApi.robotOpinionEvidence(day);
      if (request !== this.request) return;
      const list = el('ul', undefined, 'robot-list');
      for (const row of data.ranked ?? []) {
        const li = el('li');
        li.append(sourceLink(row.url, row.title), el('small', `${HOT_LABELS[row.src] || row.name} · 最高第 ${row.best_rank} 名 · 观察 ${row.hours} 个小时段`));
        list.append(li);
      }
      for (const platform of data.discussion ?? []) {
        const label = this.snapshot?.opinion?.platforms.find(p => p.key === platform.source)?.name ?? platform.source;
        for (const item of platform.examples) {
          const li = el('li');
          li.append(sourceLink(item.url, item.title),
            el('small', `${label} · ${item.kind === 'reply' ? '评论或回答' : '主帖或提问'} · ${stamp(new Date(item.stamp * 1000).toISOString())}`));
          list.append(li);
        }
      }
      if (!list.childElementCount) {
        this.evidence.replaceChildren(el('p', '该日暂无可展示的舆情出处。'));
        return;
      }
      const details = el('details');
      details.append(el('summary', `查看当日出处（列出 ${list.childElementCount} 条）`), list);
      this.evidence.replaceChildren(details);
    } catch {
      if (request !== this.request) return;
      this.evidenceDay = '';
      const retry = el('button', '重试读取出处');
      retry.type = 'button';
      retry.onclick = () => void this.loadEvidence();
      this.evidence.replaceChildren(retry);
    }
  }

  private chart(title: string, unit: string, dates: string[], lines: Line[]): HTMLElement {
    const frame = el('div', undefined, 'robot-opinion-chart');
    frame.append(el('h4', title));
    const legend = el('div', undefined, 'robot-opinion-legend');
    lines.forEach((line, i) => legend.append(el('span', line.label, `robot-opinion-legend-${i}`)));
    frame.append(legend);
    const canvas = el('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', `${title}曲线，单位${unit}`);
    const values = lines.flatMap(line => [...line.values.values()].map(point => point.value));
    const selection = el('p', values.length ? `单位 ${unit} · 点击曲线查看当天明细` : '这段时间暂无可核对数据');
    frame.append(canvas, selection);
    const max = values.reduce((limit, value) => Math.max(limit, value), 0) || 1;
    const left = 36;
    const right = 14;
    const axisY = 104;
    const draw = () => {
      const width = canvas.clientWidth;
      const context = canvas.getContext('2d');
      if (!context || width <= 70) return;
      const pixel = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = width * pixel;
      canvas.height = 128 * pixel;
      context.setTransform(pixel, 0, 0, pixel, 0, 0);
      context.font = '11px system-ui';
      context.fillStyle = '#576a7d';
      const x = (index: number) => left + (width - left - right) * (dates.length < 2 ? 0.5 : index / (dates.length - 1));
      const y = (value: number) => axisY - 89 * value / max;
      for (const value of [0, max / 2, max]) {
        context.strokeStyle = '#d9e3eb';
        context.beginPath();
        context.moveTo(left, y(value));
        context.lineTo(width - right, y(value));
        context.stroke();
        context.fillText(fmt(value), 2, y(value) + 4, left - 4);
      }
      context.fillText(dates[0]?.slice(5) || '', left, 123);
      context.textAlign = 'right';
      context.fillText(dates[dates.length - 1]?.slice(5) || '', width - right, 123);
      context.textAlign = 'left';
      lines.forEach((line, i) => {
        const color = COLORS[i % COLORS.length] || '#1e5fad';
        context.strokeStyle = color;
        context.fillStyle = color;
        let lastPoint: { x: number; y: number; partial: boolean } | null = null;
        dates.forEach((day, index) => {
          const point = line.values.get(day);
          if (!point) {
            lastPoint = null;
            return;
          }
          const next = { x: x(index), y: y(point.value), partial: point.partial };
          if (lastPoint && !lastPoint.partial && !next.partial) {
            context.beginPath();
            context.moveTo(lastPoint.x, lastPoint.y);
            context.lineTo(next.x, next.y);
            context.stroke();
          }
          context.beginPath();
          context.arc(next.x, next.y, next.partial ? 3.4 : 2.3, 0, 2 * Math.PI);
          if (next.partial) context.stroke();
          else context.fill();
          lastPoint = next;
        });
      });
    };
    if (values.length) {
      const pick = (event: MouseEvent) => {
        const mouse = event.clientX - canvas.getBoundingClientRect().left - left;
        const index = Math.round(mouse / Math.max(1, canvas.clientWidth - left - right) * (dates.length - 1));
        return dates[Math.max(0, Math.min(index, dates.length - 1))] || this.selected;
      };
      canvas.onpointermove = (event) => {
        const day = pick(event);
        selection.textContent = `${day} · ${lines.map(line => `${line.label} ${fmt(line.values.get(day)?.value)}`).join(' / ')}`;
      };
      canvas.onclick = (event) => {
        this.select(pick(event));
        this.revealDay();
      };
    }
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    this.observers.push(observer);
    return frame;
  }
}
