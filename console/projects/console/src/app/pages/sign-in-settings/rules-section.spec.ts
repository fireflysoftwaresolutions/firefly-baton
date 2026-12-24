import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {userEvent} from 'vitest/browser';
import type {IdentityProvider, Me, Member, SignInSettings} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {RulesSection} from './rules-section';
import {SignInChanges} from './sign-in-changes';

const PROVIDER = 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4';
const provider: IdentityProvider = {
  id: PROVIDER,
  kind: 'entra_id',
  name: 'Acme Entra ID',
  status: 'on',
  settings: {issuer: 'https://login.microsoftonline.com/t/v2.0', tenant_id: '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f', client_id: 'c', client_secret: {last4: 'Q7x2', set_at: '2026-12-01T09:00:00Z', ending: false}, groups_from: 'groups'},
  staged: null,
  last_test: null,
  callback_uri: 'https://baton.acme.example/auth/callback',
  created_at: '2026-12-01T09:00:00Z',
  version: 3,
};
const settings = (extra: Partial<SignInSettings> = {}): SignInSettings => ({
  policy: {required: false, break_glass_admins: [], suspend_after_days: 7, version: 2, required_since: null},
  provider,
  deployment_provider: {id: null, kind: 'deployment', name: 'Acme ID'},
  domains: [],
  callback_uri: 'https://baton.acme.example/auth/callback',
  notices: [],
  version: 5,
  ...extra,
});
const person = (id: string, display_name: string, org_role: Member['org_role']): Member => ({id, kind: 'person', status: 'active', org_role, display_name, version: 1});
const members = [person('mbr_lea', 'Lea Park', 'admin'), person('mbr_omar', 'Omar Haddad', 'admin'), person('mbr_ana', 'Ana Ruiz', 'member')];

@Component({
  imports: [RulesSection],
  providers: [SignInChanges],
  template: `<bt-sign-in-rules [settings]="settings()" [members]="people" />`,
})
class Host {
  readonly settings = signal(settings());
  readonly people = members;
}

async function render(options: {through?: 'provider' | 'deployment'; settings?: SignInSettings} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  const reader: Me = me('admin');
  reader.principal.signed_in_through = options.through === 'deployment' ? {id: null, kind: 'deployment', name: 'Acme ID'} : {id: PROVIDER, kind: 'entra_id', name: 'Acme Entra ID'};
  answer('/v1/me', reader);
  await signedIn;
  const fixture = TestBed.createComponent(Host);
  if (options.settings) fixture.componentInstance.settings.set(options.settings);
  await fixture.whenStable();
  return {fixture, element: fixture.nativeElement as HTMLElement, changes: fixture.debugElement.injector.get(SignInChanges)};
}

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 3; round++) {
    await new Promise((resolve) => setTimeout(resolve, 350));
    await fixture.whenStable();
  }
}

const button = (element: Element, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name);

async function typeWindow(element: HTMLElement, days: string): Promise<void> {
  const field = element.querySelector<HTMLInputElement>('#sp-window')!;
  await userEvent.clear(field);
  await userEvent.type(field, days);
}

