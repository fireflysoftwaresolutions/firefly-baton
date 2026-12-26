import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {userEvent} from 'vitest/browser';
import type {GroupMappings, IdentityProvider} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {GroupsSection} from './groups-section';
import {SignInChanges} from './sign-in-changes';

const PROVIDER = 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4';
const provider = (kind: IdentityProvider['kind'] = 'entra_id'): IdentityProvider => ({
  id: PROVIDER,
  kind,
  name: kind === 'google_workspace' ? 'Lumen Google' : 'Acme Entra ID',
  status: 'on',
  settings: {issuer: 'https://login.microsoftonline.com/t/v2.0', client_id: 'c', client_secret: {last4: 'Q7x2', set_at: '2026-12-01T09:00:00Z', ending: false}, groups_from: kind === 'google_workspace' ? 'none' : 'groups'},
  staged: null,
  last_test: null,
  callback_uri: 'https://baton.acme.example/auth/callback',
  created_at: '2026-12-01T09:00:00Z',
  version: 3,
});
const mappings: GroupMappings = {
  items: [{id: 'gmp_1', group: '1b2c3d4e-0000-4000-8000-00000000a001', group_name: 'EU research', team: {id: 'team_research', name: 'Research'}, role: 'member'}],
  groups_supported: true,
  version: 4,
};
const teams = [
  {id: 'team_research', name: 'Research', archived: false, version: 1},
  {id: 'team_payments', name: 'Payments', archived: false, version: 1},
];

@Component({imports: [GroupsSection], providers: [SignInChanges], template: `<bt-sign-in-groups [provider]="provider()" />`})
class Host {
  readonly provider = signal(provider());
}

async function render(answerWith: GroupMappings, kind: IdentityProvider['kind'] = 'entra_id') {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.provider.set(provider(kind));
  for (let round = 0; round < 3; round++) {
    await fixture.whenStable();
    answer(`/v1/organization/identity-providers/${PROVIDER}/group-mappings`, answerWith);
    answer('/v1/teams', {items: teams, next_cursor: null});
    await new Promise((resolve) => setTimeout(resolve));
  }
  await fixture.whenStable();
  return {fixture, element: fixture.nativeElement as HTMLElement, changes: fixture.debugElement.injector.get(SignInChanges)};
}

const button = (element: Element, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name || one.getAttribute('aria-label') === name);

describe('GroupsSection', () => {
  it('lists each group with the name the admin gave it, the team and the role it maps to', async () => {
    const {element} = await render(mappings);
    const row = element.querySelector('.mapping')!;
    expect(visibleText(row.querySelector('.group-name'))).toBe('EU research');
    expect(row.querySelector('.group-value')?.textContent).toBe('1b2c3d4e-0000-4000-8000-00000000a001');
    expect(visibleText(row.querySelector('.mapping-team'))).toBe('Research, as member');
    await expectNoAxeViolations(element);
  });

  it('says Google Workspace sends no groups, in baton’s words, and offers no mapping', async () => {
    const {element} = await render({items: [], groups_supported: false, note: 'Google Workspace sends no groups at sign-in, so teams are set in baton.', version: 1}, 'google_workspace');
    expect(visibleText(element.querySelector('.part-lead'))).toBe('Google Workspace sends no groups at sign-in, so teams are set in baton.');
    expect(element.querySelector('#sp-group-value')).toBeNull();
  });

  it('keeps the admin’s unsaved mappings when they are read again, with another admin’s new one, and saves with the new version', async () => {
    const {fixture, element, changes} = await render(mappings);
    await userEvent.click(button(element, 'Remove the mapping of EU research')!);
    await fixture.whenStable();
    // Another admin added a mapping meanwhile; every accepted change of the page reads the mappings again.
    const theirs = {id: 'gm_payments', group: '1b2c3d4e-0000-4000-8000-00000000a009', group_name: 'Payments', team: {id: 'team_payments', name: 'Payments'}, role: 'member' as const};
    changes.saved.update((value) => value + 1);
    await fixture.whenStable();
    answer(`/v1/organization/identity-providers/${PROVIDER}/group-mappings`, {...mappings, items: [...mappings.items, theirs], version: 5});
    answer('/v1/teams', {items: teams, next_cursor: null});
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect([...element.querySelectorAll('.mapping .group-name')].map((name) => visibleText(name))).toEqual(['Payments']);
    expect(visibleText(element.querySelector('.groups .unsaved'))).toBe('1 removed, not saved');
    await userEvent.click(button(element, 'Save the mappings')!);
    void firstValueFrom(changes.asked()!.send('EU research teams are set by hand now', 'key-5'));
    const put = http().expectOne(`/v1/organization/identity-providers/${PROVIDER}/group-mappings`);
    expect(put.request.headers.get('If-Match')).toBe('"5"');
    expect(put.request.body).toEqual({items: [{group: theirs.group, group_name: 'Payments', team: 'team_payments', role: 'member'}], reason: 'EU research teams are set by hand now'});
  });

  it('saves the whole set after adding one and removing another, with the version it read', async () => {
    const {fixture, element, changes} = await render(mappings);
    await userEvent.type(element.querySelector('#sp-group-value')!, '1b2c3d4e-0000-4000-8000-00000000a002');
    await userEvent.type(element.querySelector('#sp-group-name')!, 'Payments leads');
    await userEvent.selectOptions(element.querySelector('#sp-group-team')!, 'team_payments');
    await userEvent.selectOptions(element.querySelector('#sp-group-role')!, 'lead');
    await userEvent.click(button(element, 'Add the mapping')!);
    await userEvent.click(button(element, 'Remove the mapping of EU research')!);
    await fixture.whenStable();
    expect(visibleText(element.querySelector('.groups .unsaved'))).toBe('1 added and 1 removed, not saved');
    await userEvent.click(button(element, 'Save the mappings')!);
    const change = changes.asked()!;
    expect(change.heading).toBe('Save the group mappings?');
    const sent = firstValueFrom(change.send('Payments leads come from Entra ID now', 'key-3'));
    const put = http().expectOne(`/v1/organization/identity-providers/${PROVIDER}/group-mappings`);
    expect(put.request.method).toBe('PUT');
    expect(put.request.headers.get('If-Match')).toBe('"4"');
    expect(put.request.body).toEqual({
      items: [{group: '1b2c3d4e-0000-4000-8000-00000000a002', group_name: 'Payments leads', team: 'team_payments', role: 'lead'}],
      reason: 'Payments leads come from Entra ID now',
    });
    put.flush({...mappings, version: 5});
    await sent;
  });
});
