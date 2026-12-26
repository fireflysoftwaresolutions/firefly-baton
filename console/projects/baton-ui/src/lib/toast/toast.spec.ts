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
    expect(visibleText(region.querySelector('.msg'))).toBe('Claim broken. Ben Okafor holds src/api/users.py now.');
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
    (fixture.nativeElement.querySelector('.toast .btn:not(.icon)') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(ran).toEqual(['devices']);
    expect(fixture.nativeElement.querySelector('.toast')).toBeNull();
  });

  it('offers Undo for an optimistic change, underlined, and puts the change back', async () => {
    const fixture = TestBed.createComponent(ToastOutlet);
    let column = 'In review';
    TestBed.inject(Toasts).undoable('Moved “Desk research” to In review.', () => (column = 'In progress'));
    await fixture.whenStable();
    const undo = fixture.nativeElement.querySelector('.btn.undo') as HTMLButtonElement;
    expect(undo.textContent).toBe('Undo');
    expect(getComputedStyle(undo).textDecorationLine).toBe('underline');
    undo.click();
    expect(column).toBe('In progress');
  });

  it('sits bottom right in a named region', async () => {
    const fixture = TestBed.createComponent(ToastOutlet);
    TestBed.inject(Toasts).show('Released 2 Market size.');
    await fixture.whenStable();
    const region = fixture.nativeElement.querySelector('.toasts') as HTMLElement;
    expect(region.getAttribute('aria-label')).toBe('Notifications');
    expect(getComputedStyle(region).position).toBe('fixed');
    expect(getComputedStyle(region).right).toBe('24px');
  });
});
