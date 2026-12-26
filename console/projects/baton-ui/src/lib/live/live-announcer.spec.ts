import {TestBed} from '@angular/core/testing';
import {LiveAnnouncer} from './live-announcer';
import {LiveRegion} from './live-region';

async function settle() {
  await Promise.resolve();
  await Promise.resolve();
}

describe('LiveAnnouncer', () => {
  afterEach(() => vi.useRealTimers());

  it('speaks what the reader just did at once, in the polite region', async () => {
    const fixture = TestBed.createComponent(LiveRegion);
    TestBed.inject(LiveAnnouncer).announce('Copied. Run it in your terminal.');
    await settle();
    await fixture.whenStable();
    const region: HTMLElement = fixture.nativeElement.querySelector('[aria-live]');
    expect(region.getAttribute('aria-live')).toBe('polite');
    expect(region.textContent).toBe('Copied. Run it in your terminal.');
  });

  it('clears a message that no longer holds, and keeps a newer one', async () => {
    const announcer = TestBed.inject(LiveAnnouncer);
    announcer.announce('Loading baton…');
    await settle();
    announcer.clear('Loading baton…');
    expect(announcer.message()).toBe('');
    // Cleared before it was spoken: it is never spoken.
    announcer.announce('Loading baton…');
    announcer.clear('Loading baton…');
    await settle();
    expect(announcer.message()).toBe('');
    // A newer message stays.
    announcer.announce('Copied.');
    await settle();
    announcer.clear('Loading baton…');
    expect(announcer.message()).toBe('Copied.');
  });

  it('speaks live summaries at most every 10 seconds, keeping only the newest', async () => {
    vi.useFakeTimers();
    const announcer = TestBed.inject(LiveAnnouncer);
    announcer.summarize('Board updated: 1 claim changed.', 0);
    await settle();
    expect(announcer.message()).toBe('Board updated: 1 claim changed.');
    announcer.summarize('Board updated: 2 claims changed.', 3_000);
    announcer.summarize('Board updated: 3 claims changed.', 4_000);
    await settle();
    expect(announcer.message()).toBe('Board updated: 1 claim changed.');
    vi.setSystemTime(10_000);
    vi.advanceTimersByTime(7_000);
    await settle();
    expect(announcer.message()).toBe('Board updated: 3 claims changed.');
  });

  it('keeps the events of summaries it merges, once each, before the newest summary', async () => {
    vi.useFakeTimers();
    const announcer = TestBed.inject(LiveAnnouncer);
    announcer.summarize('Board updated: 1 claim changed.', 0);
    await settle();
    announcer.summarize('Board updated: 2 claims changed.', 3_000, ['A handoff from Lea Park arrived.']);
    announcer.summarize(null, 4_000, ['A handoff from Ana Ruiz arrived.', 'A handoff from Lea Park arrived.']);
    announcer.summarize('Board updated: 4 claims changed.', 5_000);
    vi.setSystemTime(10_000);
    vi.advanceTimersByTime(7_000);
    await settle();
    expect(announcer.message()).toBe('A handoff from Lea Park arrived. A handoff from Ana Ruiz arrived. Board updated: 4 claims changed.');
  });
});
