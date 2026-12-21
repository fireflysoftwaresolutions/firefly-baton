import {DestroyRef, Injectable, InjectionToken, computed, inject, signal} from '@angular/core';
import {Observable, Subject, filter} from 'rxjs';
import {EVENT_TYPES, EVENT_TYPE_PREFIX, type CloudEvent, type EventType} from 'baton-ui/core';

export type LiveState = 'connecting' | 'live' | 'reconnecting' | 'reloading' | 'offline';

export interface LiveEvent {
  /** The type without its io.firefly.baton. prefix: "claim.granted". */
  readonly type: EventType;
  readonly event: CloudEvent;
}

/** Opens an EventSource; tests provide a fake stream. */
export const EVENT_SOURCES = new InjectionToken<(url: string) => EventSource>('EVENT_SOURCES', {
  factory: () => (url: string) => new EventSource(url, {withCredentials: true}),
});

/**
 * The console's one live connection, `GET /v1/stream` (ADR 0007): events by type, the live status the header shows,
 * and the time of the last thing baton said, for "Showing what baton knew at 10:41:52". EventSource reconnects on
 * its own with Last-Event-ID; a gap older than the stream keeps answers `stream.reload`.
 */
@Injectable({providedIn: 'root'})
export class LiveStream {
  private readonly open = inject(EVENT_SOURCES);
  private readonly state$ = signal<LiveState>('connecting');
  private readonly last = signal<Date | null>(null);
  private readonly events$ = new Subject<LiveEvent>();
  private readonly reloads$ = new Subject<void>();
  private source: EventSource | null = null;
  private online = typeof navigator === 'undefined' ? true : navigator.onLine;

  readonly state = this.state$.asReadonly();
  /** When the console last heard from baton: the last event, or the moment the stream opened. */
  readonly lastHeard = this.last.asReadonly();
  /** True while what the page shows may be behind: reconnecting, reloading or offline. */
  readonly stale = computed(() => this.state$() === 'reconnecting' || this.state$() === 'offline');
  readonly reloads: Observable<void> = this.reloads$.asObservable();
  /** While the page shows a past moment (time control), live changes are not applied. */
  readonly paused = signal(false);

  constructor() {
    const goOnline = () => this.setOnline(true);
    const goOffline = () => this.setOnline(false);
    window.addEventListener('online', goOnline);
    window.addEventListener('offline', goOffline);
    inject(DestroyRef).onDestroy(() => {
      window.removeEventListener('online', goOnline);
      window.removeEventListener('offline', goOffline);
      this.disconnect();
    });
  }

  /** Opens the stream once; calling it again keeps the open connection. */
  connect(): void {
    if (this.source) return;
    const source = this.open('/v1/stream');
    this.source = source;
    this.state$.set(this.online ? 'connecting' : 'offline');
    source.onopen = () => this.opened();
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        // The server refused the stream (a 401 or 403): EventSource does not retry; reconnect in 10 seconds.
        this.source = null;
        setTimeout(() => this.connect(), 10_000);
      }
      this.state$.set(this.online ? 'reconnecting' : 'offline');
    };
    for (const type of EVENT_TYPES) {
      source.addEventListener(EVENT_TYPE_PREFIX + type, (message) => this.received(type, message as MessageEvent<string>));
    }
  }

  disconnect(): void {
    this.source?.close();
    this.source = null;
  }

  /** The events whose type starts with one of the prefixes: "claim.", "session.", "presence.digest". */
  on(...prefixes: string[]): Observable<LiveEvent> {
    return this.events$.pipe(filter((event) => !this.paused() && prefixes.some((prefix) => event.type.startsWith(prefix))));
  }

  /** The page finished catching up after `stream.reload`. */
  caughtUp(): void {
    if (this.state$() === 'reloading') this.state$.set('live');
  }

  private opened(): void {
    this.last.set(new Date());
    this.state$.set('live');
  }

  private received(type: EventType, message: MessageEvent<string>): void {
    this.last.set(new Date());
    if (this.state$() !== 'reloading') this.state$.set('live');
    if (type === 'stream.reload') {
      this.state$.set('reloading');
      this.reloads$.next();
      return;
    }
    let event: CloudEvent;
    try {
      event = JSON.parse(message.data) as CloudEvent;
    } catch {
      return;
    }
    this.events$.next({type, event});
  }

  private setOnline(online: boolean): void {
    this.online = online;
    if (!online) this.state$.set('offline');
    else if (this.state$() === 'offline') this.state$.set(this.source?.readyState === EventSource.OPEN ? 'live' : 'reconnecting');
  }
}
