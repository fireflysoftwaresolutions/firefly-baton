import {TestBed} from '@angular/core/testing';
import {EVENT_SOURCES, LiveStream, type LiveEvent} from './live-stream';

class FakeSource extends EventTarget {
  static last: FakeSource | null = null;
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    super();
    FakeSource.last = this;
  }
  open(): void {
    this.readyState = 1;
    this.onopen?.();
  }
  fail(closed = false): void {
    this.readyState = closed ? 2 : 0;
    this.onerror?.();
  }
  send(type: string, data: unknown): void {
    this.dispatchEvent(new MessageEvent(`io.firefly.baton.${type}`, {data: JSON.stringify(data)}));
  }
  close(): void {
    this.readyState = 2;
  }
}

describe('LiveStream', () => {
  let live: LiveStream;
  beforeEach(() => {
    TestBed.configureTestingModule({providers: [{provide: EVENT_SOURCES, useValue: (url: string) => new FakeSource(url) as unknown as EventSource}]});
    live = TestBed.inject(LiveStream);
    live.connect();
  });

  it('opens /v1/stream once and is live when it opens', () => {
    const source = FakeSource.last!;
    live.connect();
    expect(FakeSource.last).toBe(source);
    expect(source.url).toBe('/v1/stream');
    expect(live.state()).toBe('connecting');
    source.open();
    expect(live.state()).toBe('live');
    expect(live.lastHeard()).not.toBeNull();
  });

  it('hands out events by type prefix', () => {
    const got: LiveEvent[] = [];
    live.on('claim.').subscribe((event) => got.push(event));
    FakeSource.last!.open();
    FakeSource.last!.send('claim.granted', {id: 'jre_1', type: 'io.firefly.baton.claim.granted'});
    FakeSource.last!.send('session.ended', {id: 'jre_2'});
    expect(got.map((event) => event.type)).toEqual(['claim.granted']);
  });

  it('shows Reconnecting while EventSource retries, and stale until it is back', () => {
    FakeSource.last!.open();
    FakeSource.last!.fail();
    expect(live.state()).toBe('reconnecting');
    expect(live.stale()).toBe(true);
    FakeSource.last!.open();
    expect(live.state()).toBe('live');
  });

  it('catches up when the server says the gap is too old', () => {
    let reloads = 0;
    live.reloads.subscribe(() => reloads++);
    FakeSource.last!.open();
    FakeSource.last!.send('stream.reload', {});
    expect(live.state()).toBe('reloading');
    expect(reloads).toBe(1);
    live.caughtUp();
    expect(live.state()).toBe('live');
  });

  it('is offline when the browser is, and reconnects when it is back', () => {
    FakeSource.last!.open();
    window.dispatchEvent(new Event('offline'));
    expect(live.state()).toBe('offline');
    window.dispatchEvent(new Event('online'));
    expect(live.state()).toBe('live');
  });
});
