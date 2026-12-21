import {Injectable, signal} from '@angular/core';

const SUMMARY_INTERVAL_MS = 10_000;

/**
 * The page's one polite live region. `announce` speaks the result of something the reader just did, at once;
 * `summarize` speaks a summary of live changes at most every 10 seconds, the newest summary winning, so a busy
 * board never floods a screen reader (console.md, principle 4).
 */
@Injectable({providedIn: 'root'})
export class LiveAnnouncer {
  private readonly current = signal('');
  readonly message = this.current.asReadonly();
  private lastSummary = Number.NEGATIVE_INFINITY;
  private pending: string | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;

  announce(text: string): void {
    this.say(text);
  }

  summarize(text: string, now = Date.now()): void {
    const wait = this.lastSummary + SUMMARY_INTERVAL_MS - now;
    if (wait <= 0) {
      this.lastSummary = now;
      this.say(text);
      return;
    }
    this.pending = text;
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      const next = this.pending;
      this.pending = null;
      if (next) this.summarize(next);
    }, wait);
  }

  private say(text: string): void {
    // Clearing first makes a repeated sentence speak again.
    this.current.set('');
    queueMicrotask(() => this.current.set(text));
  }
}
