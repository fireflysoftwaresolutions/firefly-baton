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
    const code = element.querySelector('.code')!;
    expect(code.getAttribute('aria-hidden')).toBe('true');
    expect(visibleText(code)).toBe('WDJB-MJHT');
    expect(spokenText(element)).toContain('Code W D J B, M J H T');
    const buttons = [...element.querySelectorAll('.actions button')].map((button) => visibleText(button));
    expect(buttons).toEqual(['Deny', 'Approve lea-studio']);
    await expectNoAxeViolations(element);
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
    expect(visibleText(element.querySelector('h1'))).toBe('Sign-in denied.');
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
    expect(visibleText(expired.element.querySelector('h1'))).toBe('This code expired');
    TestBed.resetTestingModule();
    const locked = await render('LOCK-EDTR', (request) => request.flush(problem('rate-limited', 429), {status: 429, statusText: 'Too Many Requests'}));
    expect(visibleText(locked.element.querySelector('h1'))).toBe('This code is locked');
    TestBed.resetTestingModule();
    const used = await render('USED-CODE', (request) => request.flush(problem('transition-not-allowed', 409), {status: 409, statusText: 'Conflict'}));
    expect(visibleText(used.element.querySelector('h1'))).toBe('This code was already used');
  });

  it('refuses admin rights to a member who is not an admin, with no approve button', async () => {
    const {element} = await render('KRTN-PWQL', (request) => request.flush(view({user_code: 'KRTN-PWQL', purpose: 'admin', device_name: 'lea-mbp'})));
    expect(visibleText(element.querySelector('h1'))).toBe('Give this terminal admin rights?');
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Only Acme admins can approve this.');
    expect([...element.querySelectorAll('.actions button')].map((button) => visibleText(button))).toEqual(['Deny']);
  });
});
