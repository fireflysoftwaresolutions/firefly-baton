import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {ToastOutlet, type Me, type Policy, type PolicyDocument} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {OPEN_STEP_UP_WINDOW, STEP_UP_CHANNEL} from '../../core/step-up';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {PolicyPage} from './policy';

// A maintainer's policy change needs a sign-in under 15 minutes old (ADR 0043): the review dialog asks for it in a
// window and saves only when the maintainer confirms after it, with what she typed kept.

const document: PolicyDocument = {
  kinds_needing_claims: ['named', 'item', 'path'],
  enforcement: 'advise',
  lease_minutes: 10,
  max_hold_minutes: 480,
  wait_minutes: 30,
  lock_hours: 8,
  auto_claim: true,
  auto_mode: 'exclusive',
  exempt_paths: [],
  shared_paths: [],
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
  overrides: [],
  created_at: '2026-12-18T09:00:00Z',
  created_by: {member: {id: 'mbr_lea', display_name: 'Lea Park'}, agent: null, device: null, session: null, trust: 'console', at: '2026-12-18T09:00:00Z'},
  reason: {text: 'Shorter wait for the launch week', author: {id: 'mbr_lea', display_name: 'Lea Park'}},
};

/** Lea, a maintainer and no admin, as GET /v1/me answers her: signed in at `signedIn`, fresh until `freshUntil`. */
function lea(signedIn: string, freshUntil: string | null): Me {
  const base = me('member');
  return {...base, principal: {...base.principal, signed_in_at: signedIn, recent_sign_in_until: freshUntil}};
}

@Component({imports: [PolicyPage, ToastOutlet], template: `<bt-policy-page org="acme" project="eu-fee-launch" /><bt-toasts />`})
class Host {}

async function serve(fixture: {whenStable(): Promise<unknown>}, onSave?: (request: TestRequest) => void) {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      const url = request.request.url;
      if (url === '/v1/projects/prj_eu/policy' && request.request.method === 'PUT') onSave?.(request);
      else if (url === '/v1/projects/prj_eu/policy') request.flush(policy);
      else if (url === '/v1/policy-defaults') request.flush({...policy, project: null});
      else if (url === '/v1/projects/prj_eu/sources') request.flush([]);
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

describe('PolicyPage, a fresh sign-in', () => {
  it('asks a maintainer signed in 40 minutes ago to sign in again, keeps her reason, and saves only when she confirms after it (AC-323)', async () => {
    const opened: string[] = [];
    TestBed.configureTestingModule({providers: [...consoleProviders(), {provide: OPEN_STEP_UP_WINDOW, useValue: (url: string) => (opened.push(url), {} as Window)}]});
    const session = TestBed.inject(ConsoleSession);
    const signing = session.load();
    answer('/v1/me', lea('2026-12-21T09:02:05Z', null));
    await signing;
    const projects = TestBed.inject(Projects);
    const loading = projects.load();
    http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: 'maintainer'})], next_cursor: null});
    await loading;
    const fixture = TestBed.createComponent(Host);
    await serve(fixture);
    const element: HTMLElement = fixture.nativeElement;
    const saves = () => http().match((request) => request.method === 'PUT');
    const dialog = () => element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    const saveButton = () => dialog().querySelector<HTMLButtonElement>('button[type=submit]')!;

    // She changes the policy and confirms it in the review, with her reason.
    await userEvent.click(element.querySelector<HTMLInputElement>('input[name="enforcement"][value="enforce"]')!);
    await fixture.whenStable();
    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.classList.contains('primary'))!);
    await fixture.whenStable();
    expect(dialog().open).toBe(true);
    await userEvent.fill(dialog().querySelector('textarea')!, 'Stop overlapping edits during the launch week');
    await fixture.whenStable();
    await userEvent.click(saveButton());
    await fixture.whenStable();

    // Her sign-in is 40 minutes old: the dialog asks her to sign in again, and nothing is saved.
    const stepUp = dialog().querySelector('.step-up')!;
    expect(visibleText(stepUp.querySelector('h2'))).toBe('Sign in again to confirm it is you');
    expect(saves()).toEqual([]);
    await userEvent.click(stepUp.querySelector<HTMLButtonElement>('button.primary')!);
    expect(opened).toEqual(['/auth/login?step_up=true&return_to=%2Fstep-up-done']);

    // The sign-in window comes back: the console reads who she is again, and the dialog returns with her reason.
    const window = new BroadcastChannel(STEP_UP_CHANNEL);
    window.postMessage('done');
    window.close();
    await new Promise((resolve) => setTimeout(resolve, 50));
    answer('/v1/me', lea('2026-12-21T09:42:00Z', '2026-12-21T09:57:00Z'));
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
    expect(dialog().open).toBe(true);
    expect(dialog().querySelector('.step-up')).toBeNull();
    expect(visibleText(dialog().querySelector('.notice'))).toContain('Your reason is kept; check it and save when ready.');
    expect(dialog().querySelector('textarea')!.value).toBe('Stop overlapping edits during the launch week');
    expect(saves()).toEqual([]);

    // Only her confirmation saves it, with her reason, on the version she read.
    await userEvent.click(saveButton());
    let sent: unknown = null;
    await serve(fixture, (request) => {
      sent = request.request.body;
      request.flush({...policy, version: 7});
    });
    expect(sent).toEqual({document: {enforcement: 'enforce'}, base_version: 6, reason: 'Stop overlapping edits during the launch week'});
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('Saved as version 7.');
  });
});
