import { instantApi } from './api.js';
import { LibraryConnection } from './LibraryConnection.js';
import { ModelMrAudioPlayer } from './ModelMrAudioPlayer.js';
import { commentThreads, isAuthorComment, rankCommentThreads, threadHasAuthorInteraction, type ModelMrCommentThread } from './ModelMrComments.js';
import type {
  ModelMrChatConfig, ModelMrComment, ModelMrThoughtCategory, ModelMrWork, ModelMrWorkDetail, ModelMrProcessing, ModelMrLearningState, ModelMrWorksPage,
} from './types';

type ModelMrTab = 'works' | 'thoughts' | 'chat';
type WorkDetailTab = 'video' | 'text' | 'comments' | 'keywords' | 'interpretation';
type CommentTab = 'author' | 'ranking' | 'stocks';
const MODEL_MR_WORK_PAGE_SIZE = 24;

export class ModelMrPanel {
  public readonly element: HTMLElement;
  private readonly body: HTMLElement;
  private readonly badge: HTMLElement;
  private readonly retryButton: HTMLButtonElement;
  private readonly connection: LibraryConnection;
  private readonly learningToolbar: HTMLElement;
  private readonly audioPlayer = new ModelMrAudioPlayer();
  private activeTab: ModelMrTab = 'works';
  private works: ModelMrWork[] = [];
  private totalWorks = 0;
  private nextWorksOffset = 0;
  private firstWorksOffset = 0;
  private worksWindow = false;
  private worksRequest = 0;
  private navigationRequest = 0;
  private loadingPreviousWorks = false;
  private hasMoreWorks = false;
  private loadingMoreWorks = false;
  private worksLoadMessage = '';
  private worksObserver: IntersectionObserver | null = null;
  private thoughts: ModelMrThoughtCategory[] = [];
  private selectedThought: number | null = null;
  private relatedWorks: ModelMrWork[] = [];
  private relatedTotal = 0;
  private relatedOffset = 0;
  private relatedHasMore = false;
  private relatedLoading = false;
  private relatedMessage = '';
  private relatedQuery = '';
  private relatedKeywords: string[] = [];
  private relatedRequest = 0;
  private readonly editingKeywords = new Set<number>();
  private chatConfig: ModelMrChatConfig | null = null;
  private chatMessages: Array<{ role: 'user' | 'assistant'; content: string }> = [];
  private hasLoadedData = false;
  private sending = false;
  private readonly details = new Map<number, ModelMrWorkDetail>();
  private readonly detailTabs = new Map<number, WorkDetailTab>();
  private readonly commentTabs = new Map<number, CommentTab>();
  private readonly commentLimits = new Map<number, number>();
  private readonly editingTitles = new Set<number>();
  private readonly workMessages = new Map<number, { text: string; tone: string }>();
  private readonly busyWorks = new Set<number>();
  private processing: ModelMrProcessing | null = null;
  private processingBusy = false;
  private processingMessage = '';
  private learning: ModelMrLearningState | null = null;
  private learningLoading = false;
  private learningRequest = 0;
  private learningSavingId: number | null = null;
  private learningLocating = false;
  private learningMessage = '';
  private learningError = '';
  private learningFailedId: number | null = null;
  private learningTarget: number | null = null;

  constructor() {
    this.element = document.createElement('article');
    this.element.className = 'finance-panel model-mr-panel';
    this.element.dataset.section = 'model-mr';
    this.element.hidden = true;
    this.element.innerHTML = `
      <header class="panel-header model-mr-header">
        <div class="panel-heading"><h2>模型先生</h2><span>主人手机版 · 视频、图文、原文与评论</span></div>
        <div class="library-connection"><span class="panel-count" role="status">连接中</span>
          <button type="button" class="panel-count" hidden aria-label="重试模型先生连接">重试</button></div>
      </header>
      <nav class="model-mr-tabs" aria-label="模型先生功能">
        <button type="button" data-model-tab="works" class="is-active">作品</button>
        <button type="button" data-model-tab="thoughts">投资思路</button>
        <button type="button" data-model-tab="chat">智能问答</button>
      </nav>
      <section class="model-learning-toolbar" aria-label="学习标记"></section>
      <div class="panel-body model-mr-body"><div class="panel-message">正在连接模型先生主人资料库…</div></div>`;
    this.body = this.required('.model-mr-body');
    this.badge = this.required('.panel-count');
    this.retryButton = this.required('.library-connection button');
    this.connection = new LibraryConnection(this.element, () => this.load(), (message, retrying) => this.showConnectionFailure(message, retrying));
    this.retryButton.addEventListener('click', () => {
      this.connection.pause();
      void this.refresh();
    });
    this.learningToolbar = this.required('.model-learning-toolbar');
    this.learningToolbar.before(this.audioPlayer.element);
    this.renderLearningToolbar();
    this.element.addEventListener('click', (event) => void this.handleClick(event));
    this.element.addEventListener('submit', (event) => {
      if ((event.target as HTMLElement).id === 'modelMrThoughtSearch') {
        event.preventDefault();
        this.relatedQuery = this.element.querySelector<HTMLInputElement>('#modelMrThoughtQuery')?.value.trim() || '';
        if (this.selectedThought !== null) void this.openThought(this.selectedThought, true);
        return;
      }
      if ((event.target as HTMLElement).id !== 'modelMrChatForm') return;
      event.preventDefault();
      void this.sendChat();
    });
  }

  refresh(): Promise<void> {
    return this.connection.refresh();
  }

  pauseRefresh(): void {
    this.connection.pause();
  }

  private async load(): Promise<void> {
    const request = this.worksRequest;
    const status = await instantApi.modelMrStatus();
    if (!status.available) throw new Error(status.message || '模型先生资料库暂时无法读取。');
    const windowStart = this.worksWindow ? this.works[0]?.id : undefined;
    const works = await instantApi.modelMrWorks(
      windowStart === undefined ? MODEL_MR_WORK_PAGE_SIZE : Math.min(500, Math.max(MODEL_MR_WORK_PAGE_SIZE, this.works.length)),
      0, windowStart, windowStart === undefined ? undefined : 0,
    );
    if (request === this.worksRequest && !this.loadingMoreWorks && !this.loadingPreviousWorks && !this.learningLocating) {
      if (this.worksWindow && this.works.length > works.count && works.has_more) {
        const seen = new Set(works.items.map((work) => work.id));
        this.works = [...works.items, ...this.works.filter((work) => !seen.has(work.id))];
        this.firstWorksOffset = works.offset;
        this.nextWorksOffset = works.offset + this.works.length;
        this.totalWorks = works.total;
        this.hasMoreWorks = this.nextWorksOffset < works.total;
      } else if (this.worksWindow || !this.works.length) this.applyWorksPage(works);
      else {
        const newestIds = new Set(works.items.map((work) => work.id));
        this.works = [...works.items, ...this.works.filter((work) => !newestIds.has(work.id))];
        this.nextWorksOffset = this.works.length;
        this.firstWorksOffset = 0;
        this.totalWorks = Math.max(status.counts?.works ?? 0, works.total, this.works.length);
        this.hasMoreWorks = this.nextWorksOffset < this.totalWorks || works.has_more;
      }
      this.worksLoadMessage = '';
    }
    this.hasLoadedData = true;
    this.retryButton.hidden = true;
    this.badge.removeAttribute('title');
    const media = status.counts?.media ?? 0;
    this.badge.textContent = media ? `${status.counts?.works ?? works.count} 部 · ${media} 个本地媒体` : `${status.counts?.works ?? works.count} 部`;
    this.renderBackgroundUpdate();

    // Optional tabs and processing status must not block or replace the works.
    const [thoughts, chat, processing] = await Promise.all([
      instantApi.modelMrThoughts().catch(() => null),
      instantApi.modelMrChatConfig().catch(() => null),
      instantApi.modelMrProcessing().catch(() => null),
      this.refreshLearning(),
    ]);
    if (thoughts) this.thoughts = thoughts.categories;
    if (chat) this.chatConfig = chat;
    if (processing) this.processing = processing;
    if (this.activeTab !== 'works' && !this.hasOpenVideo() && !this.hasFocusedEditor()) this.renderActiveTab();
    else this.element.querySelector('.model-processing')?.replaceWith(this.renderProcessing());
  }

  private showConnectionFailure(message: string, retrying: boolean): void {
    this.retryButton.hidden = retrying;
    this.badge.textContent = retrying ? '重连中' : '暂未更新';
    this.badge.title = message;
    if (!this.hasLoadedData) this.renderUnavailable(message, retrying);
  }

  private hasOpenVideo(): boolean {
    // Keep the entire mounted player, including paused/buffering/fullscreen video.
    // Reattaching the same node or restoring currentTime after a redraw is too late.
    return this.body.querySelector('video') !== null;
  }

  private hasFocusedEditor(): boolean {
    const focused = document.activeElement;
    return focused !== null && this.body.contains(focused) && focused.matches('input,textarea,[contenteditable="true"]');
  }

  private renderBackgroundUpdate(appendLoadedWorks = false): void {
    this.updateLearningControls();
    if (this.hasFocusedEditor()) return;
    if (!this.hasOpenVideo()) {
      this.renderActiveTab();
      return;
    }
    this.element.querySelector('.model-processing')?.replaceWith(this.renderProcessing());
    if (this.activeTab !== 'works') return;
    const list = this.body.querySelector('.model-work-list');
    const loader = list?.querySelector('.model-work-loader');
    if (!list || !loader) return;
    // Pagination may finish after playback starts. Append siblings without moving
    // existing cards; the next explicit view change reconciles titles and ordering.
    if (appendLoadedWorks) {
      const shown = new Set(Array.from(list.children, (card) => (card as HTMLElement).dataset.workId));
      this.works.forEach((work) => {
        if (!shown.has(String(work.id))) list.insertBefore(this.renderWorkCard(work), loader);
      });
    }
    loader.replaceWith(this.renderWorksLoader());
    list.querySelector('.model-work-window')?.replaceWith(this.renderWorksWindow());
    this.observeWorksLoader();
  }

