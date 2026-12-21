import {DestroyRef, Injectable, computed, inject, signal} from '@angular/core';
import {NavigationCancel, NavigationEnd, NavigationError, Router, RoutesRecognized} from '@angular/router';
import {Clock, READER_TIME_ZONE, absoluteTime} from 'baton-ui/core';

/** A past moment the reader looks at: a time, or a journal position (R51.7). */
export type AsOf = {readonly kind: 'time'; readonly at: Date} | {readonly kind: 'position'; readonly position: number};

/** Reads the `as_of` query parameter: an RFC 3339 time or a journal position; anything else is now. */
export function parseAsOf(value: string | null | undefined): AsOf | null {
  if (!value) return null;
  if (/^\d+$/.test(value)) return {kind: 'position', position: Number(value)};
  const at = new Date(value);
  return Number.isNaN(at.getTime()) || !/^\d{4}-\d{2}-\d{2}T/.test(value) ? null : {kind: 'time', at};
}

/**
 * The time control of the console (R51.7): while the URL names a past moment (`as_of`), the shell shows the banner,
 * the live stream is paused for the page, and screens render no action, dialog opener or composer.
 */
@Injectable({providedIn: 'root'})
export class TimeControl {
  private readonly router = inject(Router);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly current = signal<AsOf | null>(null);
  private readonly answered = signal<{readonly at: Date | null; readonly position: number | null} | null>(null);
  readonly asOf = this.current.asReadonly();
  /** Whether the time control's panel is open, for its buttons' aria-expanded. */
  readonly pickerOpen = signal(false);
  /** The value to send as the `as_of` query parameter of reads of state, or undefined for now. */
  readonly param = computed(() => {
    const asOf = this.current();
    if (!asOf) return undefined;
    return asOf.kind === 'time' ? asOf.at.toISOString() : String(asOf.position);
  });
  readonly active = computed(() => this.current() !== null);
  /** "Dec 20, 17:00" or "journal position 1,204,330". */
  readonly moment = computed(() => {
    const asOf = this.current();
    if (!asOf) return null;
    return asOf.kind === 'time' ? absoluteTime(asOf.at, this.clock.now(), this.zone) : `journal position ${asOf.position.toLocaleString('en-US')}`;
  });
  /** "Dec 20, 17:00 (journal position 1,204,330)" once a read answered Baton-As-Of and Baton-Journal-Position. */
  readonly resolvedMoment = computed(() => {
    const answered = this.answered();
    const moment = this.moment();
    if (!moment || !answered) return moment;
    const time = answered.at ? absoluteTime(answered.at, this.clock.now(), this.zone) : null;
    const position = answered.position !== null ? `journal position ${answered.position.toLocaleString('en-US')}` : null;
    if (time && position) return `${time} (${position})`;
    return time ?? position ?? moment;
  });

  /** A page's read of state answered for the past moment: its resolved time and journal position. */
  answeredWith(asOf: string | null, position: number | null): void {
    if (!this.current()) return;
    this.answered.set({at: asOf ? new Date(asOf) : null, position});
  }

  constructor() {
    const read = (url: string) => {
      const next = parseAsOf(this.router.parseUrl(url).queryParams['as_of'] as string | undefined);
      if (JSON.stringify(next) !== JSON.stringify(this.current())) this.answered.set(null);
      this.current.set(next);
    };
    read(this.router.url);
    // Recognized routes come before the pages are created, so the shell renders the banner with its first paint
    // instead of inserting it after the navigation ends (no layout shift). A cancelled or failed navigation goes back
    // to the URL the router kept.
    const subscription = this.router.events.subscribe((event) => {
      if (event instanceof RoutesRecognized || event instanceof NavigationEnd) read(event.urlAfterRedirects);
      else if (event instanceof NavigationCancel || event instanceof NavigationError) read(this.router.url);
    });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  /** Back to the present: the same page without `as_of`, with focus on the page's title. */
  backToNow(): void {
    void this.router.navigate([], {queryParams: {as_of: null}, queryParamsHandling: 'merge'}).then(() => {
      requestAnimationFrame(() => document.querySelector<HTMLElement>('main h1')?.focus());
    });
  }

  /** Look at another moment of the same page. */
  show(value: string): void {
    void this.router.navigate([], {queryParams: {as_of: value}, queryParamsHandling: 'merge'});
  }
}
