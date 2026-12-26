import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {Toasts, type IdentityProvider, type IdentityProviderTest, type Me, type Member, type SignInSettings} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {OPEN_TEST_WINDOW, SignInSettingsPage} from './sign-in-settings';

const PROVIDER = 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4';
const TEST = 'ipt_01jfb0q4z6x8n2m4k6h8g0f2d4';
const provider = (extra: Partial<IdentityProvider> = {}): IdentityProvider => ({
  id: PROVIDER,
  kind: 'entra_id',
  name: 'Acme Entra ID',
  status: 'off',
  settings: {
    issuer: 'https://login.microsoftonline.com/0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f/v2.0',
    tenant_id: '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f',
    client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
    client_secret: {last4: 'Q7x2', ends_on: '2027-03-01', set_at: '2026-12-01T09:00:00Z', ending: false},
    groups_from: 'groups',
  },
  staged: null,
  last_test: null,
  callback_uri: 'https://baton.acme.example/auth/callback',
  created_at: '2026-12-01T09:00:00Z',
  version: 3,
  ...extra,
});
const settings = (extra: Partial<SignInSettings> = {}): SignInSettings => ({
  policy: {required: false, break_glass_admins: [], suspend_after_days: 7, version: 1, required_since: null},
  provider: provider(),
  deployment_provider: {id: null, kind: 'deployment', name: 'Acme ID'},
  domains: [],
  callback_uri: 'https://baton.acme.example/auth/callback',
  notices: [],
  version: 1,
  ...extra,
});
const waiting: IdentityProviderTest = {
  id: TEST,
  provider: PROVIDER,
  of: 'live',
  state: 'waiting_for_sign_in',
  authorization_url: 'https://login.microsoftonline.com/0f6a3c52/oauth2/v2.0/authorize?prompt=login',
  steps: [
    {step: 'discovery', outcome: 'passed'},
    {step: 'keys', outcome: 'passed'},
  ],
  started_by: {id: 'mbr_lea', display_name: 'Lea Park'},
  started_at: '2026-12-21T09:42:05Z',
};

/** A made-up client secret, built at run time so no scanner reads it as a credential. */
const SECRET = ['fixture', 'only', 'not', 'a', 'secret'].join('-');

/** The test window the page opens blank in the click, then points at the provider. */
const opened = {closed: false, opener: window as Window | null, location: {href: 'about:blank'}, close: () => undefined};

interface Served {
  settings: SignInSettings | {status: number};
  test?: IdentityProviderTest;
  posts: {url: string; body: unknown; headers: Record<string, string | null>}[];
  /** The next write answers 412: someone else saved first. */
  stale?: boolean;
  /** The active members, a page per cursor: the first without one, then cursor `c1`, `c2`… */
  members?: Member[][];
  reads?: string[];
}

async function serve(fixture: ComponentFixture<SignInSettingsPage>, served: Served): Promise<void> {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method !== 'GET') {
        served.posts.push({url, body: request.request.body, headers: {csrf: request.request.headers.get('X-Baton-CSRF'), key: request.request.headers.get('Idempotency-Key'), ifMatch: request.request.headers.get('If-Match')}});
        if (served.stale) {
          served.stale = false;
          request.flush({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale version', status: 412}, {status: 412, statusText: 'Precondition Failed'});
        } else if (url.endsWith(':test')) request.flush(waiting, {status: 201, statusText: 'Created'});
        else if (url === '/v1/organization/identity-providers') request.flush(provider({kind: 'google_workspace', name: 'Acme Google'}), {status: 201, statusText: 'Created'});
        else request.flush({});
      } else if (url === '/v1/organization/sign-in') {
        if ('status' in served.settings) request.flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: 403}, {status: 403, statusText: 'Forbidden'});
        else request.flush(served.settings, {headers: {ETag: '"1"'}});
      } else if (url === '/v1/members' && served.members) {
        served.reads?.push(request.request.urlWithParams);
        const page = Number(request.request.params.get('cursor')?.slice(1) ?? 0);
        request.flush({items: served.members[page], next_cursor: page + 1 < served.members.length ? `c${page + 1}` : null});
      } else if (url.includes('/tests/')) request.flush(served.test ?? waiting);
      else if (url.endsWith('/group-mappings')) request.flush({items: [], groups_supported: true, version: 1});
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(served: Served, role: 'admin' | 'member' = 'admin') {
  opened.location.href = 'about:blank';
  opened.opener = window;
  TestBed.configureTestingModule({providers: [...consoleProviders(), {provide: OPEN_TEST_WINDOW, useValue: () => opened}]});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  const reader: Me = me(role);
  // A fresh sign-in through the provider: admin writes need one under 15 minutes old (R16.9).
  reader.principal.admin_until = role === 'admin' ? '2026-12-21T09:55:00Z' : null;
  reader.principal.signed_in_at = '2026-12-21T09:40:00Z';
  answer('/v1/me', reader);
  await signedIn;
  const fixture = TestBed.createComponent(SignInSettingsPage);
  await serve(fixture, served);
  return {fixture, element: fixture.nativeElement as HTMLElement};
}

