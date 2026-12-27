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
const DAY_MS = 86_400_000;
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
  onEvidence?: (data:OpinionEvidence)=>void;
  private evidenceDay = '';
  private request = 0;
  private readonly filter = new Map<SnapshotKind, string>();
  private range = 30;
  private setRange: ((value: number) => void) | null = null;
  private onDay?: (day: string) => void;
  private youtube: YoutubeSnapshot | null = null;
  private youtubeBusy = false;
  private youtubeError = false;
  private readonly youtubeSection = el('div', undefined, 'robot-opinion-youtube');

  hide(): void {
    this.observers.forEach(observer => observer.disconnect());
    this.observers = [];
  }

  render(data: RobotSnapshot, range: number, setRange: (value: number) => void, onDay = this.onDay, selectedDay = this.selected): void {
    this.selected = selectedDay;
    this.snapshot = data;
    this.range = range;
    this.setRange = setRange;
    this.onDay = onDay;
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
    if (!this.selected || this.selected > data.today) {
      const todayObserved = data.hot_platforms?.some(row => row.day === data.today && row.hours > 0);
      this.selected = todayObserved ? data.today : plotDates[plotDates.length - 2] ?? data.today;
    }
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
    const fixedNews = [{
      label: '固定新闻样本',
      values: new Map((data.series?.fixed ?? []).flatMap(row => row.share != null && row.state !== 'partial'
        ? [[row.day, {value: row.share, partial: row.state === 'live'}] as const] : [])),
    }];
    grid.append(
      this.chart('逐日公开主帖与提问', '条', plotDates, discussionLines('posts')),
      this.chart('逐日公开评论与回答', '条', plotDates, discussionLines('replies')),
      this.chart('逐日机器人新闻占比', '%', plotDates, fixedNews),
    );
    const ordered = this.snapshotGroup('平台热榜', 'hotlist',
      '机器人榜位占比用匹配条目数除以实际读到的榜位。排名热度按 1 ÷ 名次加权，同一小时内多期先取平均，再按成功小时平均。',
      this.chart('逐日上榜话题数', '个', plotDates, snapshotLines('hotlist', 'topics')),
      this.chart('逐日上榜观测次数', '次', plotDates, snapshotLines('hotlist', 'observations')),
      this.chart('逐日排名热度（每观测小时）', '分／小时', plotDates, snapshotLines('hotlist', 'score')),
      this.chart('逐日机器人占观测榜位比例', '%', plotDates, snapshotLines('hotlist', 'share')));
    const popular = this.snapshotGroup('技术社区与开源热门列表', 'popular-list',
      '按可观测的热门帖和热门仓库统计，保留各来源独立口径。',
      this.chart('逐日机器人热门条目数', '个', plotDates, snapshotLines('popular-list', 'topics')),
      this.chart('逐日机器人热门条目占比', '%', plotDates, snapshotLines('popular-list', 'share')));
    const search = this.snapshotGroup('谷歌地区热门搜索', 'trending-search',
      '统计各地区公开热门搜索词中与机器人有关的条目，按观察日归档。',
      this.chart('逐日机器人热门搜索词数', '个', plotDates, snapshotLines('trending-search', 'topics')),
      this.chart('逐日机器人热门搜索词占比', '%', plotDates, snapshotLines('trending-search', 'share')));
    const info = el('p', '北京时间逐日统计。实心点为覆盖达标的样本，空心点为当天累计或覆盖不足。曲线断开表示该日缺数。');
    this.renderYoutube();
    const shortcuts = el('div', undefined, 'robot-controls');
    for (const [label, destination] of [['平台热榜', ordered], ['社区热门', popular], ['地区搜索', search], ['YouTube', this.youtubeSection]] as const) {
      const button = el('button', label);
      button.type = 'button';
      destination.tabIndex = -1;
      button.onclick = () => {
        destination.scrollIntoView({ block: 'start' });
        destination.focus({ preventScroll: true });
      };
      shortcuts.append(button);
    }
    this.element.replaceChildren(el('h3', '分渠道舆情与出处'), controls, shortcuts, this.coverage(data), info,
      ordered, popular, search, grid, this.youtubeSection, this.details, this.evidence);
    this.showDay();
    void this.loadEvidence();
  }

  setDay(day: string): void {
    if (this.snapshot && this.selected !== day) this.select(day, false);
  }

  private snapshotGroup(title: string, kind: SnapshotKind, note: string, ...charts: HTMLElement[]): HTMLElement {
    const group = el('section', undefined, 'robot-opinion-group');
    const filter = el('select');
    filter.setAttribute('aria-label', `${title}来源筛选`);
    const all = el('option', '全部来源');
    all.value = '';
    filter.append(all);
    for (const source of this.snapshot?.platform_sources?.filter(item => item.kind === kind) ?? []) {
      const option = el('option', robotSourceLabel(source.key, source.label));
      option.value = source.key;
      filter.append(option);
    }
    filter.value = this.filter.get(kind) || '';
    filter.onchange = () => {
      this.filter.set(kind, filter.value);
      this.render(this.snapshot!, this.range, this.setRange!);
      this.element.querySelector<HTMLSelectElement>(`[aria-label="${title}来源筛选"]`)?.focus({ preventScroll: true });
    };
    const heading = el('div', undefined, 'robot-opinion-group-heading');
    heading.append(el('h4', title), filter);
    const grid = el('div', undefined, 'robot-opinion-charts');
    grid.append(...charts);
    group.append(heading, el('p', note), grid);
    return group;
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

  private select(day: string, notify = true): void {
    this.selected = day;
    this.dateInput.value = day;
    this.showDay();
    if (this.evidenceDay !== day) void this.loadEvidence();
    if (notify) this.onDay?.(day);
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
      li.append(sourceLink(platform.url, robotSourceLabel(platform.key, platform.name)), el('small', `${recorded}${row?.issue ? ' · '+row.issue : ''}`),
        el('small', `${platform.scope}${row?.checked ? ' · 最近检查 ' + stamp(row.checked) : ''}`));
      list.append(li);
    }
    for (const source of data.platform_sources ?? []) {
      const row = data.hot_platforms?.find(item => item.day === day && item.src === source.key);
      const rank = source.kind === 'hotlist';
      const suffix = rank && row?.best_rank ? ` · 最高第 ${row.best_rank} 名` : '';
      const recorded = row?.hours
        ? `${fmt(row.topics)} 个相关项 · ${fmt(row.observations)} 次匹配 / ${fmt(row.slots)} 个观测位置 · 采集 ${row.hours} 小时段 / 24${suffix}`
        : row ? `缺数 · ${row.checks} 个检查时段没有完整快照` : '当日无历史快照';
      list.append(el('li', `${robotSourceLabel(source.key, source.label)} · ${recorded}`));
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
      this.onEvidence?.(data);
      const list = el('ul', undefined, 'robot-list');
      for (const item of data.references ?? []) {
        const li = el('li');
        li.append(sourceLink(item.url, item.name + ' · 被引用的作品链接'),
          el('small', '按引用日期列出，原帖内容和发布时间待核实'),
          sourceLink(item.citing_url, '引用出处 · ' + item.citing_title));
        list.append(li);
      }
      for (const row of data.ranked ?? []) {
        const li = el('li');
        li.append(sourceLink(row.url, row.title), el('small', `${robotSourceLabel(row.src, row.name)}${row.best_rank == null ? '' : ' · 最高第 ' + row.best_rank + ' 名'} · 观察 ${row.hours} 个小时段`));
        list.append(li);
      }
      for (const platform of data.discussion ?? []) {
        const name = this.snapshot?.opinion?.platforms.find(p => p.key === platform.source)?.name;
        const label = robotSourceLabel(platform.source, name ?? '公开讨论平台');
        for (const item of platform.examples) {
          const li = el('li');
          li.append(sourceLink(item.url, item.title),
            el('small', `${label} · ${item.kind === 'reply' ? '评论或回答' : '主帖或提问'} · ${stamp(new Date(item.stamp * 1000).toISOString())}`));
          list.append(li);
        }
      }
      for (const item of data.posts ?? []) {
        const li = el('li');
        li.append(sourceLink(item.url, item.title),
          el('small', item.name + ' · ' + stamp(item.published)));
        list.append(li);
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

  private chart(title: string, unit: string, dates: string[], lines: Line[], onPick?: (day: string) => void): HTMLElement {
    const frame = el('div', undefined, 'robot-opinion-chart');
    frame.append(el('h4', title));
    const legend = el('div', undefined, 'robot-opinion-legend');
    lines.forEach((line, i) => legend.append(el('span', line.label, `robot-opinion-legend-${i}`)));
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
        return dates[Math.max(0, Math.min(index, dates.length - 1))] || this.selected;
      };
      canvas.onpointermove = (event) => {
        const day = pick(event);
        selection.textContent = `${day} · ${lines.map(line => `${line.label} ${fmt(line.values.get(day)?.value)}`).join(' / ')}`;
      };
      canvas.onclick = (event) => {
        const day = pick(event);
        if (onPick) onPick(day);
        else {
          this.select(day);
          this.revealDay();
        }
      };
    }
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    this.observers.push(observer);
    return frame;
  }
}
