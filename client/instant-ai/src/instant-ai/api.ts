import type { OpinionEvidence, YoutubeSnapshot } from "./RobotOpinionPanel.js";
import type { RobotGptSnapshot } from "./RobotGptPanel.js";
import type { RobotEvidencePage, RobotEvidenceScope, RobotRules, RobotSnapshot } from "./RobotPanel.js";
import type {
  AppStatus, AuthLoginResult, AuthStatus, BloggerCreatorsResponse, BloggerCreatorWorksResponse,
  BloggerLibraryStatus, BloggerWorkDetail, FinanceItem, FinanceItemDetail, ModelMrChatConfig, ModelMrChatResult,
  ModelMrStatus, ModelMrThoughtCategory, ModelMrTranscriptionResult, ModelMrWorkDetail, ModelMrLearningState, ModelMrWorksPage,
  ReaderTranslationResult, SourceStatus,
  TranslationBatchResult, TranslationStatus,
  WatchEventsResponse,
  WebPushStatus,
} from './types';

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly retryAfterMs = 0) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.method === 'POST') {
    headers.set('Content-Type', 'application/json');
    headers.set('X-Instant-AI', '1');
  }
  const libraryRead = !init.method && /^\/api\/(model-mr|blogger-library)\//.test(path);
  const controller = libraryRead ? new AbortController() : null;
  const timeout = controller ? window.setTimeout(() => controller.abort(), 12_000) : null;
  try {
    let response: Response;
    try {
      response = await fetch(path, { ...init, headers, cache: 'no-store', signal: controller?.signal ?? init.signal });
    } catch (error) {
      if (libraryRead) throw new ApiError('网络请求暂时失败', 0);
      throw error;
    }
    if (!response.ok) {
      if (response.status === 401 && !path.startsWith('/api/auth/')) {
        window.dispatchEvent(new CustomEvent('instant-ai-auth-required'));
      }
      const retry = Number(response.headers.get('Retry-After'));
      const retryAfterMs = Number.isFinite(retry) && retry > 0 ? Math.min(retry, 30) * 1000 : 0;
      const payload = await response.json().catch(() => ({})) as { error?: string };
      throw new ApiError(payload.error || `资讯接口请求失败 (${response.status})`, response.status, retryAfterMs);
    }
    try {
      return await response.json() as T;
    } catch (error) {
      if (controller?.signal.aborted || (libraryRead && error instanceof TypeError)) {
        throw new ApiError('网络请求暂时失败', 0);
      }
      throw error;
    }
  } finally {
    if (timeout !== null) window.clearTimeout(timeout);
  }
}