const button = (element: Element, name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === name);

describe('SignInSettingsPage', () => {
  it('with no provider yet, says who signs everyone in and offers to add one as the page’s one primary action', async () => {
    const {element} = await render({settings: settings({provider: null}), posts: []});
    expect(visibleText(element.querySelector('h1'))).toBe('Sign-in');
    expect(visibleText(element.querySelector('.page-head .context, header .context'))).toBe('Acme ID signs in everyone at Acme');
    expect([...element.querySelectorAll('.btn.primary')].map((one) => visibleText(one))).toEqual(['Add a provider']);
    expect(visibleText(element.querySelector('bt-empty h2'))).toBe('Sign Acme’s people in through your own provider');
    await expectNoAxeViolations(element);
  });

  it('adds a Google Workspace provider with only its own fields, after the reason the dialog asks for', async () => {
    const served: Served = {settings: settings({provider: null}), posts: []};
    const {fixture, element} = await render(served);
    await userEvent.click(button(element, 'Add a provider')!);
    await userEvent.click(element.querySelector('input[name="sp-kind"][value="google_workspace"]')!);
    await fixture.whenStable();
    expect(element.querySelector('#sp-tenant_id')).toBeNull();
    // Nothing typed yet: the first field with a problem says so and takes focus.
    await userEvent.click(button(element, 'Add the provider')!);
    await fixture.whenStable();
    expect(visibleText(element.querySelector('#sp-domain-error'))).toBe('Write the domain your Workspace accounts use, such as acme.example.');
    expect(document.activeElement?.id).toBe('sp-workspace_domain');
    await userEvent.type(element.querySelector('#sp-workspace_domain')!, 'acme.example');
    await userEvent.type(element.querySelector('#sp-client_id')!, '204881-acme.apps.googleusercontent.com');
    await userEvent.type(element.querySelector('#sp-client_secret')!, SECRET);
    await userEvent.click(button(element, 'Add the provider')!);
    await fixture.whenStable();
    const dialog = element.querySelector<HTMLDialogElement>('bt-reason-dialog dialog')!;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Add Acme Google?');
    await userEvent.type(dialog.querySelector('textarea')!, 'Acme moves to Google Workspace sign-in');
    await userEvent.click(button(dialog, 'Add the provider')!);
    await serve(fixture, served);
    const post = served.posts.find((one) => one.url === '/v1/organization/identity-providers')!;
    expect(post.body).toEqual({
      kind: 'google_workspace',
      name: 'Acme Google',
      workspace_domain: 'acme.example',
      client_id: '204881-acme.apps.googleusercontent.com',
      client_secret: SECRET,
      client_secret_ends_on: null,
      groups_from: 'none',
      reason: 'Acme moves to Google Workspace sign-in',
    });
    expect(post.headers['csrf']).toBe('csrf-test');
    expect(TestBed.inject(Toasts).message()?.text).toBe('Acme Google added. Test it next.');
  });

  it('shows the provider’s settings with the secret by its last 4 characters only, and the redirect address to copy', async () => {
    const {element} = await render({settings: settings(), posts: []});
    const facts = [...element.querySelectorAll('.card .facts dt')].map((term) => `${visibleText(term)}: ${visibleText(term.nextElementSibling)}`);
    expect(facts).toContain('Client secret: Ends in Q7x2; it expires on Mar 1, 2027');
    expect(facts).toContain('Last test: Never tested');
    expect(element.textContent).not.toContain('s3cret');
    expect(element.querySelector('.card bt-copy-value code')?.textContent).toBe('https://baton.acme.example/auth/callback');
  });

  it('tests sign-in in a window it opens at once, then shows each step with baton’s words and the provider’s code', async () => {
    const served: Served = {settings: settings(), posts: []};
    const {fixture, element} = await render(served);
    expect([...element.querySelectorAll('.btn.primary')].map((one) => visibleText(one))).toEqual(['Test sign-in']);
    await userEvent.click(button(element, 'Test sign-in')!);
    await serve(fixture, served);
    expect(served.posts.map((one) => one.url)).toEqual([`/v1/organization/identity-providers/${PROVIDER}:test`]);
    expect(opened.location.href).toBe(waiting.authorization_url);
    // The provider's page cannot reach back into the console's tab.
    expect(opened.opener).toBeNull();
    expect(visibleText(element.querySelector('.test-card [role="status"]'))).toBe('Sign in at Acme Entra ID in the window that opened. This page shows the result as soon as you finish.');
    // The test window's page tells this tab when the test ended; the page reads the result then.
    served.test = {
      ...waiting,
      state: 'failed',
      authorization_url: null,
      steps: [...waiting.steps, {step: 'sign_in', outcome: 'passed'}, {step: 'token', outcome: 'failed', message: 'Entra ID refused the client secret. Check the secret in Acme’s app registration.', provider_code: 'invalid_client'}, {step: 'id_token', outcome: 'skipped'}],
      ended_at: '2026-12-21T09:43:00Z',
    };
    const channel = new BroadcastChannel('baton-provider-test');
    channel.postMessage({test: TEST});
    channel.close();
    const steps = () => [...element.querySelectorAll('.test-card ol.steps li')].map((step) => visibleText(step));
    await expect
      .poll(async () => {
        await serve(fixture, served);
        return steps().length;
      })
      .toBe(5);
    expect(steps()[3]).toBe('Failed Exchange the code for tokens Entra ID refused the client secret. Check the secret in Acme’s app registration. The provider’s code: invalid_client');
    expect(steps()[4]).toBe('Not run Check the ID token');
    await expectNoAxeViolations(element);
  });

  it('after a passing test, says what a sign-in with that account would do, and offers Turn on', async () => {
    const passed: IdentityProviderTest = {
      ...waiting,
      state: 'passed',
      authorization_url: null,
      steps: (['discovery', 'keys', 'sign_in', 'token', 'id_token', 'claims'] as const).map((step) => ({step, outcome: 'passed' as const})),
      arrived: {issuer: provider().settings.issuer, subject: '7a1b2c3d-0000-4000-8000-0000000000aa', email: 'lea@acme.example', email_verified: true, name: 'Lea Park', groups: ['1b2c3d4e-0000-4000-8000-00000000a001']},
      would: {link_to: {id: 'mbr_lea', display_name: 'Lea Park'}, join: null, teams: [{team: {id: 'team_payments', name: 'Payments'}, role: 'member'}]},
      ended_at: '2026-12-21T09:41:00Z',
    };
    const ready = settings({provider: provider({last_test: {id: TEST, of: 'live', state: 'passed', ended_at: '2026-12-21T09:41:00Z'}, turn_on_until: '2026-12-22T09:41:00Z'})});
    const {element} = await render({settings: ready, test: passed, posts: []});
    expect([...element.querySelectorAll('.btn.primary')].map((one) => visibleText(one))).toEqual(['Turn on Acme Entra ID']);
    expect([...element.querySelectorAll('.test-card .said-list li')].map((line) => visibleText(line))).toEqual([
      'Signs in as Lea Park, the member this account is linked to.',
      'Teams from groups: Payments as member.',
      'The test signed nobody in and linked nobody.',
    ]);
  });

  it('offers no Turn off while Acme requires its provider, and says what to change first', async () => {
    const required = settings({
      provider: provider({status: 'on'}),
      policy: {required: true, break_glass_admins: [{id: 'mbr_omar', display_name: 'Omar Haddad'}], suspend_after_days: 7, version: 2, required_since: '2026-12-15T09:00:00Z'},
    });
    const {element} = await render({settings: required, posts: []});
    expect(button(element, 'Turn off…')).toBeUndefined();
    expect(visibleText(element.querySelector('.card .required-note'))).toBe('Acme requires Acme Entra ID, so it cannot be turned off. Stop requiring it in the sign-in rules first.');
  });

  it('when another admin saved first, closes the dialog, shows their change, keeps this admin’s edit, and saves it again with the version read now', async () => {
    const served: Served = {settings: settings(), posts: []};
    const {fixture, element} = await render(served);
    await userEvent.click(button(element, 'Change settings')!);
    await fixture.whenStable();
    const name = element.querySelector<HTMLInputElement>('#sp-name')!;
    await userEvent.clear(name);
    await userEvent.type(name, 'Acme sign-in');
    await userEvent.click(button(element, 'Save the changes')!);
    await fixture.whenStable();
    const why = 'Match the name on the intranet';
    await userEvent.type(element.querySelector('bt-reason-dialog textarea')!, why);
    // Meanwhile another admin set the secret's end date: the provider is at version 4.
    const theirs = provider({version: 4, settings: {...provider().settings, client_secret: {...provider().settings.client_secret, ends_on: '2027-06-01'}}});
    served.settings = settings({provider: theirs});
    served.stale = true;
    await userEvent.click(button(element.querySelector('bt-reason-dialog dialog')!, 'Save the changes')!);
    await serve(fixture, served);
    expect(element.querySelector<HTMLDialogElement>('bt-reason-dialog dialog')?.open ?? false).toBe(false);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Another admin saved a change first, so yours is not saved. The page shows theirs and keeps your edits: check them, then save again.');
    expect(element.querySelector<HTMLInputElement>('#sp-name')!.value).toBe('Acme sign-in');
    expect(element.querySelector<HTMLInputElement>('#sp-client_secret_ends_on')!.value).toBe('2027-06-01');
    await userEvent.click(button(element, 'Save the changes')!);
    await fixture.whenStable();
    await userEvent.type(element.querySelector('bt-reason-dialog textarea')!, why);
    await userEvent.click(button(element.querySelector('bt-reason-dialog dialog')!, 'Save the changes')!);
    await serve(fixture, served);
    const saves = served.posts.filter((one) => one.url === `/v1/organization/identity-providers/${PROVIDER}`);
    expect(saves.map((one) => one.headers['ifMatch'])).toEqual(['"3"', '"4"']);
    // Only this admin's edit goes again: the other admin's end date stays theirs.
    expect(saves[1].body).toEqual({name: 'Acme sign-in', reason: why});
    expect(saves[1].headers['key']).not.toBe(saves[0].headers['key']);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Changes saved.');
  });

  it('reads every active member, page after page, so a break-glass admin past the first page can be chosen and unchosen', async () => {
    const person = (n: number, org_role: Member['org_role'] = 'member'): Member => ({id: `mbr_${n}`, kind: 'person', status: 'active', org_role, display_name: `Member ${String(n).padStart(3, '0')}`, version: 1});
    const first = Array.from({length: 500}, (_, n) => person(n));
    const omar: Member = {...person(500, 'admin'), id: 'mbr_omar', display_name: 'Omar Haddad'};
    const served: Served = {settings: settings({policy: {required: false, break_glass_admins: [{id: 'mbr_omar', display_name: 'Omar Haddad'}], suspend_after_days: 7, version: 1, required_since: null}}), posts: [], members: [first, [omar]], reads: []};
    const {element} = await render(served);
    expect(served.reads).toEqual(['/v1/members?status=active&limit=500', '/v1/members?status=active&limit=500&cursor=c1']);
    const box = [...element.querySelectorAll<HTMLInputElement>('.break-glass input')].find((input) => visibleText(input.closest('label')) === 'Omar Haddad');
    expect(box?.checked).toBe(true);
  });

  it('tells a member that only admins set up sign-in', async () => {
    const {element} = await render({settings: {status: 403}, posts: []}, 'member');
    expect(visibleText(element.querySelector('bt-empty h2'))).toBe('Only Acme admins set up sign-in');
    expect(element.querySelector('.btn.primary')).toBeNull();
  });
});
