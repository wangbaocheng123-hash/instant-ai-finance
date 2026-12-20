import { ApiError } from './api.js';

const RETRY_DELAYS = [1_000, 3_000, 7_000];

export function isTemporaryLibraryError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 0 || [429, 500, 502, 503, 504].includes(error.status));
}

/** One refresh at a time. Retry reads only while the owner is viewing this library. */
export class LibraryConnection {
  private pending: Promise<void> | null = null;
  private timer: number | null = null;
  private failures = 0;

  constructor(
    private readonly panel: HTMLElement,
    private readonly load: () => Promise<void>,
    private readonly showFailure: (message: string, retrying: boolean) => void,
  ) {}

  pause(): void {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
    this.failures = 0;
  }

  refresh(): Promise<void> {
    if (!this.panel.isConnected || this.panel.hidden || document.visibilityState === 'hidden') {
      this.pause();
      return Promise.resolve();
    }
    if (this.pending) return this.pending;
    if (this.timer !== null) return Promise.resolve();
    if (!navigator.onLine) {
      this.showFailure('网络暂时离线，恢复后会自动连接。', false);
      return Promise.resolve();
    }
    this.pending = this.load().then(() => {
      this.failures = 0;
    }).catch((error: unknown) => {
      if (!this.panel.isConnected || this.panel.hidden || document.visibilityState === 'hidden') return;
      if (error instanceof ApiError && error.status === 401) return;
      const temporary = isTemporaryLibraryError(error);
      const delay = RETRY_DELAYS[this.failures++];
      const retrying = temporary && delay !== undefined && navigator.onLine;
      const message = temporary
        ? retrying ? '暂时读不到资料，正在重连…' : '暂时读不到资料，请点击重试。'
        : error instanceof ApiError ? '资料暂时无法读取，请点击重试。'
          : error instanceof Error ? error.message : '资料暂时无法读取，请点击重试。';
      this.showFailure(message, retrying);
      if (retrying) {
        const wait = error instanceof ApiError ? Math.max(delay, error.retryAfterMs) : delay;
        this.timer = window.setTimeout(() => {
          this.timer = null;
          void this.refresh();
        }, wait);
      } else {
        this.failures = 0;
      }
    }).finally(() => { this.pending = null; });
    return this.pending;
  }
}
