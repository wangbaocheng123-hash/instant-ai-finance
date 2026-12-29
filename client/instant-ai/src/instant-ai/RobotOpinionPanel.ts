import { instantApi } from './api.js';
import type { RobotSnapshot } from './RobotPanel.js';
import { robotSourceLabel } from './robotSourceLabel.js';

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
type SnapshotKind = 'hotlist' | 'popular-list' | 'trending-search';
export interface SnapshotSource {
  key: string; name: string; label: string; url: string; composite?: boolean; composite_from?: string|null; kind: SnapshotKind; scope: string; region: string;
  state: string | null; error: string | null; checked: string | null; last_ok: string | null;
}
export interface RestrictedPlatform { key: string; name: string; url: string; reason: string }
export interface YoutubeSnapshot {
  state: 'needs_key' | 'busy' | 'ok' | 'partial' | 'error'; checked: string | null; message: string | null;
  channels: Array<{id: string; name: string; url: string; available?: boolean; videos: Array<{
    title: string; url: string; published: string; viewCount: string | null; likeCount: string | null; commentCount: string | null;
  }> }>;
}
export interface PlatformHotDay {
  samples?: number|null; last_sample?: string|null;
  src: string; kind: SnapshotKind; day: string; checks: number; hours: number; slots: number | null;
  topics: number | null; observations: number | null; score: number | null; best_rank: number | null;
}
export interface OpinionEvidence {
  post_counts?: Array<{ name: string; total: number }>;
  posts?: Array<{ name: string; url: string; title: string; published: string }>;
  references?: Array<{ name: string; url: string; citing_url: string; citing_title: string }>;
  bloggers?: { online:boolean; total:number; items:Array<{kind:string;title:string;excerpt:string;url:string;at:number;author:string}> } | null;
  day: string;
  discussion: Array<{
    source: string; issue: string | null;
    examples: { kind: 'post' | 'reply'; stamp: number; title: string; url: string }[];
  }>;
  ranked: Array<{ peak_heat?: number|null; src: string; name: string; title: string; url: string; kind: SnapshotKind; best_rank: number | null; hours: number }>;
}

type Point = { value: number; partial: boolean };
type Line = { label: string; values: Map<string, Point> };
const COLORS = ['#1e5fad', '#b65c11', '#207760', '#9b3d68', '#5751a3', '#3d6479'];
const KINDS: Record<SnapshotKind, string> = {
  hotlist: '顺序热榜', 'popular-list': '公开热门列表', 'trending-search': '搜索趋势',
};
const STATES: Record<string, string> = { ok: '可读', error: '读取异常', stale: '更新延迟', pending: '待采集' };

function el<K extends keyof HTMLElementTagNameMap>(tag: K, text?: string, className?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const fmt = (value: number | null | undefined): string => value == null ? '—'
  : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
const stamp = (time: string): string => new Date(time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });

function sourceLink(url: string, text: string): HTMLElement {
  if (!url.startsWith('https://')) return el('span', text);
  const link = el('a', text);
  link.href = url;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

// The trend view shares the overview's snapshot, date axis and evidence request.
export class RobotOpinionPanel {
  readonly element = el('div', undefined, 'robot-opinion');
  private observers: ResizeObserver[] = [];
  private snapshot: RobotSnapshot | null = null;
  private readonly filter = new Map<SnapshotKind, string>();
  private metric = 0;
  private youtube: YoutubeSnapshot | null = null;
  private youtubeBusy = false;
  private youtubeError = false;
  private readonly youtubeSection = el('div', undefined, 'robot-opinion-youtube');

  hide(): void {
    this.observers.forEach(observer => observer.disconnect());
    this.observers = [];
  }

  render(data: RobotSnapshot, plotDates: string[], onPick: (day: string, tab: number) => void): void {
    this.snapshot = data;
    this.hide();
    const platforms = data.opinion?.platforms ?? [];
    const discussionLines = (key: 'posts' | 'replies') => platforms.map(platform => ({
      label: robotSourceLabel(platform.key, platform.name),
      values: new Map((data.opinion?.days ?? []).flatMap(row => {
        const value = row[key];
        return row.source === platform.key && value !== null
          ? [[row.day, {value, partial: row.state !== 'complete'}] as const] : [];
      })),
    }));
    const snapshotLines = (kind: SnapshotKind, key: 'topics' | 'observations' | 'score' | 'share') =>
      (data.platform_sources ?? []).filter(source => source.kind === kind &&
        (!this.filter.get(kind) || this.filter.get(kind) === source.key)).map(source => ({
      label: robotSourceLabel(source.key, source.label),
      values: new Map((data.hot_platforms ?? []).flatMap(row => {
        const count = key === 'share' ? row.observations : row[key];
        let value = count;
        if (key === 'share') value = count !== null && row.slots ? 100 * count / row.slots : null;
        if (key === 'score' && count !== null && row.hours > 0) value = count / row.hours;
        return row.src === source.key && value !== null
          ? [[row.day, {value, partial: row.day === data.today || row.hours < 20}] as const] : [];
      })),
    }));
    const fixedNews = () => [{
      label: '固定新闻样本',
      values: new Map((data.series?.fixed ?? []).flatMap(row => row.share != null && row.state !== 'partial'
        ? [[row.day, {value: row.share, partial: row.state === 'live'}] as const] : [])),
    }];
    const metrics: Array<[string, string, number, () => Line[], SnapshotKind?]> = [
      ['逐日上榜话题数', '个', 0, () => snapshotLines('hotlist','topics'), 'hotlist'],
      ['逐日上榜观测次数', '次', 0, () => snapshotLines('hotlist','observations'), 'hotlist'],
      ['逐日排名热度（每观测小时）', '分／小时', 0, () => snapshotLines('hotlist','score'), 'hotlist'],
      ['逐日机器人占观测榜位比例', '%', 0, () => snapshotLines('hotlist','share'), 'hotlist'],
      ['逐日机器人热门条目数', '个', 4, () => snapshotLines('popular-list','topics'), 'popular-list'],
      ['逐日机器人热门条目占比', '%', 4, () => snapshotLines('popular-list','share'), 'popular-list'],
      ['逐日机器人热门搜索词数', '个', 4, () => snapshotLines('trending-search','topics'), 'trending-search'],
      ['逐日机器人热门搜索词占比', '%', 4, () => snapshotLines('trending-search','share'), 'trending-search'],
      ['逐日公开主帖与提问', '条', 2, () => discussionLines('posts')],
      ['逐日公开评论与回答', '条', 2, () => discussionLines('replies')],
      ['逐日机器人新闻占比', '%', 1, fixedNews],
    ];
    const controls = el('div', undefined, 'robot-controls');
    const metric = el('select');
    metric.setAttribute('aria-label', '平台趋势指标');
    metrics.forEach(([label], index) => metric.add(new Option(label, String(index))));
    metric.selectedIndex = this.metric;
    metric.onchange = () => {
      this.metric = metric.selectedIndex;
      this.render(data, plotDates, onPick);
      this.element.querySelector('select')?.focus({preventScroll: true});
    };
    controls.append(metric);
    const [name, unit, tab, lines, kind] = metrics[this.metric]!;
    if (kind) {
      const filter = el('select');
      filter.setAttribute('aria-label', '平台趋势来源');
      filter.add(new Option('全部来源', ''));
      for (const source of data.platform_sources ?? []) {
        if (source.kind === kind) filter.add(new Option(robotSourceLabel(source.key, source.label), source.key));
      }
      filter.value = this.filter.get(kind) ?? '';
      if (filter.selectedIndex < 0) {
        this.filter.delete(kind);
        filter.selectedIndex = 0;
      }
      filter.onchange = () => {
        this.filter.set(kind, filter.value);
        this.render(data, plotDates, onPick);
        this.element.querySelector<HTMLSelectElement>('[aria-label="平台趋势来源"]')?.focus({preventScroll: true});
      };
      controls.append(filter);
    }
    const info = el('p', '沿用主图日期范围。空心点为当天累计或覆盖不足，断线表示缺数。' +
      (kind === 'hotlist' ? '榜位占比为命中数除以实际观测榜位。排名热度按名次倒数加权，同一小时内先取平均，再按成功小时平均。' : ''));
    this.renderYoutube();
    this.element.replaceChildren(controls, this.chart(name, unit, plotDates, lines(), day => onPick(day, tab)),
      info, this.coverage(data), this.youtubeSection);
  }

  private coverage(data: RobotSnapshot): HTMLElement {
    const panel = el('details', undefined, 'robot-opinion-coverage');
    const sources = data.platform_sources ?? [];
    panel.append(el('summary', `查看获取渠道与统计口径（${sources.length} 个快照源）`));
    const list = el('ul', undefined, 'robot-list');
    for (const source of sources) {
      const row = el('li');
      row.append(sourceLink(source.url, robotSourceLabel(source.key, source.name)),
        el('small', `${KINDS[source.kind]} · ${source.scope.replace('Trending now', '当前热门').replace('RSS', '订阅')} · ${STATES[source.state || 'pending']}`),
        el('small', `${source.error ? source.error + ' · ' : ''}最近成功 ${source.last_ok ? stamp(source.last_ok) : '—'}`));
      list.append(row);
    }
    for (const platform of data.opinion?.platforms ?? []) {
      const row = el('li');
      row.append(sourceLink(platform.url, robotSourceLabel(platform.key, platform.name)), el('small', platform.scope));
      list.append(row);
    }
    for (const platform of data.restricted_platforms ?? []) {
      const row = el('li');
      row.append(sourceLink(platform.url, platform.name), el('small', platform.reason));
      list.append(row);
    }
    panel.append(list);
    return panel;
  }

  private renderYoutube(): void {
    const stream = this.youtube;
    const available = this.snapshot?.youtube_configured;
    const action = el('button', '读取 YouTube 官方频道');
    action.type = 'button';
    action.disabled = this.youtubeBusy;
    action.onclick = () => void this.loadYoutube();
    const message = this.youtubeBusy ? '正在读取 YouTube 官方 API…' :
      this.youtubeError ? '暂时无法读取频道，请稍后重试。' :
      stream?.message || (stream?.checked ? `最近读取 ${stamp(stream.checked)}` :
        available ? '可读取波士顿动力和宇树科技的最新公开视频。' : '等待配置 YouTube Data API 服务端凭据。');
    this.youtubeSection.replaceChildren(el('h4', 'YouTube 官方机器人频道'),
      el('p', '展示指定频道的公开视频、发布时间及官方返回的单条视频数据。'), action, el('p', message));
    for (const channel of stream?.channels ?? []) {
      const block = el('div');
      block.append(sourceLink(channel.url, channel.name));
      const list = el('ul', undefined, 'robot-list');
      for (const video of channel.videos) {
        const li = el('li');
        li.append(sourceLink(video.url, video.title), el('small', `北京时间 ${stamp(video.published)} · 播放 ${video.viewCount ?? '—'} · 点赞 ${video.likeCount ?? '—'} · 评论 ${video.commentCount ?? '—'}`));
        list.append(li);
      }
      block.append(list);
      this.youtubeSection.append(block);
    }
  }

  private async loadYoutube(): Promise<void> {
    if (this.youtubeBusy) return;
    this.youtubeBusy = true;
    this.youtubeError = false;
    this.renderYoutube();
    try {
      this.youtube = await instantApi.robotYoutube();
    } catch {
      this.youtubeError = true;
    } finally {
      this.youtubeBusy = false;
      this.renderYoutube();
    }
  }

  private chart(title: string, unit: string, dates: string[], lines: Line[], onPick: (day: string) => void): HTMLElement {
    const frame = el('div', undefined, 'robot-opinion-chart');
    frame.append(el('h4', title));
    const legend = el('div', undefined, 'robot-opinion-legend');
    lines.forEach((line, i) => {
      const entry = el('span', line.label);
      entry.style.setProperty('--robot-line', COLORS[i % COLORS.length]!);
      legend.append(entry);
    });
    frame.append(legend);
    const canvas = el('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', `${title.endsWith('曲线') ? title : title + '曲线'}，单位${unit}`);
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
        return dates[Math.max(0, Math.min(index, dates.length - 1))] || dates[0]!;
      };
      canvas.onpointermove = (event) => {
        const day = pick(event);
        selection.textContent = `${day} · ${lines.map(line => `${line.label} ${fmt(line.values.get(day)?.value)}`).join(' / ')}`;
      };
      canvas.onclick = (event) => onPick(pick(event));
    }
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    this.observers.push(observer);
    return frame;
  }
}
