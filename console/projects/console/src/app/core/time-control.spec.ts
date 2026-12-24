import {Component, inject} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {RouterTestingHarness} from '@angular/router/testing';
import {provideFixedClock} from 'baton-ui';
import {TimeControl, parseAsOf} from './time-control';

describe('parseAsOf', () => {
  it('reads a time or a journal position, and nothing else', () => {
    expect(parseAsOf('2026-12-20T16:00:00Z')).toEqual({kind: 'time', at: new Date('2026-12-20T16:00:00Z')});
    expect(parseAsOf('1204330')).toEqual({kind: 'position', position: 1204330});
    expect(parseAsOf('yesterday')).toBeNull();
    expect(parseAsOf('2026-13-45T99:00:00Z')).toBeNull();
    expect(parseAsOf('')).toBeNull();
    expect(parseAsOf(undefined)).toBeNull();
  });
});

@Component({template: `<p>{{ seen }}</p>`})
class Page {
  /** What the time control says while the page is created, before the navigation ends. */
  readonly seen = inject(TimeControl).moment() ?? 'now';
}

describe('TimeControl', () => {
  it('knows the past moment of the first navigation before the page renders, so the banner is in the first paint', async () => {
    TestBed.configureTestingModule({providers: [provideRouter([{path: 'projects/:org/:project/live', component: Page}]), provideFixedClock(new Date('2026-12-21T09:42:00Z'))]});
    TestBed.inject(TimeControl);
    const harness = await RouterTestingHarness.create();
    const page = await harness.navigateByUrl('/projects/acme/eu-fee-launch/live?as_of=2026-12-21T08:00:00Z', Page);
    expect(harness.routeNativeElement?.textContent).toBe('09:00');
    expect(page).toBeTruthy();
  });
});
