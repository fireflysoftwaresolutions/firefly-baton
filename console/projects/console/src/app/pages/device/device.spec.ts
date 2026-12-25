import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import type {DeviceApprovalView} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {DevicePage} from './device';

const view = (extra: Partial<DeviceApprovalView> = {}): DeviceApprovalView => ({
  user_code: 'WDJB-MJHT',
  device_name: 'lea-studio',
  platform: 'macos 15 on arm64',
  ip_country: 'Spain',
  created_at: '2026-12-21T09:41:05Z',
  expires_at: '2026-12-21T09:51:05Z',
  reuses_device: null,
  purpose: 'device',
  ...extra,
});

const problem = (slug: string, status: number) => ({type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status});

async function settle(fixture: ComponentFixture<DevicePage>, reply: (request: TestRequest) => void): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) reply(request);
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(code: string | undefined, reply: (request: TestRequest) => void) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const fixture = TestBed.createComponent(DevicePage);
  if (code) fixture.componentRef.setInput('code', code);
  await settle(fixture, reply);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

describe('DevicePage', () => {
  it('shows the code large but speaks it letter by letter, and offers Deny first', async () => {
    const {element} = await render('wdjb-mjht', (request) => request.flush(view()));
    expect(visibleText(element.querySelector('h1'))).toBe('Sign in a device?');
    const code = element.querySelector('.code > [aria-hidden="true"]')!;
    expect(visibleText(code)).toBe('WDJB-MJHT');
    expect(spokenText(element)).toContain('Code W D J B, M J H T');
    const buttons = [...element.querySelectorAll('.actions button')].map((button) => visibleText(button));
    expect(buttons).toEqual(['Deny', 'Approve lea-studio']);
    const facts = [...element.querySelectorAll('.facts dt')].map((term) => `${visibleText(term)}: ${visibleText(term.nextElementSibling)}`);
    expect(facts).toEqual(['Platform: macOS 15 on arm64', 'Asked: 10:41, from Spain', 'Ends: 10:51, in 9 min', 'Account: Lea Park, in Acme']);
    await expectNoAxeViolations(element);
  });

  it('holds the ready page’s parts while the sign-in loads, so the centered column does not move, and says it is loading', async () => {
    const {element} = await render('wdjb-mjht', () => undefined);
    const skeleton = element.querySelector('.stack.skeleton')!;
    expect(skeleton.getAttribute('aria-busy')).toBe('true');
    expect(skeleton.hasAttribute('inert')).toBe(true);
    expect([...skeleton.children].map((one) => one.className || one.tagName.toLowerCase())).toEqual(['page', 'p', 'code', 'field', 'facts', 'actions']);
    expect(element.querySelector('[role="status"]')?.textContent).toBe('Reading the sign-in…');
    http().match(() => true).forEach((request) => request.flush(view()));
  });

  it('records a denial and says so', async () => {
    const posts: unknown[] = [];
    const reply = (request: TestRequest) => {
      if (request.request.method === 'POST') {
        posts.push(request.request.body);
        request.flush(null);
      } else request.flush(view());
    };
    const {fixture, element} = await render('WDJB-MJHT', reply);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.actions button')].find((button) => visibleText(button) === 'Deny')!);
    await settle(fixture, reply);
    expect(posts).toEqual([{user_code: 'WDJB-MJHT', approve: false}]);
    expect(visibleText(element.querySelector('h1'))).toBe('Sign-in denied');
  });

  it('names Deny’s work while baton records it, and holds Approve until baton answers', async () => {
    const held: TestRequest[] = [];
    const reply = (request: TestRequest) => (request.request.method === 'POST' ? held.push(request) : request.flush(view()));
    const {fixture, element} = await render('WDJB-MJHT', reply);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.actions button')].find((button) => visibleText(button) === 'Deny')!);
    await settle(fixture, reply);
    const state = (one: HTMLButtonElement) => [visibleText(one), one.getAttribute('aria-busy'), one.disabled];
    expect([...element.querySelectorAll<HTMLButtonElement>('.actions button')].map(state)).toEqual([
      ['Denying…', 'true', false],
      ['Approve lea-studio', null, true],
    ]);
    held[0].flush(null);
    await settle(fixture, reply);
    expect(visibleText(element.querySelector('h1'))).toBe('Sign-in denied');
  });

  it('keeps the device’s name as sent while baton records the approval: read-only, still focusable, never disabled', async () => {
    const held: TestRequest[] = [];
    const reply = (request: TestRequest) => (request.request.method === 'POST' ? held.push(request) : request.flush(view()));
    const {fixture, element} = await render('WDJB-MJHT', reply);
    const name = element.querySelector<HTMLInputElement>('#device-name')!;
    expect([name.readOnly, name.disabled]).toEqual([false, false]);
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.actions button')].find((button) => visibleText(button) === 'Approve lea-studio')!);
    await settle(fixture, reply);
    expect(held.map((request) => request.request.method)).toEqual(['POST']);
    // While it says Approving…, an edit could not reach baton: the field takes none, and keeps its place in the tab order.
    expect([name.readOnly, name.disabled]).toEqual([true, false]);
    held[0].flush(null);
    await settle(fixture, reply);
  });

  it('asks for the code without one, and keeps a wrong code in the field', async () => {
    const empty = await render(undefined, () => undefined);
    expect(empty.element.querySelector('#code-entry')).not.toBeNull();
    TestBed.resetTestingModule();
    const {element} = await render('WDJB-MJHX', (request) => request.flush(problem('not-found', 404), {status: 404, statusText: 'Not Found'}));
    const field = element.querySelector<HTMLInputElement>('#code-entry')!;
    expect(field.value).toBe('WDJB-MJHX');
    expect(field.getAttribute('aria-invalid')).toBe('true');
    expect(visibleText(element.querySelector(`#${field.getAttribute('aria-describedby')}`))).toBe('No sign-in waits for WDJB-MJHX. Check the code in your terminal.');
    await expectNoAxeViolations(element);
    expect(visibleText(element)).toContain('No sign-in waits for WDJB-MJHX. Check the code in your terminal.');
  });

  it('says when a code expired, is locked or was used', async () => {
    const expired = await render('XPRD-OLDC', (request) => request.flush(view({user_code: 'XPRD-OLDC', expires_at: '2026-12-21T09:40:05Z'})));
    expect(visibleText(expired.element.querySelector('h1'))).toBe('This code ran out');
    expect(visibleText(expired.element)).toContain('It ended at 10:40. Run baton login again for a new one.');
    TestBed.resetTestingModule();
    const locked = await render('LOCK-EDTR', (request) => request.flush(problem('rate-limited', 429), {status: 429, statusText: 'Too Many Requests'}));
    expect(visibleText(locked.element.querySelector('h1'))).toBe('This code is locked');
    TestBed.resetTestingModule();
    const used = await render('USED-CODE', (request) => request.flush(problem('transition-not-allowed', 409), {status: 409, statusText: 'Conflict'}));
    expect(visibleText(used.element.querySelector('h1'))).toBe('This code was already used');
  });

  it('refuses admin rights to a member who is not an admin, names the admins to tell, and offers only Deny', async () => {
    const admin = (id: string, display_name: string, org_role: 'admin' | 'member') => ({id, display_name, org_role, kind: 'person', status: 'active', version: 1});
    const {element} = await render('KRTN-PWQL', (request) =>
      request.request.url.endsWith('/v1/members')
        ? request.flush({items: [admin('mbr_omar', 'Omar Haddad', 'admin'), admin('mbr_ana', 'Ana Ruiz', 'member'), admin('mbr_lea', 'Lea Park', 'admin')], next_cursor: null})
        : request.flush(view({user_code: 'KRTN-PWQL', purpose: 'admin', device_name: 'lea-mbp'})),
    );
    expect(visibleText(element.querySelector('h1'))).toBe('Only Acme admins can approve this');
    expect(visibleText(element)).toContain('If you did not run baton login --admin, tell Lea Park or Omar Haddad, Acme’s admins.');
    expect([...element.querySelectorAll('.actions button')].map((button) => visibleText(button))).toEqual(['Deny']);
  });

  it('says when a code was already used, with the time the request itself reports', async () => {
    const {element} = await render('USED-CODE', (request) => request.flush(view({user_code: 'USED-CODE', state: 'used', used_at: '2026-12-21T09:43:00Z'})));
    expect(visibleText(element.querySelector('h1'))).toBe('This code was already used');
    expect(visibleText(element)).toContain('It signed in a device at 10:43. If that was not you, revoke the device now.');
    expect(element.querySelector('a.btn')?.getAttribute('href')).toBe('/my-agents');
  });
});
