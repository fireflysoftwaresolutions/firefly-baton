import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import type {Policy, PolicyDocument, Project} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {PolicyPage} from './policy';
import {POLICY_FIELDS} from './policy-model';

const document: PolicyDocument = {
  kinds_needing_claims: ['named', 'item', 'path'],
  enforcement: 'advise',
  lease_minutes: 10,
  max_hold_minutes: 480,
  wait_minutes: 30,
  lock_hours: 8,
  auto_claim: true,
  auto_mode: 'exclusive',
  exempt_paths: ['uv.lock'],
  shared_paths: ['CHANGELOG.md'],
  fail: 'open',
  handoff_window_hours: 16,
  request_due_hours: 24,
  path_case: 'insensitive',
  store_quotes: false,
  connector_claim_lease_minutes: 70,
  approvals: {agent_approvals_for: [], single_member_self_approval: true, plan_approvers: 'maintainers'},
};
const policy: Policy = {
  project: 'prj_eu',
  version: 6,
  document,
  effective: document,
  overrides: ['wait_minutes'],
  created_at: '2026-12-18T09:00:00Z',
  created_by: {member: {id: 'mbr_lea', display_name: 'Lea Park'}, agent: null, device: null, session: null, trust: 'console', at: '2026-12-18T09:00:00Z'},
  reason: {text: 'Shorter wait for the launch week', author: {id: 'mbr_lea', display_name: 'Lea Park'}},
};
const launch = (extra: Partial<Project> = {}) => ({...project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', team_leads: [{id: 'mbr_lea', display_name: 'Lea Park'}]}), ...extra});

@Component({imports: [PolicyPage], template: `<bt-policy-page org="acme" project="eu-fee-launch" />`})
class Host {}

/** Answers the page's reads with `current` as the project's policy, and a save with `current` too. */
async function serve(fixture: {whenStable(): Promise<unknown>}, current: Policy = policy) {
  for (let round = 0; round < 6; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      if (url === '/v1/projects/prj_eu/policy') request.flush(current);
      else if (url === '/v1/policy-defaults') request.flush({...policy, project: null, overrides: []});
      else if (url === '/v1/projects/prj_eu/sources') request.flush([{id: 'b', project: 'prj_eu', path_prefix: '', source: {id: 's', kind: 'git', normalized_url: 'github.com/acme/fee-engine', display_url: 'github.com/acme/fee-engine'}}]);
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

/** `fresh`: the reader signed in less than 15 minutes ago, so a save asks no fresh sign-in. */
async function render(role: 'maintainer' | 'contributor', admin = false, fresh = false) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  const reader = me(admin ? 'admin' : 'member');
  answer('/v1/me', fresh ? {...reader, principal: {...reader.principal, signed_in_at: '2026-12-21T09:40:00Z', recent_sign_in_until: '2026-12-21T09:55:00Z'}} : reader);
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [launch({your_role: role})], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  await serve(fixture);
  return fixture;
}

describe('PolicyPage', () => {
  afterEach(() => {
    window.document.documentElement.style.scrollPaddingBottom = '';
  });

  it('says the version in force and names the one repository the path rules apply to', async () => {
    const element: HTMLElement = (await render('maintainer')).nativeElement;
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Version 6 by Lea Park, Dec 18: “Shorter wait for the launch week”');
    expect(visibleText(element.querySelector('fieldset:nth-of-type(5) .why'))).toBe('These apply only to acme/fee-engine, the project’s one repository.');
    expect(element.querySelector('fieldset:nth-of-type(5) .why .key')?.textContent).toBe('acme/fee-engine');
    expect(element.querySelector('.savebar')).toBeNull();
    await expectNoAxeViolations(element);
  });

  it('pins the save bar with what changed, and keeps focused fields above it until the change is discarded', async () => {
    const fixture = await render('maintainer');
    const element: HTMLElement = fixture.nativeElement;
    await userEvent.click(element.querySelector<HTMLInputElement>('input[name="enforcement"][value="enforce"]')!);
    await fixture.whenStable();
    expect(visibleText(element.querySelector('.savebar .grow'))).toBe('1 change not saved: when two agents want the same part, Warn to Stop.');
    expect(visibleText(element.querySelector('fieldset .unsaved'))).toBe('Not saved: you changed this from Warn to Stop');
    expect(window.document.documentElement.style.scrollPaddingBottom).not.toBe('');
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => visibleText(button) === 'Discard')!);
    await fixture.whenStable();
    expect(element.querySelector('.savebar')).toBeNull();
    expect(window.document.documentElement.style.scrollPaddingBottom).toBe('');
  });

  it('puts focus on the first change in the page once a keyboard save takes the save bar away, never on the page itself', async () => {
    const fixture = await render('maintainer', false, true);
    const element: HTMLElement = fixture.nativeElement;
    const control = (selector: string) => element.querySelector<HTMLInputElement>(selector)!;
    // The later field first: focus goes to the change that comes first in the page, not the last one made.
    await userEvent.click(control('input[name="fail"][value="closed"]'));
    await userEvent.click(control('input[name="enforcement"][value="enforce"]'));
    await fixture.whenStable();
    [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.classList.contains('primary'))!.focus();
    await userEvent.keyboard('{Enter}');
    await fixture.whenStable();
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    await userEvent.type(dialog.querySelector('textarea')!, 'Stop overlapping edits during the launch week');
    dialog.querySelector<HTMLButtonElement>('button[type=submit]')!.focus();
    await userEvent.keyboard('{Enter}');
    const saved = {...document, enforcement: 'enforce', fail: 'closed'} satisfies PolicyDocument;
    await serve(fixture, {...policy, version: 7, document: saved, effective: saved, overrides: ['wait_minutes', 'enforcement', 'fail']});
    expect(dialog.open).toBe(false);
    expect(element.querySelector('.savebar')).toBeNull();
    expect(window.document.activeElement).toBe(control('input[name="enforcement"][value="enforce"]'));
  });

  it('marks the control of every field a save can change, so focus finds any of them after a save', async () => {
    const element: HTMLElement = (await render('maintainer')).nativeElement;
    expect(POLICY_FIELDS.filter((field) => !element.querySelector(`form [data-field="${field}"]`))).toEqual([]);
  });

  it('is read-only for a contributor, naming the maintainers to ask', async () => {
    const element: HTMLElement = (await render('contributor')).nativeElement;
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Maintainers and admins change the policy');
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Ask Lea Park, its maintainer.');
    expect([...element.querySelectorAll('fieldset')].every((fieldset) => (fieldset as HTMLFieldSetElement).disabled)).toBe(true);
  });
});
