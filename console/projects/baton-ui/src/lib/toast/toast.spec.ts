import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {ToastOutlet, Toasts} from './toast';

describe('Toasts', () => {
  afterEach(() => vi.useRealTimers());

  it('shows one toast at a time in a polite status region, the newest replacing the last', async () => {
    const fixture = TestBed.createComponent(ToastOutlet);
    const toasts = TestBed.inject(Toasts);
    toasts.show('Released src/api/**.');
    toasts.show('Claim broken. Ben Okafor holds src/api/users.py now.');
    await fixture.whenStable();
    const region: HTMLElement = fixture.nativeElement.querySelector('[role=status]');
    expect(region.querySelectorAll('.toast').length).toBe(1);
    expect(visibleText(region.querySelector('.text'))).toBe('Claim broken. Ben Okafor holds src/api/users.py now.');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('leaves after 6 seconds, but not while the pointer or focus is on it', async () => {
    vi.useFakeTimers();
    const toasts = TestBed.inject(Toasts);
    toasts.show('Policy saved as version 7.');
    vi.advanceTimersByTime(5_000);
    toasts.pause();
    vi.advanceTimersByTime(20_000);
    expect(toasts.message()?.text).toBe('Policy saved as version 7.');
    toasts.resume();
    vi.advanceTimersByTime(6_000);
    expect(toasts.message()).toBeNull();
  });

  it('runs its action and closes', async () => {
    const fixture = TestBed.createComponent(ToastOutlet);
    const ran: string[] = [];
    TestBed.inject(Toasts).show('Copied.', {label: 'Open devices', run: () => ran.push('devices')});
    await fixture.whenStable();
    (fixture.nativeElement.querySelector('.action') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(ran).toEqual(['devices']);
    expect(fixture.nativeElement.querySelector('.toast')).toBeNull();
  });
});
