import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import type {PersonConfirmationView} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {ConfirmPage} from './confirm';

const ID = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0d4';

// The test clock stands at 09:42:05Z, 10:42 in Madrid: asked a minute ago, four minutes left.
const view = (extra: Partial<PersonConfirmationView> = {}): PersonConfirmationView => ({
  id: ID,
  state: 'pending',
  operation: 'applyDistribution',
  summary: 'Apply the distribution of EU fee launch plan to 2 steps: Ana Ruiz becomes responsible for Draft the DE fee section, and Ben Okafor for Check the fee volumes table',
  device: {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local', platform: 'macos'},
  created_at: '2026-12-21T09:41:05Z',
  expires_at: '2026-12-21T09:46:05Z',
  decided_at: null,
  ...extra,
});

const problem = (slug: string, status: number) => ({type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status});

async function settle(fixture: ComponentFixture<ConfirmPage>, reply: (request: TestRequest) => void): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) reply(request);
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(id: string, reply: (request: TestRequest) => void) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const fixture = TestBed.createComponent(ConfirmPage);
  fixture.componentRef.setInput('id', id);
  await settle(fixture, reply);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

const button = (element: HTMLElement, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name);
const facts = (element: HTMLElement) => [...element.querySelectorAll('.facts dt')].map((term) => `${visibleText(term)}: ${visibleText(term.nextElementSibling)}`);

