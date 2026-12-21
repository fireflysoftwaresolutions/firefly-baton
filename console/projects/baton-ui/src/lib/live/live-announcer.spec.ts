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
});
