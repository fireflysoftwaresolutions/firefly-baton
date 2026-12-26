import {Injectable, signal} from '@angular/core';

const SUMMARY_INTERVAL_MS = 10_000;

/**
 * The page's one polite live region. `announce` speaks the result of something the reader just did, at once;
 * `summarize` speaks a summary of live changes at most every 10 seconds, the newest summary winning, so a busy
 * board never floods a screen reader (console.md, principle 4). Events that come with a summary ("A handoff from Lea
 * Park arrived.") are not replaced by a newer summary: each is spoken once, before it.
 */
@Injectable({providedIn: 'root'})
export class LiveAnnouncer {
  private readonly current = signal('');
  readonly message = this.current.asReadonly();
  private lastSummary = Number.NEGATIVE_INFINITY;
  private pending: string | null = null;
  private pendingEvents: string[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** The text about to be spoken, until the microtask that speaks it runs. */
  private queued: string | null = null;

  announce(text: string): void {
    this.say(text);
  }

  /**
   * Empties the region when it still says `text`, or is about to: a status that no longer holds ("Loading baton…" once
   * the page has loaded) is not left for a screen reader to find. A newer message is kept.
   */
  clear(text: string): void {
    if (this.queued === text) this.queued = null;
    if (this.current() === text) this.current.set('');
  }

  summarize(summary: string | null, now = Date.now(), events: readonly string[] = []): void {
    for (const event of events) if (!this.pendingEvents.includes(event)) this.pendingEvents.push(event);
    if (summary) this.pending = summary;
    if (!this.pending && !this.pendingEvents.length) return;
    const wait = this.lastSummary + SUMMARY_INTERVAL_MS - now;
    if (wait <= 0) {
      this.lastSummary = now;
      this.flush();
      return;
    }
    if (this.timer) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.summarize(null);
    }, wait);
  }

  private flush(): void {
    const text = [...this.pendingEvents, ...(this.pending ? [this.pending] : [])].join(' ');
    this.pending = null;
    this.pendingEvents = [];
    this.say(text);
  }

  private say(text: string): void {
    // Clearing first makes a repeated sentence speak again.
    this.current.set('');
    this.queued = text;
    queueMicrotask(() => {
      if (this.queued !== text) return;
      this.queued = null;
      this.current.set(text);
    });
  }
}