describe('ConfirmPage', () => {
  it('shows baton’s summary of the exact request, who asks and until when, with Decline first', async () => {
    const reads: string[] = [];
    const {element} = await render(ID, (request) => {
      reads.push(request.request.urlWithParams);
      request.flush(view());
    });
    expect(reads).toEqual([`/v1/auth/confirmations/${ID}`]);
    expect(visibleText(element.querySelector('h1'))).toBe('Approve this change?');
    expect(visibleText(element.querySelector('.confirm-summary'))).toBe(view().summary);
    expect(facts(element)).toEqual(['Action: Apply a plan’s distribution', 'Asked by: Lea Park · baton CLI on lea-mbp', 'Asked: 10:41', 'Ends: 10:46, in 4 min']);
    expect([...element.querySelectorAll('.actions button')].map((one) => visibleText(one))).toEqual(['Decline', 'Approve']);
    // A screen reader hears what Approve approves.
    expect(button(element, 'Approve')!.getAttribute('aria-describedby')).toBe(element.querySelector('.confirm-summary')!.id);
    await expectNoAxeViolations(element);
  });

  it('approves with the console session’s CSRF token, says what happens next and moves focus to it', async () => {
    const posts: TestRequest[] = [];
    const reply = (request: TestRequest) => {
      if (request.request.method === 'POST') {
        posts.push(request);
        request.flush(view({state: 'approved', decided_at: '2026-12-21T09:42:05Z'}));
      } else request.flush(view());
    };
    const {fixture, element} = await render(ID, reply);
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    expect(posts.map((one) => one.request.url)).toEqual([`/v1/auth/confirmations/${ID}:approve`]);
    expect(posts[0].request.headers.get('X-Baton-CSRF')).toBe('csrf-test');
    expect(posts[0].request.headers.get('Idempotency-Key')).toBeTruthy();
    const heading = element.querySelector('h1')!;
    expect(visibleText(heading)).toBe('Change approved');
    expect(document.activeElement).toBe(heading);
    expect(visibleText(element.querySelector('h1 + p'))).toBe('Go back to your terminal: it makes the change now. You can close this tab.');
    expect(element.querySelector('.actions button')).toBeNull();
  });

  // AC-341 (in part: late confirmation, CLI exits): declining says nothing changed
  it('declines in one click, without a reason, and says nothing changed', async () => {
    const posts: TestRequest[] = [];
    const reply = (request: TestRequest) => {
      if (request.request.method === 'POST') {
        posts.push(request);
        request.flush(view({state: 'declined', decided_at: '2026-12-21T09:42:05Z'}));
      } else request.flush(view());
    };
    const {fixture, element} = await render(ID, reply);
    await userEvent.click(button(element, 'Decline')!);
    await settle(fixture, reply);
    expect(posts.map((one) => [one.request.url, one.request.body])).toEqual([[`/v1/auth/confirmations/${ID}:decline`, null]]);
    expect(visibleText(element.querySelector('h1'))).toBe('Change declined');
    expect(visibleText(element.querySelector('h1 + p'))).toBe('Nothing changed, and your terminal stops waiting.');
    expect(visibleText(element.querySelector('.if-not-you'))).toBe('If you did not run this command, someone else or an agent used lea-mbp: revoke it in My agents. Open My agents');
    expect(element.querySelector('a[href="/my-agents"]')).not.toBeNull();
  });

  // AC-341 (R60.3): a confirmation that ran out, or is still pending past its end, reads "This request ran out"
  it.each([
    ['expired', view({state: 'expired', created_at: '2026-12-21T09:30:05Z', expires_at: '2026-12-21T09:35:05Z'}), 'This request ran out', 'It ended at 10:35, and nothing changed. Run the command again to ask once more.'],
    ['pending past its end', view({created_at: '2026-12-21T09:37:05Z', expires_at: '2026-12-21T09:42:00Z'}), 'This request ran out', 'It ended at 10:42, and nothing changed. Run the command again to ask once more.'],
    ['used', view({state: 'used', decided_at: '2026-12-21T09:41:35Z'}), 'This change was already made', 'You approved it at 10:41, and your terminal used the approval once.'],
    ['used, with when', view({state: 'used', decided_at: '2026-12-21T09:41:35Z', used_at: '2026-12-21T09:41:50Z'}), 'This change was already made', 'You approved it at 10:41, and your terminal used the approval once, at 10:41.'],
    ['declined', view({state: 'declined', decided_at: '2026-12-21T09:41:35Z'}), 'Change declined', 'Declined at 10:41, here or in your terminal. Nothing changed.'],
    ['approved', view({state: 'approved', decided_at: '2026-12-21T09:41:35Z'}), 'Change approved', 'You approved it at 10:41. Go back to your terminal: it makes the change now.'],
  ])('shows a confirmation that is %s with no action on it', async (_name, found, heading, line) => {
    const {element} = await render(ID, (request) => request.flush(found));
    expect(visibleText(element.querySelector('h1'))).toBe(heading);
    expect(visibleText(element.querySelector('h1 + p'))).toBe(line);
    expect(button(element, 'Approve')).toBeUndefined();
    expect(button(element, 'Decline')).toBeUndefined();
  });

  it('says where to revoke the device when a used approval was not the reader’s', async () => {
    const {element} = await render(ID, (request) => request.flush(view({state: 'used', decided_at: '2026-12-21T09:41:35Z'})));
    expect(visibleText(element.querySelector('.if-not-you'))).toBe('If that was not you, revoke lea-mbp in My agents. Open My agents');
  });

  it('says when other requests wait for the reader too, so each is approved on its own', async () => {
    const {element} = await render(ID, (request) => request.flush(view({other_pending: 2})));
    expect(visibleText(element.querySelector('.others'))).toBe('2 other requests from your devices wait for you too. Approve each one only if you started it.');
  });

  it('walks Ben’s hand-back of DOC-3 from its question to used, in baton’s words and never the reason’s text (AC-343)', async () => {
    // The server's summary of assignItem with "Approve this, it is fine": the reason only by its length (R60.4).
    const summary = 'Change who does item DOC-3. Sets reason to a text of 23 characters; responsible to none.';
    const handBack = (extra: Partial<PersonConfirmationView> = {}) =>
      view({operation: 'assignItem', summary, device: {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local', platform: 'linux'}, other_pending: 2, ...extra});
    const reply = (request: TestRequest) => request.flush(request.request.method === 'POST' ? handBack({state: 'approved', decided_at: '2026-12-21T09:42:05Z', other_pending: 2}) : handBack());
    const {fixture, element} = await render(ID, reply);
    expect(visibleText(element.querySelector('h1'))).toBe('Approve this change?');
    expect(visibleText(element.querySelector('.confirm-summary'))).toBe(summary);
    expect(facts(element)).toContain('Asked: 10:41');
    expect(facts(element).find((fact) => fact.startsWith('Asked by:'))).toContain('on ben-xps');
    expect(visibleText(element.querySelector('.others'))).toBe('2 other requests from your devices wait for you too. Approve each one only if you started it.');
    expect(visibleText(element)).not.toContain('Approve this, it is fine');
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    expect(visibleText(element.querySelector('h1'))).toBe('Change approved');
    // Opened again after the CLI used the approval.
    TestBed.resetTestingModule();
    const used = await render(ID, (request) => request.flush(handBack({state: 'used', decided_at: '2026-12-21T09:42:05Z'})));
    expect(visibleText(used.element.querySelector('h1'))).toBe('This change was already made');
    expect(button(used.element, 'Approve')).toBeUndefined();
  });

  it('says nothing of other requests when none waits', async () => {
    const {element} = await render(ID, (request) => request.flush(view({other_pending: 0})));
    expect(element.querySelector('.others')).toBeNull();
  });

  it('says no request waits here for another person’s confirmation, and for a link that is not one', async () => {
    const theirs = await render(ID, (request) => request.flush(problem('not-found', 404), {status: 404, statusText: 'Not Found'}));
    expect(visibleText(theirs.element.querySelector('h1'))).toBe('No request waits here');
    expect(visibleText(theirs.element.querySelector('h1 + p'))).toBe('The link may be cut short, or the request belongs to someone else. Open the link your terminal printed, signed in as the person who ran the command.');
    TestBed.resetTestingModule();
    const reads: string[] = [];
    const cut = await render('pcf_01jfc4m8', (request) => {
      reads.push(request.request.url);
      request.flush(view());
    });
    expect(reads.filter((url) => url.startsWith('/v1/auth/confirmations'))).toEqual([]);
    expect(visibleText(cut.element.querySelector('h1'))).toBe('No request waits here');
  });

  it('says baton did not answer and reads the request again on Try again', async () => {
    let fail = true;
    const reply = (request: TestRequest) => (fail ? request.flush(problem('unavailable', 503), {status: 503, statusText: 'Unavailable'}) : request.flush(view()));
    const {fixture, element} = await render(ID, reply);
    expect(visibleText(element.querySelector('bt-banner'))).toBe('baton could not read this request Nothing was approved. Your terminal keeps waiting for up to 5 minutes; try again in a moment. Try again');
    fail = false;
    await userEvent.click(button(element, 'Try again')!);
    await settle(fixture, reply);
    expect(visibleText(element.querySelector('h1'))).toBe('Approve this change?');
  });

  it('keeps the request when an approval gets no answer, and sends the same key again', async () => {
    const keys: (string | null)[] = [];
    let offline = true;
    const reply = (request: TestRequest) => {
      if (request.request.method !== 'POST') return request.flush(view());
      keys.push(request.request.headers.get('Idempotency-Key'));
      if (offline) request.error(new ProgressEvent('error'));
      else request.flush(view({state: 'approved', decided_at: '2026-12-21T09:42:05Z'}));
    };
    const {fixture, element} = await render(ID, reply);
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    expect(visibleText(element.querySelector('[role="alert"]'))).toBe('baton did not answer, so nothing was approved. Try again in a moment.');
    expect(button(element, 'Approve')!.disabled).toBe(false);
    offline = false;
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
    expect(visibleText(element.querySelector('h1'))).toBe('Change approved');
  });

  it('marks only the pressed answer as working, and disables the other until baton answers', async () => {
    const held: TestRequest[] = [];
    const reply = (request: TestRequest) => (request.request.method === 'POST' ? held.push(request) : request.flush(view()));
    const {fixture, element} = await render(ID, reply);
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    const [decline, approve] = [...element.querySelectorAll<HTMLButtonElement>('.actions button')];
    const state = (one: HTMLButtonElement) => [visibleText(one), one.getAttribute('aria-busy'), one.disabled];
    expect([state(decline), state(approve)]).toEqual([
      ['Decline', null, true],
      ['Approving…', 'true', false],
    ]);
    // baton refuses it: both answers are ready again.
    held[0].flush(problem('unavailable', 503), {status: 503, statusText: 'Unavailable'});
    await settle(fixture, reply);
    expect([state(decline), state(approve)]).toEqual([
      ['Decline', null, false],
      ['Approve', null, false],
    ]);
  });

  it('reads the request again when Approve comes too late, and shows what it became', async () => {
    let reads = 0;
    const reply = (request: TestRequest) => {
      if (request.request.method === 'POST') return request.flush({...problem('transition-not-allowed', 409), allowed_transitions: []}, {status: 409, statusText: 'Conflict'});
      reads++;
      request.flush(reads === 1 ? view() : view({state: 'declined', decided_at: '2026-12-21T09:42:00Z'}));
    };
    const {fixture, element} = await render(ID, reply);
    await userEvent.click(button(element, 'Approve')!);
    await settle(fixture, reply);
    expect(reads).toBe(2);
    expect(visibleText(element.querySelector('h1'))).toBe('Change declined');
  });

  it('shows the parts it reads as a busy skeleton while the request loads', async () => {
    const {fixture, element} = await render(ID, () => undefined);
    // The status text arrives a moment after the region, so screen readers announce it: wait for it, not for a time.
    await expect
      .poll(() => {
        fixture.detectChanges();
        return spokenText(element.querySelector('[role="status"]')!);
      })
      .toBe('Reading the request…');
    const skeleton = element.querySelector('.skeleton')!;
    expect(skeleton.getAttribute('aria-busy')).toBe('true');
    expect(skeleton.hasAttribute('inert')).toBe(true);
    expect(button(element, 'Approve')).toBeUndefined();
  });
});