export const instantApi = {
  topics: <T>(body: object, signal?: AbortSignal) => request<T>('/api/topics', {
    method: 'POST', body: JSON.stringify(body), signal,
  }),
  robotSnapshot: (days: number) => request<RobotSnapshot>(`/api/robots?days=${days}`),
  robotYoutube: () => request<YoutubeSnapshot>('/api/robots/youtube', { signal: AbortSignal.timeout(32_000) }),
  robotOpinionEvidence: (day: string) => request<OpinionEvidence>(`/api/robots/opinion/evidence?day=${encodeURIComponent(day)}`),
  robotEvidence: (day: string, offset: number, cohort?: RobotEvidenceScope) => {
    const query = new URLSearchParams({ day, offset: String(offset) });
    if (cohort) query.set('cohort', cohort);
    return request<RobotEvidencePage>(`/api/robots/evidence?${query}`);
  },
  robotGpt: (days: number, day?: string, revision?: number) => {
    const query = new URLSearchParams({ days: String(days) });
    if (day) query.set('day', day);
    if (revision) query.set('revision', String(revision));
    return request<RobotGptSnapshot>(`/api/robots/gpt?${query}`, { signal: AbortSignal.timeout(15_000) });
  },
  queueRobotGpt: (day: string) => request<{ day: string; state: string }>('/api/robots/gpt', {
    method: 'POST', body: JSON.stringify({ action: 'queue', day }), signal: AbortSignal.timeout(15_000),
  }),
  saveRobotRules: (rules: RobotRules) => request<{version: number; effective: string}>('/api/robots/rules', {
    method: 'POST', body: JSON.stringify(rules),
  }),
  authStatus: () => request<AuthStatus>('/api/auth/status'),
  login: (username: string, password: string) => request<AuthLoginResult>('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  }),
  logout: () => request<{ ok: boolean }>('/api/auth/logout', {
    method: 'POST',
    body: JSON.stringify({}),
  }),
  bloggerLibraryStatus: () => request<BloggerLibraryStatus>('/api/blogger-library/status'),
  bloggerCreators: () => request<BloggerCreatorsResponse>('/api/blogger-library/creators'),
  bloggerCreatorWorks: (creatorId: string) => request<BloggerCreatorWorksResponse>(
    `/api/blogger-library/creators/${encodeURIComponent(creatorId)}/works`,
  ),
  bloggerWork: (workKey: string) => request<BloggerWorkDetail>(
    `/api/blogger-library/works/${encodeURIComponent(workKey)}`,
  ),
  bloggerLearning: (creatorId: string) => request<ModelMrLearningState<string>>(
    `/api/blogger-library/creators/${encodeURIComponent(creatorId)}/learning`,
  ),
  saveBloggerLearned: (creatorId: string, workKey: string, learned: boolean, revision: number) =>
    request<ModelMrLearningState<string>>(
      `/api/blogger-library/creators/${encodeURIComponent(creatorId)}/works/${encodeURIComponent(workKey)}/learned`,
      { method: 'POST', body: JSON.stringify({ learned, expected_revision: revision }) },
    ),
  saveBloggerTitle: (workKey: string, title: string) => request<{ ok: boolean; title: string; saved: boolean; mode: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/title`, {
    method: 'POST',
    body: JSON.stringify({ title }),
  }),
  saveBloggerVideoText: (workKey: string, text: string) => request<{ ok: boolean; text: string; saved: boolean; mode: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/video-text`, {
    method: 'POST',
    body: JSON.stringify({ text }),
  }),
  transcribeBloggerWork: (workKey: string, engine: 'video' | 'doubao') => request<ModelMrTranscriptionResult>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/${engine === 'doubao' ? 'doubao-transcribe' : 'transcribe'}`, {
    method: 'POST',
    body: JSON.stringify({}),
  }),
  startBloggerTranscription: (workKey: string) => request<{ state: string; message: string; job_id?: number; text?: string; engine?: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/doubao-transcribe`, {
    method: 'POST', body: JSON.stringify({ confirm_billing: true }),
  }),
  bloggerProcessing: () => request<import('./types').BloggerProcessing>('/api/blogger-library/processing'),
  setBloggerProcessing: (enabled: boolean, creatorId?: string) => request<import('./types').BloggerProcessing>('/api/blogger-library/processing', {
    method: 'POST', body: JSON.stringify({ enabled, creator_id: creatorId, confirm_billing: true }),
  }),
  retryBloggerProcessing: (id: number) => request<{ message: string }>('/api/blogger-library/processing/retry', {
    method: 'POST', body: JSON.stringify({ job_id: id, confirm_billing: true }),
  }),
  processBloggerWork: (workKey: string) => request<{ job_id?: number; state: string; message: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/process`, {
    method: 'POST', body: JSON.stringify({ confirm_billing: true }),
  }),
  extractBloggerKeywords: (workKey: string, revision: string) => request<{ message: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/extract-keywords`, {
    method: 'POST', body: JSON.stringify({ expected_revision: revision, confirm_billing: true }),
  }),
  saveBloggerKeywords: (workKey: string, categories: Record<string, string[]>, keywords: string[], revision: string) =>
    request<{ keyword_info: import('./types').ModelMrKeywordInfo; keywords: string[]; keyword_revision: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/keywords`, {
      method: 'POST', body: JSON.stringify({ categories, keywords, expected_revision: revision }),
    }),
  saveBloggerInterpretation: (workKey: string, text: string) => request<{ ok: boolean; text: string; saved: boolean; mode: string }>(`/api/blogger-library/works/${encodeURIComponent(workKey)}/interpretation`, {
    method: 'POST', body: JSON.stringify({ text }),
  }),
  modelMrStatus: () => request<ModelMrStatus>('/api/model-mr/status'),
  modelMrWorks: (limit = 24, offset = 0, aroundId?: number, relativeOffset?: number) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (aroundId !== undefined) params.set('around_id', String(aroundId));
    if (relativeOffset !== undefined) params.set('relative_offset', String(relativeOffset));
    return request<ModelMrWorksPage>(`/api/model-mr/works?${params}`);
  },
  modelMrLearning: () => request<ModelMrLearningState>('/api/model-mr/learning'),
  saveModelMrLearned: (id: number, learned: boolean, revision: number) => request<ModelMrLearningState>(`/api/model-mr/works/${id}/learned`, {
    method: 'POST', body: JSON.stringify({ learned, expected_revision: revision }),
  }),
  modelMrWork: (id: number) => request<ModelMrWorkDetail>(`/api/model-mr/works/${id}`),
  modelMrProcessing: () => request<import('./types').ModelMrProcessing>('/api/model-mr/processing'),
  setModelMrProcessing: (enabled: boolean) => request<import('./types').ModelMrProcessing>('/api/model-mr/processing', {
    method: 'POST', body: JSON.stringify({ enabled, confirm_billing: true }),
  }),
  retryModelMrProcessing: (id: number) => request<{ message: string }>('/api/model-mr/processing/retry', {
    method: 'POST', body: JSON.stringify({ job_id: id, confirm_billing: true }),
  }),
  extractModelMrKeywords: (id: number, revision: string) => request<{ message: string }>(`/api/model-mr/works/${id}/extract-keywords`, {
    method: 'POST', body: JSON.stringify({ expected_revision: revision, confirm_billing: true }),
  }),
  saveModelMrTitle: (id: number, title: string) => request<{ ok: boolean; title: string; title_source: 'manual'; saved: boolean; mode: string }>(`/api/model-mr/works/${id}/title`, {
    method: 'POST',
    body: JSON.stringify({ title }),
  }),
  saveModelMrVideoText: (id: number, text: string) => request<{ ok: boolean; text: string; saved: boolean; mode: string }>(`/api/model-mr/works/${id}/video-text`, {
    method: 'POST',
    body: JSON.stringify({ text }),
  }),
  transcribeModelMrWork: (id: number, engine: 'video' | 'doubao') => request<ModelMrTranscriptionResult>(`/api/model-mr/works/${id}/${engine === 'doubao' ? 'doubao-transcribe' : 'transcribe'}`, {
    method: 'POST',
    body: JSON.stringify({}),
  }),
  modelMrThoughts: () => request<{ categories: ModelMrThoughtCategory[]; count: number; purpose: string }>('/api/model-mr/thoughts'),
  modelMrThoughtWorks: (id: number, limit = 24, offset = 0, query = '') => request<import('./types').ModelMrThoughtWorks>(
    `/api/model-mr/thoughts/${id}/works?${new URLSearchParams({ limit: String(limit), offset: String(offset), q: query })}`),
  saveModelMrKeywords: (id: number, categories: Record<string, string[]>, keywords: string[], revision: string) =>
    request<{ keyword_info: import('./types').ModelMrKeywordInfo; keywords: string[]; keyword_revision: string }>(`/api/model-mr/works/${id}/keywords`, {
      method: 'POST', body: JSON.stringify({ categories, keywords, expected_revision: revision }),
    }),
  modelMrChatConfig: () => request<ModelMrChatConfig>('/api/model-mr/chat/config'),
  modelMrChat: (messages: Array<{ role: 'user' | 'assistant'; content: string }>, model: string) => request<ModelMrChatResult>('/api/model-mr/chat', {
    method: 'POST',
    body: JSON.stringify({ messages, model }),
  }),
  status: () => request<AppStatus>('/api/status'),
  pushStatus: () => request<WebPushStatus>('/api/push/status'),
  subscribePush: (subscription: PushSubscriptionJSON) => request<{ ok: boolean; test_sent: boolean; message: string }>('/api/push/subscribe', {
    method: 'POST',
    body: JSON.stringify(subscription),
  }),
  unsubscribePush: (endpoint: string) => request<{ ok: boolean }>('/api/push/unsubscribe', {
    method: 'POST',
    body: JSON.stringify({ endpoint }),
  }),
  items: (topic = '', query = '', limit = 40) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (topic) params.set('topic', topic);
    if (query) params.set('q', query);
    return request<FinanceItem[]>(`/api/items?${params.toString()}`);
  },
  hot: (limit = 40) => request<FinanceItem[]>(`/api/hot?limit=${limit}`),
  watchEvents: () => request<WatchEventsResponse>('/api/watch-events'),
  translateWatchTitle: (kind: string, key: string, title: string) => request<TranslationBatchResult>('/api/watch-events/translate', {
    method: 'POST', body: JSON.stringify({ kind, key, expected_title: title, visible_only: true }),
  }),
  item: (id: number) => request<FinanceItemDetail>(`/api/items/${id}`),
  sources: () => request<SourceStatus[]>('/api/sources'),
  translationStatus: () => request<TranslationStatus>('/api/translation/status'),
  translate: (itemIds: number[], maxNew = 12) => request<TranslationBatchResult>('/api/translate', {
    method: 'POST',
    body: JSON.stringify({ item_ids: itemIds, max_new: maxNew, visible_only: true }),
  }),
  readerTranslation: (id: number) => request<ReaderTranslationResult>(`/api/items/${id}/reader-translation`, {
    method: 'POST',
    body: JSON.stringify({}),
  }),
  save: (id: number, value: boolean) => request<{ ok: boolean }>(`/api/items/${id}/save`, {
    method: 'POST',
    body: JSON.stringify({ value }),
  }),
  read: (id: number) => request<{ ok: boolean }>(`/api/items/${id}/read`, {
    method: 'POST',
    body: JSON.stringify({ value: true }),
  }),
};
