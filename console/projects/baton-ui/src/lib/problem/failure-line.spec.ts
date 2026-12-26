import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {FailureLine} from './failure-line';
import {saidFor, type Said} from './said';

const AT = new Date('2026-12-21T09:42:07Z');
const unknown = saidFor({problem: {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500}, requestId: 'req-7c2e91d04a5b3f86', at: AT}, 'fallback');

async function render(said: string | Said | null, quiet = false) {
  const fixture = TestBed.createComponent(FailureLine);
  fixture.componentRef.setInput('said', said);
  if (quiet) fixture.componentRef.setInput('quiet', true);
  await fixture.whenStable();
  return {fixture, host: fixture.nativeElement as HTMLElement};
}

describe('FailureLine', () => {
  it('says a failure the console has no sentence for as an alert, with Copy details after it and outside it', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const {fixture, host} = await render(unknown);
    const alert = host.querySelector<HTMLElement>('[role=alert]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = host.querySelector('button')!;
    expect(visibleText(copy)).toBe('Copy details');
    expect(alert.contains(copy)).toBe(false);
    expect(alert.compareDocumentPosition(copy) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    copy.click();
    await fixture.whenStable();
    expect(writes).toEqual(['type: unavailable\nstatus: 500\ntime: 2026-12-21T09:42:07.000Z\nrequest: req-7c2e91d04a5b3f86']);
    await expectNoAxeViolations(host);
  });

  it('gives Copy details the quiet look inside one part of a page', async () => {
    const {host} = await render(unknown, true);
    expect(host.querySelector('button')!.classList.contains('quiet')).toBe(true);
  });

  it('says a plain sentence, or one the console has words for, with no Copy details', async () => {
    const plain = await render('Write a name of 1 to 120 characters.');
    expect(visibleText(plain.host.querySelector('[role=alert]'))).toBe('Write a name of 1 to 120 characters.');
    expect(plain.host.querySelector('button')).toBeNull();
    const known = await render(saidFor({problem: {type: 'https://baton.firefly.dev/problems/rate-limited', title: 'x', status: 429, retry_after: 20}, requestId: 'req-1', at: AT}, 'fallback'));
    expect(visibleText(known.host.querySelector('[role=alert]'))).toBe('Too many requests. Try again in 20 seconds.');
    expect(known.host.querySelector('button')).toBeNull();
  });

  it('shows nothing without a sentence', async () => {
    const {host} = await render(null);
    expect(host.querySelector('[role=alert]')).toBeNull();
  });
});