describe('RulesSection', () => {
  it('says how many members a shorter window stops before Save is offered, then saves it with the reason and the version (AC-398)', async () => {
    const {fixture, element, changes} = await render();
    await typeWindow(element, '3');
    expect(button(element, 'Save the sign-in rules')?.disabled).toBe(true);
    await settle(fixture);
    const count = http().expectOne((request) => request.url === '/v1/organization/sign-in/policy:preview');
    expect(count.request.params.get('suspend_after_days')).toBe('3');
    count.flush({suspend_after_days: 3, stopped_at_once: 2, warned_at_once: 1, members: [{id: 'mbr_ben', display_name: 'Ben Okafor'}, {id: 'mbr_raj', display_name: 'Raj Mehta'}]});
    await settle(fixture);
    expect(visibleText(element.querySelector('#sp-window-line'))).toBe('A 3-day window stops 2 members’ agents and devices at once: Ben Okafor and Raj Mehta. 1 more member gets the 2-day notice.');
    expect(element.querySelector('#sp-window')!.getAttribute('aria-describedby')).toContain('sp-window-line');
    await userEvent.click(button(element, 'Save the sign-in rules')!);
    const change = changes.asked()!;
    expect(change.heading).toBe('Save the sign-in rules?');
    expect(change.consequences).toContain('A 3-day window stops 2 members’ agents and devices at once: Ben Okafor and Raj Mehta. 1 more member gets the 2-day notice.');
    const sent = firstValueFrom(change.send('Shorter window after the audit', 'key-9'));
    const put = http().expectOne('/v1/organization/sign-in/policy');
    expect(put.request.method).toBe('PUT');
    expect(put.request.headers.get('If-Match')).toBe('"5"');
    expect(put.request.body).toEqual({required: false, break_glass_admins: [], suspend_after_days: 3, reason: 'Shorter window after the audit'});
    put.flush({...settings().policy, suspend_after_days: 3, version: 3});
    await sent;
    await expectNoAxeViolations(element);
  });

  it('keeps the admin’s unsaved rules when the settings are read again, takes another admin’s change of the rest, and saves with the new version', async () => {
    const {fixture, element, changes} = await render();
    const omar = () => [...element.querySelectorAll<HTMLInputElement>('.break-glass input')].find((input) => visibleText(input.closest('label')) === 'Omar Haddad')!;
    await userEvent.click(omar());
    await fixture.whenStable();
    // Another admin lengthened the window meanwhile; the page read the settings again after their save.
    fixture.componentInstance.settings.set(settings({version: 6, policy: {required: false, break_glass_admins: [], suspend_after_days: 10, version: 3, required_since: null}}));
    await fixture.whenStable();
    expect(omar().checked).toBe(true);
    expect(element.querySelector<HTMLInputElement>('#sp-window')!.value).toBe('10');
    expect(visibleText(element.querySelector('.savebar .grow'))).toBe('Not saved: the break-glass admins');
    await userEvent.click(button(element, 'Save the sign-in rules')!);
    void firstValueFrom(changes.asked()!.send('Omar covers the night shift', 'key-4'));
    const put = http().expectOne('/v1/organization/sign-in/policy');
    expect(put.request.headers.get('If-Match')).toBe('"6"');
    expect(put.request.body).toEqual({required: false, break_glass_admins: ['mbr_omar'], suspend_after_days: 10, reason: 'Omar covers the night shift'});
  });

  it('keeps Save unavailable while the count does not load, and offers Try again (AC-411)', async () => {
    const {fixture, element} = await render();
    await typeWindow(element, '3');
    await settle(fixture);
    http()
      .expectOne((request) => request.url === '/v1/organization/sign-in/policy:preview')
      .flush({type: 'https://baton.firefly.dev/problems/unavailable', title: 'unavailable', status: 503}, {status: 503, statusText: 'Unavailable'});
    await settle(fixture);
    expect(visibleText(element.querySelector('#sp-window-line'))).toBe('baton could not count who this stops. Nothing is saved.');
    expect(button(element, 'Save the sign-in rules')?.disabled).toBe(true);
    await userEvent.click(button(element, 'Try again')!);
    http().expectOne((request) => request.url === '/v1/organization/sign-in/policy:preview').flush({suspend_after_days: 3, stopped_at_once: 0, warned_at_once: 0, members: []});
    await settle(fixture);
    expect(visibleText(element.querySelector('#sp-window-line'))).toBe('Stops nobody at once');
    expect(button(element, 'Save the sign-in rules')?.disabled).toBe(false);
  });

  it('keeps Only Acme Entra ID off and says why while the admin signed in with Acme ID and chose no break-glass admin', async () => {
    const {element} = await render({through: 'deployment'});
    const only = element.querySelector<HTMLInputElement>('input[name="sp-required"][value="required"]')!;
    expect(only.disabled).toBe(true);
    expect([...element.querySelectorAll('#sp-required-why li')].map((line) => visibleText(line))).toEqual([
      'Choose 1 or 2 break-glass admins.',
      'You signed in with Acme ID. Sign in with Acme Entra ID to require it, so you know it works for you.',
    ]);
    // Only admins can be break-glass admins, and at most two.
    expect([...element.querySelectorAll('.break-glass label')].map((label) => visibleText(label))).toEqual(['Lea Park (you)', 'Omar Haddad']);
  });

  it('asks for no count while the provider is off, and says the window stops nobody now (AC-407)', async () => {
    const {fixture, element} = await render({settings: settings({provider: {...provider, status: 'off'}})});
    await typeWindow(element, '3');
    await settle(fixture);
    expect(http().match((request) => request.url === '/v1/organization/sign-in/policy:preview')).toEqual([]);
    expect(visibleText(element.querySelector('#sp-window-line'))).toBe('This window stops nobody now: Entra ID is off');
    expect(button(element, 'Save the sign-in rules')?.disabled).toBe(false);
  });
});