  private async handleClick(event: MouseEvent): Promise<void> {
    const target = event.target as HTMLElement;
    const sectionTab = target.closest<HTMLElement>('[data-model-tab]')?.dataset.modelTab as ModelMrTab | undefined;
    if (sectionTab) {
      this.selectTab(sectionTab);
      return;
    }
    const action = target.closest<HTMLElement>('[data-model-action]');
    if (!action) return;
    if (action instanceof HTMLButtonElement && action.disabled) return;
    if (['thought-open', 'thought-back', 'thought-more', 'edit-title', 'cancel-title', 'edit-keywords', 'cancel-keywords', 'comment-tab', 'more-comments'].includes(action.dataset.modelAction || '')) this.navigationRequest++;
    if (action.dataset.modelAction === 'learning-return') { await this.returnToLearning(); return; }
    if (action.dataset.modelAction === 'learning-retry' || action.dataset.modelAction === 'learning-retry-work') { await this.refreshLearning(); return; }
    if (action.dataset.modelAction === 'load-previous') { await this.loadPreviousWorks(); return; }
    if (action.dataset.modelAction === 'works-latest') { await this.showLatestWorks(); return; }
    if (['processing', 'toggle-processing', 'retry-processing'].includes(action.dataset.modelAction || '')) {
      await this.updateProcessing(action.dataset.modelAction || '', Number(action.dataset.jobId || 0));
      return;
    }
    if (action.dataset.modelAction === 'load-more') {
      await this.loadMoreWorks();
      return;
    }
    if (action.dataset.modelAction === 'thought-open') {
      await this.openThought(Number(action.dataset.categoryId));
      return;
    }
    if (action.dataset.modelAction === 'thought-back') {
      const parent = this.thoughts.find((item) => item.id === this.selectedThought)?.parent_id;
      if (parent) await this.openThought(parent);
      else {
        this.selectedThought = null;
        this.relatedRequest++;
        this.relatedLoading = false;
        this.renderThoughts();
      }
      return;
    }
    if (action.dataset.modelAction === 'thought-more') {
      await this.loadThoughtPage();
      return;
    }
    const workId = Number(action.dataset.workId || 0);
    if (!workId) return;
    const command = action.dataset.modelAction;
    if (command === 'play-audio') {
      const work = [...this.works, ...this.relatedWorks].find(item => item.id === workId) || this.details.get(workId)?.work;
      if (work?.video_available) {
        this.audioPlayer.play(work);
        this.audioPlayer.element.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
    else if (command === 'toggle-learned') await this.toggleLearned(workId);
    else if (command === 'open-detail') await this.openWorkDetail(workId, (action.dataset.detailTab || 'video') as WorkDetailTab);
    else if (command === 'detail-tab') this.setWorkDetailTab(workId, (action.dataset.detailTab || 'video') as WorkDetailTab);
    else if (command === 'close-detail') this.closeWorkDetail(workId);
    else if (command === 'save-text') await this.saveVideoText(workId);
    else if (command === 'transcribe') await this.transcribe(workId, 'video');
    else if (command === 'doubao') await this.transcribe(workId, 'doubao');
    else if (command === 'more-comments') this.showMoreComments(workId);
    else if (command === 'edit-title') this.editTitle(workId);
    else if (command === 'cancel-title') this.cancelTitle(workId);
    else if (command === 'save-title') await this.saveTitle(workId);
    else if (command === 'edit-keywords') { this.editingKeywords.add(workId); this.renderWorks(); }
    else if (command === 'cancel-keywords') { this.editingKeywords.delete(workId); this.renderWorks(); }
    else if (command === 'save-keywords') await this.saveKeywords(workId);
    else if (command === 'extract-keywords') await this.extractKeywords(workId);
    else if (command === 'comment-tab') this.setCommentTab(workId, (action.dataset.commentTab || 'author') as CommentTab);
  }

  private selectTab(tab: ModelMrTab): void {
    this.navigationRequest++;
    this.worksObserver?.disconnect();
    this.activeTab = tab;
    this.element.querySelectorAll<HTMLElement>('[data-model-tab]').forEach((button) => {
      const active = button.dataset.modelTab === tab;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-selected', String(active));
    });
    this.renderActiveTab();
  }

  private renderActiveTab(): void {
    // A transient refresh failure must not trap the owner in the retained player.
    if (!this.hasLoadedData) return;
    if (this.activeTab === 'works') this.renderWorks();
    else if (this.activeTab === 'thoughts') this.renderThoughts();
    else this.renderChat();
  }

  private renderWorks(): void {
    if (this.activeTab !== 'works') {
      if (this.activeTab === 'thoughts') this.renderThoughts();
      return;
    }
    this.worksObserver?.disconnect();
    this.worksObserver = null;
    const list = document.createElement('div');
    list.className = 'model-work-list model-work-list-full';
    list.append(this.renderProcessing());
    if (this.worksWindow) list.append(this.renderWorksWindow());
    this.works.forEach((work) => list.append(this.renderWorkCard(work)));
    if (!this.works.length) list.append(this.message('模型先生作品库当前没有可显示内容。'));
    else list.append(this.renderWorksLoader());
    this.body.replaceChildren(list);
    this.observeWorksLoader();
  }

  private acceptLearning(state: ModelMrLearningState): void {
    // Reads started before a save (or in another tab) must never undo a newer revision.
    if (!this.learning || state.revision >= this.learning.revision) this.learning = state;
  }

  private async refreshLearning(): Promise<void> {
    const request = ++this.learningRequest;
    this.learningLoading = true;
    this.updateLearningControls();
    try {
      const state = await instantApi.modelMrLearning();
      if (request !== this.learningRequest) return;
      this.acceptLearning(state);
      this.learningError = '';
      this.learningFailedId = null;
    } catch (error) {
      if (request !== this.learningRequest) return;
      this.learningError = error instanceof Error ? `学习标记读取失败：${error.message}` : '学习标记读取失败，请重试。';
    } finally {
      if (request === this.learningRequest) {
        this.learningLoading = false;
        this.updateLearningControls();
      }
    }
  }

  private async toggleLearned(workId: number): Promise<void> {
    if (!this.learning || this.learningSavingId !== null || this.learningLoading || this.learningError) return;
    this.navigationRequest++;
    const learned = !this.learning.learned_work_ids.includes(workId);
    const revision = this.learning.revision;
    ++this.learningRequest;
    this.learningSavingId = workId;
    this.learningMessage = '';
    this.learningError = '';
    this.learningFailedId = null;
    this.updateLearningControls();
    try {
      const state = await instantApi.saveModelMrLearned(workId, learned, revision);
      this.acceptLearning(state);
      this.learningMessage = learned ? '已标为已学，云端已保存。' : '已取消“已学”，云端已保存。';
    } catch (error) {
      const failure = error instanceof Error ? error.message : '网络异常';
      // Re-read after conflicts and uncertain network results, never replay a write.
      await this.refreshLearning();
      this.learningError = `本次标记未确认保存：${failure}。${this.learningError ? '请重试读取后再操作。' : '已重新读取云端标记，请确认后再操作。'}`;
      this.learningFailedId = workId;
    } finally {
      this.learningSavingId = null;
      this.updateLearningControls();
    }
  }

  private renderLearningToolbar(): void {
    const summary = document.createElement('div');
    summary.className = 'model-learning-summary';
    const title = document.createElement('strong');
    title.textContent = this.learning ? `已学 ${this.learning.learned_work_ids.length} 条` : '学习标记';
    const status = document.createElement('p');
    status.className = `model-learning-status${this.learningError ? ' is-error' : ''}`;
    status.setAttribute('role', 'status');
    if (this.learningError) status.textContent = this.learningError;
    else if (this.learningLocating) status.textContent = '正在定位上次标记的作品…';
    else if (this.learningSavingId !== null) status.textContent = '正在保存学习标记…';
    else if (this.learningLoading && !this.learning) status.textContent = '正在读取云端学习标记…';
    else if (this.learningMessage) status.textContent = this.learningMessage;
    else if (this.learning?.last_work_id) {
      const last = [...this.works, ...this.relatedWorks].find((work) => work.id === this.learning?.last_work_id);
      status.textContent = last ? `上次标记：${last.title}` : '已记住上次标记的位置，点击即可回到那条作品。';
    } else status.textContent = '学完一条后点“标为已学”，下次可直接回到最后一次标记的位置。';
    summary.append(title, status);
    const controls = document.createElement('div');
    controls.className = 'model-learning-actions';
    const back = document.createElement('button');
    back.type = 'button';
    back.dataset.modelAction = 'learning-return';
    back.textContent = this.learningLocating ? '定位中…' : '回到上次学习';
    back.disabled = !this.learning?.last_work_id || this.learningLocating || this.learningSavingId !== null || this.loadingMoreWorks || this.loadingPreviousWorks;
    controls.append(back);
    if (this.learningError) {
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.dataset.modelAction = 'learning-retry';
      retry.textContent = this.learningLoading ? '读取中…' : '重新读取标记';
      retry.disabled = this.learningLoading || this.learningSavingId !== null;
      controls.append(retry);
    }
    this.learningToolbar.replaceChildren(summary, controls);
  }

  private updateLearnedButton(button: HTMLButtonElement, workId: number): void {
    const learned = this.learning?.learned_work_ids.includes(workId) ?? false;
    button.classList.toggle('is-learned', learned);
    button.setAttribute('aria-pressed', String(learned));
    button.textContent = this.learningSavingId === workId ? '保存中…' : learned ? '✓ 已学' : '标为已学';
    button.title = learned ? '点击取消已学标记' : '标记为已学，并记住这条作品的位置';
    button.disabled = !this.learning || this.learningSavingId !== null || this.learningLoading || !!this.learningError;
  }

  private updateLearningControls(): void {
    this.renderLearningToolbar();
    this.element.querySelectorAll<HTMLButtonElement>('button[data-model-action="toggle-learned"]').forEach((button) => {
      this.updateLearnedButton(button, Number(button.dataset.workId));
    });
    this.element.querySelectorAll<HTMLElement>('.model-work-card').forEach((card) => {
      this.updateLearningCardFeedback(card, Number(card.dataset.workId));
    });
  }

  private updateLearningCardFeedback(card: HTMLElement, workId: number): void {
    let feedback = card.querySelector<HTMLElement>('.model-learning-card-feedback');
    if (this.learningFailedId !== workId || !this.learningError) { feedback?.remove(); return; }
    if (!feedback) {
      feedback = document.createElement('div');
      feedback.className = 'model-learning-card-feedback';
      feedback.setAttribute('role', 'status');
      card.querySelector('.model-work-actions')?.after(feedback);
    }
    const message = document.createElement('p');
    message.textContent = this.learningError;
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.dataset.modelAction = 'learning-retry-work';
    retry.textContent = this.learningLoading ? '读取中…' : '重新读取标记';
    retry.disabled = this.learningLoading || this.learningSavingId !== null;
    feedback.replaceChildren(message, retry);
  }

  private applyWorksPage(page: ModelMrWorksPage): void {
    this.works = page.items;
    this.firstWorksOffset = page.offset;
    this.nextWorksOffset = page.offset + page.count;
    this.totalWorks = page.total;
    this.hasMoreWorks = page.has_more;
    this.worksLoadMessage = '';
  }

  private focusLearningWork(workId: number): void {
    this.learningTarget = workId;
    this.element.querySelectorAll<HTMLElement>('.model-work-card').forEach((card) => {
      card.classList.toggle('is-learning-target', Number(card.dataset.workId) === workId);
    });
    requestAnimationFrame(() => {
      const card = this.body.querySelector<HTMLElement>(`.model-work-card[data-work-id="${workId}"]`);
      if (!card) return;
      card.tabIndex = -1;
      card.focus({ preventScroll: true });
      card.scrollIntoView({ block: 'center', behavior: 'smooth' });
    });
  }

  private async returnToLearning(): Promise<void> {
    const workId = this.learning?.last_work_id;
    if (!workId || this.learningLocating || this.learningSavingId !== null || this.loadingMoreWorks || this.loadingPreviousWorks) return;
    if (this.activeTab === 'works' && this.body.querySelector(`.model-work-card[data-work-id="${workId}"]`)) {
      this.focusLearningWork(workId);
      return;
    }
    const request = ++this.worksRequest;
    const navigation = ++this.navigationRequest;
    this.learningLocating = true;
    this.learningError = '';
    this.updateLearningControls();
    try {
      const page = await instantApi.modelMrWorks(MODEL_MR_WORK_PAGE_SIZE, 0, workId);
      if (request !== this.worksRequest || navigation !== this.navigationRequest) return;
      if (!page.items.some((work) => work.id === workId)) throw new Error('这条作品暂时不可用，学习标记仍保留。');
      this.details.clear();
      this.applyWorksPage(page);
      this.worksWindow = true;
      this.selectTab('works');
      this.focusLearningWork(workId);
    } catch (error) {
      if (request === this.worksRequest && navigation === this.navigationRequest) {
        this.learningError = error instanceof Error ? `定位失败：${error.message}` : '定位失败，请稍后重试。';
      }
    } finally {
      if (request === this.worksRequest) this.learningLocating = false;
      this.updateLearningControls();
      this.body.querySelector('.model-work-window')?.replaceWith(this.renderWorksWindow());
      this.observeWorksLoader();
    }
  }

  private renderWorksWindow(): HTMLElement {
    const section = document.createElement('section');
    section.className = 'model-work-window';
    const text = document.createElement('p');
    text.textContent = `当前位置：第 ${this.firstWorksOffset + 1}–${this.firstWorksOffset + this.works.length} 条 / 共 ${this.totalWorks} 条（按发布时间，新到旧）`;
    section.append(text);
    if (this.firstWorksOffset > 0) {
      const previous = document.createElement('button');
      previous.type = 'button'; previous.dataset.modelAction = 'load-previous';
      previous.textContent = this.loadingPreviousWorks ? '加载中…' : '加载前面的较新作品';
      previous.disabled = this.loadingPreviousWorks || this.loadingMoreWorks || this.learningLocating;
      section.append(previous);
    }
    const latest = document.createElement('button');
    latest.type = 'button'; latest.dataset.modelAction = 'works-latest';
    latest.textContent = '回到最新发布';
    latest.disabled = this.loadingPreviousWorks || this.loadingMoreWorks || this.learningLocating;
    section.append(latest);
    return section;
  }

  private async showLatestWorks(): Promise<void> {
    if (this.learningLocating || this.loadingMoreWorks || this.loadingPreviousWorks) return;
    const request = ++this.worksRequest;
    const navigation = ++this.navigationRequest;
    this.learningLocating = true;
    this.updateLearningControls();
    try {
      const page = await instantApi.modelMrWorks(MODEL_MR_WORK_PAGE_SIZE, 0);
      if (request !== this.worksRequest || navigation !== this.navigationRequest) return;
      this.details.clear();
      this.applyWorksPage(page);
      this.worksWindow = false;
      this.learningTarget = null;
      this.selectTab('works');
      this.learningToolbar.scrollIntoView({ block: 'start', behavior: 'smooth' });
    } catch (error) {
      if (request === this.worksRequest) this.learningError = error instanceof Error ? error.message : '作品读取失败，请重试。';
    } finally {
      if (request === this.worksRequest) this.learningLocating = false;
      this.updateLearningControls();
      this.body.querySelector('.model-work-window')?.replaceWith(this.renderWorksWindow());
      this.observeWorksLoader();
    }
  }

  private async loadPreviousWorks(): Promise<void> {
    if (this.activeTab !== 'works' || this.loadingPreviousWorks || this.loadingMoreWorks || this.learningLocating || !this.firstWorksOffset) return;
    const firstId = this.works[0]?.id;
    if (!firstId) return;
    const request = ++this.worksRequest;
    this.loadingPreviousWorks = true;
    this.worksLoadMessage = '';
    this.renderBackgroundUpdate();
    try {
      const page = await instantApi.modelMrWorks(MODEL_MR_WORK_PAGE_SIZE, 0, firstId, -MODEL_MR_WORK_PAGE_SIZE);
      if (request !== this.worksRequest) return;
      const loadedIds = new Set(this.works.map((work) => work.id));
      const additions = page.items.filter((work) => !loadedIds.has(work.id));
      this.works = [...additions, ...this.works];
      this.firstWorksOffset = page.offset;
      this.nextWorksOffset = this.firstWorksOffset + this.works.length;
      this.totalWorks = page.total;
      // Prepend new siblings in place, including when a video is mounted.
      const firstCard = this.body.querySelector('.model-work-card');
      if (this.activeTab === 'works' && firstCard) additions.forEach((work) => firstCard.before(this.renderWorkCard(work)));
    } catch (error) {
      if (request === this.worksRequest) this.worksLoadMessage = error instanceof Error ? `加载失败：${error.message}` : '加载失败，请重试。';
    } finally {
      if (request === this.worksRequest) this.loadingPreviousWorks = false;
      this.renderBackgroundUpdate();
    }
  }

  private renderProcessing(): HTMLElement {
    const section = document.createElement('section');
    section.className = 'model-processing';
    const title = document.createElement('h3');
    title.textContent = '豆包自动处理';
    const button = document.createElement('button');
    button.type = 'button'; button.dataset.modelAction = 'processing';
    button.textContent = this.processingBusy ? '读取中…' : '刷新处理状态';
    button.disabled = this.processingBusy;
    section.append(title, button);
    if (this.processingMessage) section.append(this.message(this.processingMessage));
    const status = this.processing;
    if (!status) return section;
    section.append(this.message(`新送达视频会自动完成“豆包识别原文 → AI关键词提炼，并在原题和封面均无标题时补充标题 → 保存展示”，无需逐条点击。开头画面只用于识别标题，绝不写入视频原文。升级时仅补扫最近 ${status.initial_recovery_hours} 小时内漏排队的视频，不扫描完整历史库。每日最多 ${status.daily_call_limit} 次模型调用，每条视频最多 ${status.max_video_minutes} 分钟；已有原文、关键词和有效标题不覆盖。`));
    section.append(this.message(`语音识别：${status.speech_configured ? '已配置' : '未配置'}；关键词模型：${status.keywords_configured ? '已配置' : '未配置'}`));
    section.append(this.message(`后台执行器：${status.worker_running ? '运行中' : '等待服务启动'}${status.worker_last_seen ? `；最近检查 ${new Date(status.worker_last_seen * 1000).toLocaleTimeString('zh-CN', { hour12: false })}` : ''}`));
    const toggle = document.createElement('button');
    toggle.type = 'button'; toggle.dataset.modelAction = 'toggle-processing'; toggle.disabled = this.processingBusy;
    toggle.textContent = status.enabled && status.failures < 3 ? '紧急暂停自动处理' : status.failures >= 3 ? '已连续失败暂停，确认后恢复' : '恢复新视频自动识别与提炼';
    section.append(toggle);
    section.append(this.message('自动转写会直接保存原文，并标明尚未人工核对。暂停不取消已提交的任务。'));
    status.items.slice(0, 8).forEach((item) => {
      const row = document.createElement('div'); row.className = 'model-processing-job';
      row.textContent = `作品 ${item.work_id} · ${item.phase === 'asr' ? '语音识别' : '关键词/标题'}：${item.message}`;
      if (['review', 'configuration'].includes(item.state)) {
        const retry = document.createElement('button'); retry.type = 'button';
        retry.dataset.modelAction = 'retry-processing'; retry.dataset.jobId = String(item.id);
        retry.textContent = '核对后重试'; retry.disabled = this.processingBusy; row.append(retry);
      }
      section.append(row);
    });
    return section;
  }

  private async updateProcessing(action: string, jobId = 0): Promise<void> {
    if (this.processingBusy) return;
    const enable = !this.processing?.enabled || (this.processing?.failures || 0) >= 3;
    if (action === 'toggle-processing' && enable && !window.confirm('恢复后，新送达的模型先生视频将自动调用豆包识别并保存原文、提炼关键词；原作品和开头画面均无有效标题时，同一次关键词调用会根据原文补充标题。开头画面不进入视频原文。按音频时长及模型用量计费，每日最多20次调用，每条视频最多20分钟；不会扫描完整历史作品库。确认恢复？')) return;
    if (action === 'retry-processing' && !window.confirm('请先核对豆包调用记录；上次失败或中断可能已计费。仅重试所选任务，已缓存结果会复用。确认重试？')) return;
    this.processingBusy = true;
    try {
      if (action === 'toggle-processing') await instantApi.setModelMrProcessing(enable);
      if (action === 'retry-processing') await instantApi.retryModelMrProcessing(jobId);
      this.processing = await instantApi.modelMrProcessing();
      this.processingMessage = '自动任务在服务器后台执行，关闭页面不影响处理；完成后请收起并重开作品详情查看结果。';
    } catch (error) {
      this.processingMessage = error instanceof Error ? error.message : '读取处理状态失败';
    } finally {
      this.processingBusy = false;
      this.element.querySelector('.model-processing')?.replaceWith(this.renderProcessing());
    }
  }

  private async extractKeywords(workId: number): Promise<void> {
    const detail = this.details.get(workId);
    if (!detail || this.busyWorks.has(workId)) return;
    if (!window.confirm('根据已保存的视频原文调用豆包提炼十类关键词；仅当原作品和开头画面均无有效标题时，同一次调用会根据原文补充标题。开头画面不进入视频原文，已有标题和同时编辑的内容不会覆盖。可能产生模型费用，确认继续？')) return;
    this.busyWorks.add(workId);
    try {
      const result = await instantApi.extractModelMrKeywords(workId, detail.work.keyword_revision || '');
      this.setWorkMessage(workId, `${result.message}。可在作品页顶部“豆包自动处理”查看状态。`, '');
    } catch (error) {
      this.setWorkMessage(workId, error instanceof Error ? error.message : '提炼排队失败', 'is-error');
    } finally {
      this.busyWorks.delete(workId);
      this.renderBackgroundUpdate();
    }
  }

  private renderWorksLoader(): HTMLElement {
    const loader = document.createElement('footer');
    loader.className = `model-work-loader${this.loadingMoreWorks ? ' is-loading' : ''}`;
    loader.dataset.modelLoadTrigger = 'true';
    loader.setAttribute('role', 'status');
    const status = document.createElement('p');
    if (this.worksLoadMessage) status.textContent = this.worksLoadMessage;
    else if (this.loadingMoreWorks) status.textContent = '正在加载更早的作品…';
    else if (this.hasMoreWorks) status.textContent = `当前显示 ${this.works.length} / ${this.totalWorks} 部，继续向下滑自动加载更早作品`;
    else status.textContent = this.firstWorksOffset ? `已到最早作品；当前显示 ${this.works.length} / ${this.totalWorks} 部` : `已显示全部 ${this.works.length} 部作品`;
    loader.append(status);
    if (this.hasMoreWorks) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.modelAction = 'load-more';
      button.textContent = this.loadingMoreWorks ? '加载中…' : '加载更多作品';
      button.disabled = this.loadingMoreWorks;
      loader.append(button);
    }
    return loader;
  }

  private observeWorksLoader(): void {
    this.worksObserver?.disconnect();
    this.worksObserver = null;
    if (!this.hasMoreWorks || this.loadingMoreWorks || this.loadingPreviousWorks || this.learningLocating || !('IntersectionObserver' in window)) return;
    const trigger = this.element.querySelector<HTMLElement>('[data-model-load-trigger]');
    if (!trigger) return;
    this.worksObserver = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void this.loadMoreWorks();
    }, { root: null, rootMargin: '240px 0px', threshold: 0 });
    this.worksObserver.observe(trigger);
  }

  private async loadMoreWorks(): Promise<void> {
    if (this.activeTab !== 'works' || this.loadingMoreWorks || this.loadingPreviousWorks || this.learningLocating || !this.hasMoreWorks) return;
    const request = ++this.worksRequest;
    this.loadingMoreWorks = true;
    this.worksLoadMessage = '';
    this.renderBackgroundUpdate();
    try {
      const lastId = this.worksWindow ? this.works[this.works.length - 1]?.id : undefined;
      const page = await instantApi.modelMrWorks(MODEL_MR_WORK_PAGE_SIZE, this.nextWorksOffset, lastId, lastId === undefined ? undefined : 1);
      if (request !== this.worksRequest) return;
      const loadedIds = new Set(this.works.map((work) => work.id));
      page.items.forEach((work) => {
        if (!loadedIds.has(work.id)) this.works.push(work);
      });
      this.nextWorksOffset = page.offset + page.count;
      this.totalWorks = Math.max(this.totalWorks, page.total, this.works.length);
      this.hasMoreWorks = page.count > 0 && (page.has_more || this.nextWorksOffset < this.totalWorks);
      if (!page.count) this.worksLoadMessage = '没有读取到更多作品，请稍后再试。';
    } catch (error) {
      if (request === this.worksRequest) this.worksLoadMessage = error instanceof Error ? `加载失败：${error.message}` : '加载失败，请稍后重试。';
    } finally {
      if (request === this.worksRequest) this.loadingMoreWorks = false;
      this.renderBackgroundUpdate(true);
    }
  }

  private renderWorkCard(work: ModelMrWork): HTMLElement {
    const card = document.createElement('article');
    card.className = 'model-work-card model-work-card-full';
    card.dataset.workId = String(work.id);
    const sequence = work.sequence_number ?? this.works.find(item => item.id === work.id)?.sequence_number;
    if (Number.isSafeInteger(sequence) && sequence! > 0) {
      const number = document.createElement('span');
      number.className = 'model-work-number';
      number.textContent = `第 ${String(sequence).padStart(2, '0')} 条`;
      number.title = '按作品时间从早到晚编号';
      card.append(number);
    }
    card.classList.toggle('is-learning-target', this.learningTarget === work.id);
    const heading = document.createElement('div');
    heading.className = 'model-work-heading';
    const titleGroup = document.createElement('div');
    titleGroup.className = 'model-work-title-group';
    const title = document.createElement('h3');
    title.textContent = work.title;
    const editTitle = this.actionButton('改标题', work.id, 'edit-title');
    editTitle.classList.add('model-title-edit-button');
    editTitle.disabled = this.busyWorks.has(work.id);
    titleGroup.append(title, editTitle);
    const date = document.createElement('time');
    date.textContent = this.formatDate(work.published_at);
    heading.append(titleGroup, date);
    const meta = document.createElement('div');
    meta.className = 'model-work-meta';
    const isImagePost = work.work_type === 'image' || work.work_type === 'gallery';
    if (isImagePost && work.image_count) meta.append(this.pill(`图文 · ${work.image_count} 张原图`));
    else if (work.video_available || work.media_available) meta.append(this.pill('本地视频'));
    if (work.has_video_text) meta.append(this.pill('有视频原文'));
    if (work.has_interpretation) meta.append(this.pill('有解读'));
    if (work.comment_count) meta.append(this.pill(`${work.comment_count} 条评论`));
    const titleSourceLabels: Partial<Record<NonNullable<ModelMrWork['title_source']>, string>> = {
      source: '抖音原题',
      cover_ocr: '封面标题',
      ai_video_original: 'AI原文标题',
      manual: '人工标题',
    };
    const titleSourceLabel = work.title_source ? titleSourceLabels[work.title_source] : undefined;
    if (titleSourceLabel) meta.append(this.pill(titleSourceLabel));
    work.keywords.slice(0, 8).forEach((keyword) => meta.append(this.pill(keyword)));
    if (work.keywords.length > 8) meta.append(this.pill(`共 ${work.keywords.length} 个关键词`));
    card.append(heading);
    if (this.editingTitles.has(work.id)) {
      const editor = document.createElement('div');
      editor.className = 'model-title-editor';
      const input = document.createElement('input');
      input.id = `model-title-${work.id}`;
      input.value = work.title;
      input.maxLength = 120;
      input.setAttribute('aria-label', '作品标题');
      const save = this.actionButton('保存标题', work.id, 'save-title', undefined, true);
      const cancel = this.actionButton('取消', work.id, 'cancel-title');
      editor.append(input, save, cancel);
      card.append(editor);
    }
    card.append(meta);
    if (work.description) {
      const description = document.createElement('p');
      description.textContent = work.description;
      card.append(description);
    }
    const detail = this.details.get(work.id);
    const actions = document.createElement('div');
    actions.className = 'model-work-actions';
    if (work.media_available) actions.append(this.actionButton(isImagePost ? '查看图文原图' : '播放本地视频', work.id, 'open-detail', 'video', true));
    const audio = this.actionButton('播放音频', work.id, 'play-audio');
    audio.disabled = !work.video_available;
    if (audio.disabled) {
      audio.textContent = isImagePost ? '图文暂无音轨' : '音频暂缺';
      audio.title = '需要已保存的有声视频才能播放音频。';
    }
    actions.append(audio);
    actions.append(this.originalLink(detail?.work.url, work.url));
    const learned = this.actionButton('标为已学', work.id, 'toggle-learned');
    learned.classList.add('model-learned-toggle');
    this.updateLearnedButton(learned, work.id);
    actions.append(learned);
    actions.append(this.actionButton(isImagePost ? '图文正文' : '视频原文', work.id, 'open-detail', 'text'));
    actions.append(this.actionButton(`评论 ${work.comment_count || ''}`.trim(), work.id, 'open-detail', 'comments'));
    actions.append(this.actionButton(`AI关键词 ${work.keywords.length}`, work.id, 'open-detail', 'keywords'));
    if (work.has_interpretation) actions.append(this.actionButton('解读感悟', work.id, 'open-detail', 'interpretation'));
    card.append(actions);
    this.updateLearningCardFeedback(card, work.id);
    if (detail) card.append(this.renderWorkDetail(detail));
    else {
      const status = this.workMessages.get(work.id);
      if (status || this.busyWorks.has(work.id)) {
        const message = document.createElement('p');
        message.className = `model-work-status ${status?.tone || ''}`;
        message.textContent = status?.text || '正在处理…';
        card.append(message);
      }
    }
    return card;
  }

  private async openWorkDetail(workId: number, tab: WorkDetailTab): Promise<void> {
    this.navigationRequest++;
    this.detailTabs.set(workId, tab);
    const loadingDetail = !this.details.has(workId);
    if (loadingDetail) {
      this.busyWorks.add(workId);
      this.workMessages.delete(workId);
      this.setWorkMessage(workId, '正在读取本地作品资料…', '');
      this.renderWorks();
      try {
        this.details.set(workId, await instantApi.modelMrWork(workId));
        this.workMessages.delete(workId);
      } catch (error) {
        this.setWorkMessage(workId, error instanceof Error ? error.message : '作品资料读取失败。', 'is-error');
      } finally {
        this.busyWorks.delete(workId);
      }
    }
    if (loadingDetail) this.renderBackgroundUpdate();
    else this.renderWorks();
    requestAnimationFrame(() => this.element.querySelector<HTMLElement>(`[data-work-id="${workId}"] .model-work-detail`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
  }

  private closeWorkDetail(workId: number): void {
    this.navigationRequest++;
    this.details.delete(workId);
    this.renderWorks();
  }

  private setWorkDetailTab(workId: number, tab: WorkDetailTab): void {
    this.navigationRequest++;
    this.detailTabs.set(workId, tab);
    this.renderWorks();
  }

  private renderWorkDetail(detail: ModelMrWorkDetail): HTMLElement {
    const workId = detail.work.id;
    const tab = this.detailTabs.get(workId) || (detail.work.media_available ? 'video' : 'text');
    const shell = document.createElement('section');
    shell.className = 'model-work-detail';
    const tabs = document.createElement('nav');
    tabs.className = 'model-detail-tabs';
    (['video', 'text', 'comments', 'keywords', 'interpretation'] as WorkDetailTab[]).forEach((value) => {
      const isImagePost = detail.work.work_type === 'image' || detail.work.work_type === 'gallery';
      const labels: Record<WorkDetailTab, string> = { video: isImagePost ? '图文原图' : '本地视频', text: isImagePost ? '图文正文' : '视频原文', comments: `评论 ${detail.comment_total}`, keywords: 'AI关键词', interpretation: '解读感悟' };
      const button = this.actionButton(labels[value], workId, 'detail-tab', value);
      button.classList.toggle('is-active', value === tab);
      tabs.append(button);
    });
    tabs.append(this.actionButton('收起', workId, 'close-detail'));
    const source = document.createElement('div');
    source.className = 'model-detail-source';
    const listed = [...this.works, ...this.relatedWorks].find((work) => work.id === detail.work.id);
    source.append(this.originalLink(detail.work.url, listed?.url, '打开抖音原作品'));
    if (detail.work.video_available) source.append(this.actionButton('播放音频', workId, 'play-audio'));
    const content = document.createElement('div');
    content.className = 'model-detail-content';
    if (tab === 'video') content.append(this.renderVideo(detail));
    else if (tab === 'text') content.append(this.renderVideoText(detail));
    else if (tab === 'keywords') content.append(this.renderKeywords(detail));
    else if (tab === 'interpretation') {
      const interpretation = document.createElement('p');
      interpretation.className = 'model-saved-interpretation';
      interpretation.textContent = detail.interpretation.text || '尚未保存解读感悟。本页不会自动调用 AI。';
      content.append(interpretation);
    }
    else content.append(this.renderComments(detail));
    const status = this.workMessages.get(workId);
    if (status || this.busyWorks.has(workId)) {
      const message = document.createElement('p');
      message.className = `model-work-status ${status?.tone || ''}`;
      message.textContent = status?.text || '正在处理…';
      content.append(message);
    }
    shell.append(tabs, source, content);
    return shell;
  }

  private renderVideo(detail: ModelMrWorkDetail): HTMLElement {
    const panel = document.createElement('div');
    panel.className = 'model-video-panel';
    const isImagePost = detail.work.work_type === 'image' || detail.work.work_type === 'gallery';
    if (isImagePost && detail.work.image_urls.length) {
      const gallery = document.createElement('div');
      gallery.className = 'model-image-gallery';
      detail.work.image_urls.forEach((url, index) => {
        const link = document.createElement('a');
        link.href = url;
        link.target = '_blank';
        link.rel = 'noopener';
        const image = document.createElement('img');
        image.src = url;
        image.alt = `${detail.work.title} · 第 ${index + 1} 张原图`;
        image.loading = 'lazy';
        image.decoding = 'async';
        link.append(image);
        gallery.append(link);
      });
      const note = document.createElement('p');
      note.textContent = `已保存 ${detail.work.image_count} 张原图；点击图片可查看原尺寸。`;
      panel.append(gallery, note);
    } else if (detail.work.video_available && detail.work.video_url) {
      const video = document.createElement('video');
      video.controls = true;
      video.playsInline = true;
      video.preload = 'metadata';
      video.src = detail.work.video_url;
      const note = document.createElement('p');
      note.textContent = '正在读取视频信息…';
      let playbackStarted = false;
      const showBuffering = () => {
        if (!video.paused && !video.ended) {
          note.textContent = '网络有波动，正在自动续传本地视频…';
          note.classList.remove('is-error');
        }
      };
      video.addEventListener('loadedmetadata', () => {
        const seconds = Number.isFinite(video.duration) ? Math.max(1, Math.round(video.duration)) : 0;
        note.textContent = `本地有声视频已就绪${seconds ? ` · ${Math.floor(seconds / 60)}分${seconds % 60}秒` : ''}，不会跳转抖音。`;
      });
      video.addEventListener('playing', () => {
        playbackStarted = true;
        note.textContent = '本地有声视频正在播放；网络波动时会自动分段续传。';
        note.classList.remove('is-error');
      });
      video.addEventListener('waiting', showBuffering);
      video.addEventListener('stalled', showBuffering);
      video.addEventListener('error', () => {
        note.textContent = playbackStarted
          ? '本地视频续传失败，请点击播放键重试；会从当前进度继续，不会跳转抖音。'
          : '本地视频加载失败。请先确认网络正常后点击播放键重试；错误不会跳转抖音。';
        note.classList.add('is-error');
      });
      panel.append(video, note);
    } else panel.append(this.message(isImagePost ? '这条图文暂未匹配到本地原图，可使用抖音原链接查看来源。' : '这条作品暂未匹配到本地视频，可使用抖音原链接查看来源。'));
    return panel;
  }

  private renderVideoText(detail: ModelMrWorkDetail): HTMLElement {
    const panel = document.createElement('div');
    panel.className = 'model-video-text-panel';
    const text = document.createElement('textarea');
    text.id = `model-video-text-${detail.work.id}`;
    const isImagePost = detail.work.work_type === 'image' || detail.work.work_type === 'gallery';
    text.value = isImagePost ? detail.work.description : detail.video_text.text || detail.transcripts[0]?.text || '';
    text.placeholder = isImagePost ? '这条图文没有公开正文。' : '尚无视频原文，可点击下方识别按钮载入或生成文字。';
    text.maxLength = 200000;
    text.readOnly = isImagePost;
    const source = document.createElement('p');
    source.className = 'model-text-source';
    source.textContent = isImagePost ? '当前来源：抖音图文公开正文；与原图一同保存。' : detail.video_text.source ? `当前来源：${detail.video_text.source}${detail.video_text.official ? '（正式原文）' : ''}` : '识别结果请核对后保存为正式原文。';
    if (detail.video_text.source === 'doubao-auto-unreviewed') source.textContent = '豆包已自动识别并保存，尚未人工核对；您可修改后保存确认。';
    const actions = document.createElement('div');
    actions.className = 'model-text-actions';
    const busy = this.busyWorks.has(detail.work.id);
    const videoButton = this.actionButton('识别视频文字', detail.work.id, 'transcribe');
    const doubaoButton = this.actionButton('豆包识别文字', detail.work.id, 'doubao', undefined, true);
    const saveButton = this.actionButton('保存正式原文', detail.work.id, 'save-text');
    videoButton.disabled = busy || !detail.capabilities.transcribe_video;
    doubaoButton.disabled = busy || !detail.capabilities.doubao_asr;
    saveButton.disabled = busy || !detail.capabilities.save_video_text;
    if (!isImagePost) actions.append(videoButton, doubaoButton, saveButton);
    panel.append(text, source);
    if (!isImagePost) panel.append(actions);
    return panel;
  }

  private renderComments(detail: ModelMrWorkDetail): HTMLElement {
    const panel = document.createElement('div');
    panel.className = 'model-comments-panel';
    const active = this.commentTabs.get(detail.work.id) || 'author';
    const threads = commentThreads(detail.comments);
    const authorThreads = threads.filter(threadHasAuthorInteraction);
    const ranked = rankCommentThreads(threads);
    const tabs = document.createElement('nav');
    tabs.className = 'model-comment-tabs';
    const definitions: Array<{ key: CommentTab; label: string; count: number }> = [
      { key: 'author', label: '作者互动', count: authorThreads.length },
      { key: 'ranking', label: '粉丝评论', count: ranked.topLiked.length + ranked.remaining.length },
      { key: 'stocks', label: '评股', count: detail.stock_mentions?.items?.length || 0 },
    ];
    definitions.forEach((definition) => {
      const button = this.actionButton(`${definition.label} ${definition.count}`, detail.work.id, 'comment-tab');
      button.dataset.commentTab = definition.key;
      button.classList.toggle('is-active', definition.key === active);
      tabs.append(button);
    });
    panel.append(tabs);

    const limit = this.commentLimits.get(detail.work.id) || 60;
    let remaining = 0;
    if (active === 'author') {
      const note = document.createElement('p');
      note.className = 'model-comment-sort-note';
      note.textContent = '红色“作者”标识表示本人发言；“作者赞过”表示作者点过赞。保留原提问和同楼上下文，作者身份以已采集标记为准。';
      panel.append(note);
      authorThreads.slice(0, limit).forEach((thread) => panel.append(this.renderCommentThread(thread, true)));
      if (!authorThreads.length) panel.append(this.message('这条作品暂未识别到模型先生本人回复。'));
      remaining = Math.max(0, authorThreads.length - limit);
    } else if (active === 'ranking') {
      const note = document.createElement('p');
      note.className = 'model-comment-sort-note';
      note.textContent = '高赞前十：按点赞数、回复数排序。其余：20 字以上有效文字优先，再按有效字数（最多计 500 字）、回复数、点赞数排序。排除纯表情和灌水；这是阅读排序，不代表观点正确。';
      panel.append(note);
      const high = document.createElement('section');
      high.className = 'model-comment-group model-high-liked';
      const highHeading = document.createElement('h4');
      highHeading.textContent = `高赞前十 · ${ranked.topLiked.length} 组`;
      high.append(highHeading);
      ranked.topLiked.forEach((thread, index) => high.append(this.renderCommentThread(thread, false, index + 1)));
      if (!ranked.topLiked.length) high.append(this.message('暂无有点赞的有效评论。'));
      const rest = document.createElement('section');
      rest.className = 'model-comment-group model-quality-comments';
      const restHeading = document.createElement('h4');
      restHeading.textContent = `其余评论 · 有效长回复优先（${ranked.remaining.length} 组）`;
      rest.append(restHeading);
      ranked.remaining.slice(0, limit).forEach(thread => rest.append(this.renderCommentThread(thread, false)));
      panel.append(high, rest);
      if (!ranked.topLiked.length && !ranked.remaining.length) panel.append(this.message('这条作品当前没有可参与排行的评论。'));
      remaining = Math.max(0, ranked.remaining.length - limit);
    } else {
      panel.append(this.renderStockMentions(detail));
    }
    if (remaining) {
      const more = this.actionButton(`继续显示（还有 ${remaining} 组）`, detail.work.id, 'more-comments');
      more.classList.add('model-comments-more');
      panel.append(more);
    }
    const note = document.createElement('p');
    note.className = 'model-comments-note';
    note.textContent = `已同步 ${detail.comments.length} 条；原始评论媒体、账号主页及来源编号未带入云端。`;
    panel.append(note);
    return panel;
  }

  private renderCommentThread(thread: ModelMrCommentThread, authorMode: boolean, rank = 0): HTMLElement {
    const section = document.createElement('section');
    section.className = `model-comment-thread${authorMode ? ' is-author-thread' : ''}`;
    section.dataset.threadKey = thread.key;
    if (rank) {
      const badge = document.createElement('span');
      badge.className = 'model-comment-rank';
      badge.textContent = String(rank);
      section.append(badge);
    }
    if (thread.root) section.append(this.renderComment(thread.root));
    const replies = [...thread.replies].sort((left, right) => {
      const authorDifference = Number(isAuthorComment(right)) - Number(isAuthorComment(left));
      return authorDifference || Number(right.author_liked) - Number(left.author_liked) || right.like_count - left.like_count;
    });
    replies.slice(0, 6).forEach(comment => section.append(this.renderComment(comment)));
    if (replies.length > 6) {
      const more = document.createElement('details');
      more.className = 'model-thread-more';
      const summary = document.createElement('summary');
      summary.textContent = `展开同楼其余回复（${replies.length - 6} 条）`;
      more.append(summary);
      let loaded = 6;
      const load = document.createElement('button');
      load.type = 'button';
      load.textContent = '继续显示同楼回复';
      const appendPage = () => {
        replies.slice(loaded, loaded + 30).forEach(comment => more.insertBefore(this.renderComment(comment), load));
        loaded += 30;
        load.hidden = loaded >= replies.length;
      };
      load.addEventListener('click', appendPage);
      more.append(load);
      more.addEventListener('toggle', () => { if (more.open && loaded === 6) appendPage(); });
      section.append(more);
    }
    return section;
  }

  private renderStockMentions(detail: ModelMrWorkDetail): HTMLElement {
    const report = detail.stock_mentions;
    const root = document.createElement('section');
    root.className = 'model-stock-report';
    if (!report || (!report.method && !report.items.length)) {
      root.append(this.message('此作品尚无已同步的评股报告，不能据此判断评论中没有股票。这里不会自动采集或调用 AI。'));
      return root;
    }
    const items = [...report.items].sort((a, b) => b.comment_count - a.comment_count || b.mention_count - a.mention_count || a.code.localeCompare(b.code)).slice(0, 20);
    const heading = document.createElement('header');
    const title = document.createElement('b');
    title.textContent = '评论区股票热度';
    const summary = document.createElement('span');
    summary.textContent = `报告已检查 ${report.total_comments} 条评论 · 展示 ${items.length} / ${report.stock_count} 只股票`;
    heading.append(title, summary);
    root.append(heading);
    const explanation = document.createElement('p');
    explanation.className = 'model-comment-sort-note';
    explanation.textContent = '按提及股票的评论条数排序，最多展示前 20 只；同条评论重复提及不重复计数。点击可看相关评论。热度不代表作者推荐、持仓或投资建议。';
    root.append(explanation);
    const threads = commentThreads(detail.comments);
    if (!items.length) root.append(this.message('已有报告中没有可唯一识别的股票提及。'));
    items.forEach((item, index) => {
      const row = document.createElement('details');
      row.className = `model-stock-row${index < 3 ? ' is-top-stock' : ''}`;
      const rowSummary = document.createElement('summary');
      const rank = document.createElement('span');
      rank.className = 'model-stock-rank';
      rank.textContent = String(index + 1);
      const identity = document.createElement('div');
      identity.className = 'model-stock-identity';
      const name = document.createElement('b');
      name.textContent = item.name;
      const code = document.createElement('small');
      code.textContent = item.code;
      const breakdown = document.createElement('small');
      breakdown.className = 'model-stock-breakdown';
      breakdown.textContent = `粉丝 ${item.fan_comment_count} · 作者 ${item.author_comment_count}`;
      identity.append(name, code, breakdown);
      const count = document.createElement('span');
      count.className = 'model-stock-count';
      count.textContent = `${item.comment_count} 条评论`;
      rowSummary.append(rank, identity, count);
      row.append(rowSummary);
      let expanded = false;
      row.addEventListener('toggle', () => {
        if (!row.open || expanded) return;
        expanded = true;
        const ids = new Set(item.comment_ids);
        const matched = threads.filter(thread => [thread.root, ...thread.replies].some(comment => comment && ids.has(comment.id)));
        const available = new Set(detail.comments.filter(comment => ids.has(comment.id)).map(comment => comment.id)).size;
        const note = document.createElement('p');
        note.className = 'model-stock-example';
        note.textContent = `报告 ${item.comment_count} 条提及评论；当前已同步关联正文 ${available} 条。上下文可能包含未提及此股票的提问/回复，不计入热度。`;
        row.append(note);
        if (matched.length) {
          let offset = 0;
          const more = document.createElement('button');
          more.type = 'button';
          more.className = 'model-comments-more';
          more.textContent = '继续显示相关评论';
          row.append(more);
          const appendPage = () => {
            matched.slice(offset, offset + 20).forEach(thread => row.insertBefore(this.renderCommentThread(thread, false), more));
            offset += 20;
            more.hidden = offset >= matched.length;
          };
          more.addEventListener('click', appendPage);
          appendPage();
        } else {
          if (!item.examples.length) row.append(this.message('关联正文尚未同步，请勿把缺少正文当成零提及。'));
          item.examples.forEach(example => {
            const text = document.createElement('p');
            text.className = 'model-stock-example';
            text.textContent = `已保存的报告摘录：${example}`;
            row.append(text);
          });
        }
      });
      root.append(row);
    });
    if (report.uncertain.length) {
      const uncertain = document.createElement('details');
      uncertain.className = 'model-stock-uncertain';
      const title = document.createElement('summary');
      title.textContent = `待核对简称 ${report.uncertain.length} 项（不计入股票排名）`;
      uncertain.append(title);
      report.uncertain.forEach(item => {
        const line = document.createElement('p');
        line.textContent = `${item.text} · ${item.comment_count} 条${item.candidates.length ? ` · 候选：${item.candidates.join('、')}` : ''}`;
        uncertain.append(line);
      });
      root.append(uncertain);
    }
    const footer = document.createElement('p');
    footer.className = 'model-comments-note';
    footer.textContent = report.message || '使用原智能体本地证券名称表生成，不调用 AI，不产生 API 费用。';
    root.append(footer);
    return root;
  }

  private renderComment(comment: ModelMrComment): HTMLElement {
    const item = document.createElement('article');
    item.className = `model-comment${comment.reply_depth ? ' is-reply' : ''}${isAuthorComment(comment) ? ' is-author' : ''}${comment.author_liked ? ' is-author-liked' : ''}`;
    item.dataset.commentId = String(comment.id);
    const header = document.createElement('header');
    const author = document.createElement('b');
    author.textContent = comment.author;
    const identity = document.createElement('div');
    identity.className = 'model-comment-identity';
    identity.append(author);
    if (isAuthorComment(comment)) {
      const badge = document.createElement('span');
      badge.className = 'model-author-badge';
      badge.textContent = '作者';
      identity.append(badge);
    }
    const date = document.createElement('time');
    date.textContent = this.formatDate(comment.published_at);
    header.append(identity, date);
    const text = document.createElement('p');
    text.textContent = comment.text;
    const metrics = document.createElement('small');
    metrics.textContent = `赞 ${comment.like_count}${comment.reply_count ? ` · 回复 ${comment.reply_count}` : ''}`;
    item.append(header, text, metrics);
    if (comment.author_liked) {
      const liked = document.createElement('span');
      liked.className = 'model-author-liked-badge';
      liked.textContent = '♥ 作者赞过';
      item.append(liked);
    }
    return item;
  }

  private showMoreComments(workId: number): void {
    this.commentLimits.set(workId, (this.commentLimits.get(workId) || 60) + 60);
    this.renderWorks();
  }

  private editTitle(workId: number): void {
    if (this.busyWorks.has(workId)) return;
    this.editingTitles.add(workId);
    this.workMessages.delete(workId);
    this.renderWorks();
    requestAnimationFrame(() => {
      const input = this.element.querySelector<HTMLInputElement>(`#model-title-${workId}`);
      input?.focus();
      input?.select();
    });
  }

  private cancelTitle(workId: number): void {
    this.editingTitles.delete(workId);
    this.workMessages.delete(workId);
    this.renderWorks();
  }

  private async saveTitle(workId: number): Promise<void> {
    if (this.busyWorks.has(workId)) return;
    const input = this.element.querySelector<HTMLInputElement>(`#model-title-${workId}`);
    const title = input?.value.trim() || '';
    if (!title) {
      this.setWorkMessage(workId, '作品标题不能为空。', 'is-error');
      this.renderWorks();
      return;
    }
    this.busyWorks.add(workId);
    this.setWorkMessage(workId, '正在保存标题…', '');
    this.renderWorks();
    try {
      const result = await instantApi.saveModelMrTitle(workId, title);
      [...this.works, ...this.relatedWorks].filter((item) => item.id === workId).forEach((work) => {
        work.title = result.title;
        work.title_source = 'manual';
        work.title_confidence = null;
      });
      const detail = this.details.get(workId);
      if (detail) {
        detail.work.title = result.title;
        detail.work.title_source = 'manual';
        detail.work.title_confidence = null;
      }
      this.editingTitles.delete(workId);
      this.setWorkMessage(workId, '标题已保存。', 'is-done');
    } catch (error) {
      this.setWorkMessage(workId, error instanceof Error ? error.message : '标题保存失败。', 'is-error');
    } finally {
      this.busyWorks.delete(workId);
      this.renderBackgroundUpdate();
    }
  }

  private setCommentTab(workId: number, tab: CommentTab): void {
    this.commentTabs.set(workId, tab);
    this.commentLimits.set(workId, 60);
    this.renderWorks();
  }

  private async transcribe(workId: number, engine: 'video' | 'doubao'): Promise<void> {
    if (this.busyWorks.has(workId)) return;
    if (engine === 'doubao' && !window.confirm('豆包识别会提取本地视频音频并按音频时长调用付费接口。确认继续吗？')) return;
    this.busyWorks.add(workId);
    this.setWorkMessage(workId, engine === 'doubao' ? '正在读取豆包识别结果…' : '正在识别视频文字…', '');
    this.renderWorks();
    try {
      const result = await instantApi.transcribeModelMrWork(workId, engine);
      const detail = this.details.get(workId);
      if (detail) detail.video_text.text = result.text;
      this.setWorkMessage(workId, result.message, result.cached ? 'is-cached' : 'is-done');
    } catch (error) {
      this.setWorkMessage(workId, error instanceof Error ? error.message : '识别失败。', 'is-error');
    } finally {
      this.busyWorks.delete(workId);
      this.renderBackgroundUpdate();
    }
  }

  private async saveVideoText(workId: number): Promise<void> {
    if (this.busyWorks.has(workId)) return;
    const textarea = this.element.querySelector<HTMLTextAreaElement>(`#model-video-text-${workId}`);
    const text = textarea?.value.trim() || '';
    if (!text) {
      this.setWorkMessage(workId, '视频原文不能为空。', 'is-error');
      this.renderWorks();
      return;
    }
    this.busyWorks.add(workId);
    this.setWorkMessage(workId, '正在保存正式原文…', '');
    try {
      const result = await instantApi.saveModelMrVideoText(workId, text);
      const detail = this.details.get(workId);
      if (detail) detail.video_text = { ...detail.video_text, text: result.text, official: true, source: result.mode };
      this.setWorkMessage(workId, '正式原文已保存。', 'is-done');
    } catch (error) {
      this.setWorkMessage(workId, error instanceof Error ? error.message : '保存失败。', 'is-error');
    } finally {
      this.busyWorks.delete(workId);
      this.renderBackgroundUpdate();
    }
  }

  private setWorkMessage(workId: number, text: string, tone: string): void {
    this.workMessages.set(workId, { text, tone });
  }

  private renderThoughts(): void {
    this.worksObserver?.disconnect();
    const root = document.createElement('div');
    root.className = 'model-thought-list';
    const selected = this.thoughts.find((item) => item.id === this.selectedThought);
    if (selected) {
      root.classList.add('model-thought-detail');
      const back = document.createElement('button');
      back.type = 'button';
      back.dataset.modelAction = 'thought-back';
      back.textContent = selected.parent_id ? '‹ 返回一级分类' : '‹ 全部投资思路';
      const heading = document.createElement('h3');
      const parent = this.thoughts.find((item) => item.id === selected.parent_id);
      heading.textContent = `${parent ? `${parent.name} › ` : ''}${selected.name}`;
      const description = document.createElement('p');
      description.textContent = selected.description;
      const children = document.createElement('div');
      children.className = 'model-thought-children';
      this.thoughts.filter((item) => item.parent_id === selected.id).forEach((item) => children.append(this.thoughtButton(item)));
      const search = document.createElement('form');
      search.id = 'modelMrThoughtSearch';
      search.className = 'model-thought-search';
      const input = document.createElement('input');
      input.id = 'modelMrThoughtQuery';
      input.maxLength = 120;
      input.value = this.relatedQuery;
      input.placeholder = '搜索本分类的标题、行业或关键词';
      input.setAttribute('aria-label', input.placeholder);
      const submit = document.createElement('button');
      submit.type = 'submit';
      submit.textContent = '搜索';
      search.append(input, submit);
      const tags = document.createElement('div');
      tags.className = 'model-work-meta';
      this.relatedKeywords.forEach((keyword) => tags.append(this.pill(keyword)));
      const list = document.createElement('div');
      list.className = 'model-work-list model-work-list-full';
      this.relatedWorks.forEach((work) => list.append(this.renderWorkCard(work)));
      const status = document.createElement('p');
      status.setAttribute('role', 'status');
      status.textContent = this.relatedLoading ? '正在加载相关作品…' : this.relatedMessage || `相关作品：已显示 ${this.relatedWorks.length} / ${this.relatedTotal} 部`;
      root.append(back, heading, description, children, search, tags, status, list);
      if (!this.relatedLoading && !this.relatedWorks.length && !this.relatedMessage) root.append(this.message('本分类暂无匹配作品，可清空搜索词后重试。'));
      if (this.relatedHasMore || this.relatedMessage) {
        const more = document.createElement('button');
        more.type = 'button';
        more.dataset.modelAction = 'thought-more';
        more.disabled = this.relatedLoading;
        more.textContent = this.relatedLoading ? '加载中…' : this.relatedMessage ? '重试加载' : '加载更多相关作品';
        root.append(more);
      }
      this.body.replaceChildren(root);
      return;
    }
    const parents = this.thoughts.filter((category) => category.level === 1);
    parents.forEach((parent) => {
      const section = document.createElement('section');
      const heading = document.createElement('header');
      heading.append(this.thoughtButton(parent));
      if (parent.description) {
        const description = document.createElement('p');
        description.textContent = parent.description;
        heading.append(description);
      }
      const children = document.createElement('div');
      children.className = 'model-thought-children';
      this.thoughts.filter((item) => item.parent_id === parent.id).forEach((child) => {
        children.append(this.thoughtButton(child));
      });
      section.append(heading, children);
      root.append(section);
    });
    if (!parents.length) root.append(this.message('投资思路索引当前没有可显示内容。'));
    this.body.replaceChildren(root);
  }

  private thoughtButton(category: ModelMrThoughtCategory): HTMLButtonElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.modelAction = 'thought-open';
    button.dataset.categoryId = String(category.id);
    button.textContent = `${category.name} · ${category.video_count} 部 ›`;
    return button;
  }

  private async openThought(id: number, keepQuery = false): Promise<void> {
    if (!this.thoughts.some((item) => item.id === id)) return;
    this.selectedThought = id;
    this.relatedRequest++;
    this.relatedLoading = false;
    this.relatedWorks = [];
    this.relatedTotal = 0;
    this.relatedOffset = 0;
    this.relatedKeywords = [];
    this.relatedHasMore = true;
    this.relatedMessage = '';
    if (!keepQuery) this.relatedQuery = '';
    await this.loadThoughtPage();
  }

  private async loadThoughtPage(): Promise<void> {
    if (this.selectedThought === null || this.relatedLoading) return;
    const generation = ++this.relatedRequest;
    const id = this.selectedThought;
    this.relatedLoading = true;
    this.relatedMessage = '';
    this.renderThoughts();
    try {
      const page = await instantApi.modelMrThoughtWorks(id, MODEL_MR_WORK_PAGE_SIZE, this.relatedOffset, this.relatedQuery);
      if (generation !== this.relatedRequest) return;
      const ids = new Set(this.relatedWorks.map((item) => item.id));
      this.relatedWorks.push(...page.items.filter((item) => !ids.has(item.id)));
      this.relatedOffset = page.offset + page.count;
      this.relatedTotal = page.total;
      this.relatedHasMore = page.has_more && page.count > 0;
      this.relatedKeywords = page.keywords;
      this.relatedMessage = page.message || '';
    } catch (error) {
      if (generation === this.relatedRequest) this.relatedMessage = error instanceof Error ? error.message : '分类加载失败。';
    } finally {
      if (generation === this.relatedRequest) {
        this.relatedLoading = false;
        if (this.activeTab === 'thoughts') this.renderBackgroundUpdate();
      }
    }
  }

  private renderKeywords(detail: ModelMrWorkDetail): HTMLElement {
    const panel = document.createElement('div');
    panel.className = 'model-keyword-panel';
    const info = detail.work.keyword_info;
    const note = document.createElement('p');
    note.textContent = info?.edited_by_owner ? '已保存的主人整理结果；不会自动重提炼。' : '显示已保存的 AI 提炼结果；查看和手动整理不调用 AI。';
    panel.append(note);
    const extract = document.createElement('button'); extract.type = 'button';
    extract.dataset.modelAction = 'extract-keywords'; extract.dataset.workId = String(detail.work.id);
    extract.textContent = '豆包 AI 提炼关键词';
    extract.disabled = !detail.video_text.text.trim() || this.busyWorks.has(detail.work.id) || this.editingKeywords.has(detail.work.id);
    panel.append(extract);
    if (info?.stale) panel.append(this.message('原文可能已变化，请核对已有关键词；本页不会自动产生新的提炼结果。'));
    const editing = this.editingKeywords.has(detail.work.id);
    const groups = Object.entries(info?.categories || {});
    const categorized = new Set(groups.flatMap(([, words]) => words));
    const extra = detail.work.keywords.filter((word) => !categorized.has(word));
    [...groups, ['其他关键词', extra] as [string, string[]]].forEach(([name, words]) => {
      if (!words.length && !editing) return;
      const group = document.createElement('section');
      const title = document.createElement('h4');
      title.textContent = name;
      group.append(title);
      if (editing) {
        const input = document.createElement('textarea');
        input.dataset.keywordCategory = name;
        input.setAttribute('aria-label', name);
        input.value = words.join('、');
        input.maxLength = name === '其他关键词' ? 5000 : 600;
        group.append(input);
      } else words.forEach((word) => group.append(this.pill(word)));
      panel.append(group);
    });
    if (!detail.work.keywords.length && !editing) panel.append(this.message('尚无已保存关键词。可基于正式原文点击豆包提炼；新视频也可由已开启的自动流程处理。'));
    if (editing) {
      panel.append(this.message('用顿号、逗号或换行分隔；每类最多 8 个关键词。'));
      const save = this.actionButton('保存关键词', detail.work.id, 'save-keywords', undefined, true);
      save.disabled = this.busyWorks.has(detail.work.id);
      panel.append(save, this.actionButton('取消整理', detail.work.id, 'cancel-keywords'));
    } else if (detail.work.keyword_revision) panel.append(this.actionButton('手动整理关键词', detail.work.id, 'edit-keywords'));
    return panel;
  }

  private async saveKeywords(workId: number): Promise<void> {
    const detail = this.details.get(workId);
    if (!detail || this.busyWorks.has(workId)) return;
    const categories: Record<string, string[]> = {};
    let extra: string[] = [];
    this.element.querySelectorAll<HTMLTextAreaElement>(`[data-work-id="${workId}"] [data-keyword-category]`).forEach((input) => {
      const words = [...new Set(input.value.split(/[、,，;；\n]+/).map((word) => word.trim()).filter(Boolean))];
      if (input.dataset.keywordCategory === '其他关键词') extra = words;
      else categories[input.dataset.keywordCategory!] = words;
    });
    if (Object.values(categories).some((words) => words.length > 8) || extra.length > 80) {
      this.setWorkMessage(workId, '每类最多 8 个，其他关键词最多 80 个。请删减后保存。', 'is-error');
      // Keep unsaved text visible rather than rerendering the editor.
      window.alert('每类最多 8 个，其他关键词最多 80 个。请删减后保存。');
      return;
    }
    this.busyWorks.add(workId);
    try {
      const result = await instantApi.saveModelMrKeywords(workId, categories, extra, detail.work.keyword_revision || '');
      [detail.work, ...this.works, ...this.relatedWorks].filter((work) => work.id === workId).forEach((work) => {
        work.keywords = result.keywords;
        work.keyword_info = result.keyword_info;
        work.keyword_revision = result.keyword_revision;
      });
      this.editingKeywords.delete(workId);
      this.setWorkMessage(workId, '关键词已保存；未调用 AI。', 'is-done');
      this.renderBackgroundUpdate();
    } catch (error) {
      // Preserve the draft when the server rejects a stale revision or the network fails.
      window.alert(error instanceof Error ? error.message : '保存失败，请保留当前草稿后重试。');
    } finally { this.busyWorks.delete(workId); }
  }

  private renderChat(): void {
    const shell = document.createElement('div');
    shell.className = 'model-chat-shell';
    const messages = document.createElement('div');
    messages.className = 'model-chat-messages';
    if (!this.chatMessages.length) {
      const welcome = document.createElement('article');
      welcome.className = 'model-chat-message assistant';
      welcome.textContent = '可以询问模型先生已经保存的作品原文、投资观点和历史判断。回答会区分原始观点与 AI 分析。';
      messages.append(welcome);
    }
    this.chatMessages.forEach((entry) => {
      const message = document.createElement('article');
      message.className = `model-chat-message ${entry.role}`;
      message.textContent = entry.content;
      messages.append(message);
    });
    const form = document.createElement('form');
    form.id = 'modelMrChatForm';
    form.className = 'model-chat-form';
    const select = document.createElement('select');
    select.id = 'modelMrChatModel';
    select.setAttribute('aria-label', '模型先生对话模型');
    (this.chatConfig?.models || []).forEach((model) => {
      const option = document.createElement('option');
      option.value = model.id;
      option.textContent = model.label;
      option.selected = model.id === this.chatConfig?.default_model;
      select.append(option);
    });
    const input = document.createElement('textarea');
    input.id = 'modelMrChatInput';
    input.rows = 3;
    input.maxLength = 6000;
    input.placeholder = '例如：模型先生最近如何看待科技股？';
    const button = document.createElement('button');
    button.type = 'submit';
    button.textContent = this.sending ? '正在回答…' : '发送';
    const enabled = this.chatConfig?.enabled === true && !this.sending;
    select.disabled = !enabled;
    input.disabled = !enabled;
    button.disabled = !enabled;
    const note = document.createElement('p');
    note.textContent = this.chatConfig?.message || '模型先生智能问答当前未连接。';
    form.append(select, input, button, note);
    shell.append(messages, form);
    this.body.replaceChildren(shell);
    messages.scrollTop = messages.scrollHeight;
  }

  private async sendChat(): Promise<void> {
    if (this.sending || !this.chatConfig?.enabled) return;
    const input = this.required<HTMLTextAreaElement>('#modelMrChatInput');
    const content = input.value.trim();
    if (!content) return;
    const model = this.required<HTMLSelectElement>('#modelMrChatModel').value || this.chatConfig.default_model;
    this.chatMessages.push({ role: 'user', content });
    this.sending = true;
    this.renderChat();
    try {
      const result = await instantApi.modelMrChat(this.chatMessages, model);
      this.chatMessages.push({ role: 'assistant', content: result.answer });
    } catch (error) {
      this.chatMessages.push({ role: 'assistant', content: error instanceof Error ? `暂时无法回答：${error.message}` : '暂时无法回答。' });
    } finally {
      this.sending = false;
      if (this.activeTab === 'chat') this.renderChat();
    }
  }

  private renderUnavailable(message: string, retrying: boolean): void {
    const box = document.createElement('div');
    box.className = 'model-mr-unavailable';
    const mark = document.createElement('span');
    mark.textContent = '模';
    const title = document.createElement('h3');
    title.textContent = retrying ? '正在重新连接模型先生' : '模型先生资料暂时无法读取';
    const text = document.createElement('p');
    text.textContent = message || '请确认模型先生主人资料库已经同步。';
    const boundary = document.createElement('small');
    boundary.textContent = '仅显示主人的作品视频、正式文字、评论和投资思路；粉丝资料、管理功能、密钥及原始数据库不会进入即时 AI。';
    box.append(mark, title, text, boundary);
    this.body.replaceChildren(box);
  }

  private actionButton(text: string, workId: number, action: string, detailTab?: string, primary = false): HTMLButtonElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.modelAction = action;
    button.dataset.workId = String(workId);
    if (detailTab) button.dataset.detailTab = detailTab;
    if (primary) button.classList.add('is-primary');
    button.textContent = text;
    return button;
  }

  private originalLink(primary?: string, fallback?: string, label = '打开抖音原作品'): HTMLElement {
    const url = this.cleanDouyinUrl(primary) || this.cleanDouyinUrl(fallback);
    if (!url) {
      const missing = document.createElement('span');
      missing.className = 'model-original-link is-unavailable';
      missing.setAttribute('aria-disabled', 'true');
      missing.textContent = '抖音原链接暂缺';
      return missing;
    }
    const link = document.createElement('a');
    link.className = 'model-original-link';
    // This detail route is generated by Douyin's own public share-page SDK.
    // Only derive it from an exact video/note source ID, never our library ID
    // or an unverified custom scheme supplied by metadata (ADR-0081).
    const work = new URL(url).pathname.match(/^\/(?:share\/)?(?:video|note)\/(\d{15,22})\/?$/);
    const appUrl = this.isAppleMobile() && work
      ? `snssdk1128://aweme/detail/${work[1]}?refer=web&needlaunchlog=1` : '';
    link.href = appUrl || url;
    if (!appUrl) link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = label;
    if (!this.isAppleMobile()) return link;

    const actions = document.createElement('span');
    actions.className = 'model-original-actions';
    const feedback = document.createElement('span');
    feedback.className = 'model-original-feedback';
    feedback.setAttribute('role', 'status');
    feedback.hidden = true;
    const explain = (text: string): void => { feedback.textContent = text; feedback.hidden = false; };
    // Keep the native synchronous link action and its user activation. There
    // is no reliable browser API to detect installation or successful handoff.
    link.addEventListener('click', () => explain(appUrl
      ? '请允许打开抖音。若没有打开，请点“原网页”或复制链接到抖音打开。'
      : '若没有打开，请复制链接到抖音打开。'));
    actions.append(link);
    if (appUrl) {
      const web = document.createElement('a');
      web.className = 'model-original-web';
      web.href = url;
      web.target = '_blank';
      web.rel = 'noopener noreferrer';
      web.textContent = '原网页';
      actions.append(web);
    }
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.className = 'model-original-copy';
    copy.textContent = '复制链接';
    copy.addEventListener('click', () => {
      void (async () => {
        try {
          await navigator.clipboard.writeText(url);
          explain('链接已复制，可粘贴到抖音中打开。');
          actions.querySelector('.model-original-copy-value')?.remove();
        } catch {
          let value = actions.querySelector<HTMLInputElement>('.model-original-copy-value');
          if (!value) {
            value = document.createElement('input');
            value.className = 'model-original-copy-value';
            value.readOnly = true;
            value.setAttribute('aria-label', '抖音作品链接，长按复制');
            value.value = url;
            actions.append(value);
          }
          value.focus();
          value.select();
          explain('未能自动复制，请长按下方链接复制，再粘贴到抖音中打开。');
        }
      })();
    });
    actions.append(copy, feedback);
    return actions;
  }

  private cleanDouyinUrl(value?: string): string {
    const candidate = value?.trim();
    if (!candidate) return '';
    try {
      const parsed = new URL(candidate);
      const hostname = parsed.hostname.toLowerCase().replace(/\.$/, '');
      const trusted = parsed.protocol === 'https:'
        && !parsed.username
        && !parsed.password
        && (!parsed.port || parsed.port === '443')
        && (hostname === 'douyin.com' || hostname.endsWith('.douyin.com'));
      if (!trusted) return '';
      if (!this.isAppleMobile()) return candidate;

      // Keep a direct, app-associated HTTPS fallback. AASA matching alone
      // does not establish that a particular browser/device will open the app.
      const video = parsed.pathname.match(/^\/(?:share\/)?video\/(\d{15,22})\/?$/);
      if (video) return `https://m.douyin.com/share/video/${video[1]}`;
      const note = parsed.pathname.match(/^\/(?:share\/)?note\/(\d{15,22})\/?$/);
      if (note) return `https://m.douyin.com/share/note/${note[1]}`;

      // A genuine v.douyin.com short URL cannot be reconstructed from a work
      // id. Preserve trusted legacy links rather than inventing a short code.
      return candidate;
    } catch {
      return '';
    }
  }

  private isAppleMobile(): boolean {
    const userAgent = navigator.userAgent || '';
    return /iPhone|iPad|iPod/i.test(userAgent)
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  }

  private pill(text: string): HTMLElement {
    const element = document.createElement('span');
    element.textContent = text;
    return element;
  }

  private message(text: string): HTMLElement {
    const element = document.createElement('div');
    element.className = 'panel-message';
    element.textContent = text;
    return element;
  }

  private formatDate(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value || '时间待确认';
    return new Intl.DateTimeFormat('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'Asia/Shanghai',
    }).format(date);
  }

  private required<T extends HTMLElement = HTMLElement>(selector: string): T {
    const value = this.element.querySelector<T>(selector);
    if (!value) throw new Error(`模型先生界面缺少元素：${selector}`);
    return value;
  }
}
