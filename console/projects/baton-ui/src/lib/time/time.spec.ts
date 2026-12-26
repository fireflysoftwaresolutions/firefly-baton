import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Clock, FixedClock, provideFixedClock} from './clock';
import {Time} from './time';

@Component({
  imports: [Time],
  template: `until <bt-time [at]="at()" [relative]="relative()" />`,
})
class Host {
  readonly at = signal('2026-12-21T09:52:00Z');
  readonly relative = signal<boolean | 'only'>(true);
}

describe('Time', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))});
  });

  it('writes the absolute time, then how far away it is, with a machine-readable datetime and a full title', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const time: HTMLTimeElement = fixture.nativeElement.querySelector('time');
    expect(fixture.nativeElement.textContent.trim()).toBe('until 10:52 (in 10 min)');
    expect(time.dateTime).toBe('2026-12-21T09:52:00.000Z');
    expect(time.title).toBe('Monday, December 21, 2026, 10:52 GMT+1');
  });

  it('follows the clock as time passes', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    (TestBed.inject(Clock) as unknown as FixedClock).set(new Date('2026-12-21T10:50:00+01:00'));
    await fixture.whenStable();
    expect(fixture.nativeElement.textContent.trim()).toBe('until 10:52 (in 2 min)');
  });

  it('writes only the relative part when asked', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.relative.set('only');
    fixture.componentInstance.at.set('2026-12-21T09:02:00Z');
    await fixture.whenStable();
    expect(fixture.nativeElement.textContent.trim()).toBe('until 40 min ago');
  });
});
