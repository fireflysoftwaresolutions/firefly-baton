import type {IdentityProvider, IdentityProviderTest, SignInPolicyPreview, SignInSettings} from 'baton-ui';
import {
  contextLine,
  createPayload,
  domainChip,
  formErrors,
  nextStep,
  windowLine,
  requireBlockers,
  secretWords,
  stagedFields,
  stepWords,
  testChip,
  updatePayload,
  wouldLines,
  type ProviderForm,
} from './sign-in-settings-model';

// The test clock: 10:42 in Madrid on Dec 21, 2026.
const NOW = new Date('2026-12-21T09:42:05Z');
const ZONE = 'Europe/Madrid';

const provider = (extra: Partial<IdentityProvider> = {}): IdentityProvider => ({
  id: 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4',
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

const passed = {id: 'ipt_01jfb0q4z6x8n2m4k6h8g0f2d4', of: 'live' as const, state: 'passed' as const, ended_at: '2026-12-21T09:31:00Z'};

describe('the Sign-in page’s next step', () => {
  it('asks to add a provider before there is one', () => {
    expect(nextStep(settings({provider: null}), NOW)).toEqual({kind: 'add', label: 'Add a provider'});
  });

  it('asks for a test while the provider is off and has no passing test to turn on with', () => {
    expect(nextStep(settings(), NOW)).toEqual({kind: 'test', label: 'Test sign-in'});
    const ranOut = provider({last_test: passed, turn_on_until: '2026-12-21T09:40:00Z'});
    expect(nextStep(settings({provider: ranOut}), NOW)).toEqual({kind: 'test', label: 'Test sign-in'});
  });

  it('offers Turn on within 24 hours of a passing test of the live settings', () => {
    const ready = provider({last_test: passed, turn_on_until: '2026-12-22T09:31:00Z'});
    expect(nextStep(settings({provider: ready}), NOW)).toEqual({kind: 'turn-on', label: 'Turn on Acme Entra ID'});
  });

  it('asks to test saved changes first, on or off', () => {
    const staged = provider({status: 'on', staged: {...provider().settings, client_id: 'new-client'}});
    expect(nextStep(settings({provider: staged}), NOW)).toEqual({kind: 'test', label: 'Test the changes'});
  });

  it('has nothing to ask once the provider is on and nothing waits', () => {
    expect(nextStep(settings({provider: provider({status: 'on'})}), NOW)).toBeNull();
  });
});

describe('the Sign-in page’s context line', () => {
  it('says who signs Acme’s people in, in each state', () => {
    expect(contextLine(settings({provider: null}), 'Acme')).toBe('Acme ID signs in everyone at Acme');
    expect(contextLine(settings(), 'Acme')).toBe('Acme ID signs in everyone at Acme; Acme Entra ID is off');
    expect(contextLine(settings({provider: provider({status: 'on'})}), 'Acme')).toBe('Acme Entra ID signs in Acme’s people; Acme ID still works');
    const required = settings({
      provider: provider({status: 'on'}),
      policy: {required: true, break_glass_admins: [{id: 'mbr_omar', display_name: 'Omar Haddad'}], suspend_after_days: 7, version: 2, required_since: '2026-12-20T09:00:00Z'},
    });
    expect(contextLine(required, 'Acme')).toBe('Only Acme Entra ID signs in Acme’s people, besides 1 break-glass admin');
  });
});

describe('a client secret, as baton shows it', () => {
  it('names its last 4 characters and its end date, never the secret', () => {
    expect(secretWords(provider().settings.client_secret, NOW, ZONE)).toBe('Ends in Q7x2; it expires on Mar 1, 2027');
    expect(secretWords({last4: 'Q7x2', ends_on: null, set_at: '2026-12-01T09:00:00Z', ending: false}, NOW, ZONE)).toBe('Ends in Q7x2; no end date given');
  });

  it('says when it ends soon or has ended, so sign-in does not stop by surprise', () => {
    expect(secretWords({last4: 'Q7x2', ends_on: '2027-01-10', set_at: '2026-12-01T09:00:00Z', ending: true}, NOW, ZONE)).toBe('Ends in Q7x2; it expires on Jan 10, 2027, in 20 days');
    expect(secretWords({last4: 'Q7x2', ends_on: '2026-12-20', set_at: '2026-12-01T09:00:00Z', ending: true}, NOW, ZONE)).toBe('Ends in Q7x2; it expired on Dec 20, 2026, so sign-in through it fails');
  });
});

describe('saved changes that wait for a test', () => {
  it('names the settings that differ from the live ones, with a new secret', () => {
    const live = provider().settings;
    const staged = provider({staged: {...live, client_id: 'new-client', client_secret: {...live.client_secret, last4: 'Zz90', set_at: '2026-12-21T09:30:00Z'}}});
    expect(stagedFields(staged)).toEqual(['the client id', 'the client secret']);
    expect(stagedFields(provider())).toEqual([]);
  });
});

describe('a test sign-in, as the page tells it', () => {
  it('names each step by what baton did, with the provider in the sign-in step', () => {
    expect(['discovery', 'keys', 'sign_in', 'token', 'id_token', 'claims'].map((step) => stepWords(step as never, 'Acme Entra ID'))).toEqual([
      'Read the discovery document',
      'Read the signing keys',
      'Sign in at Acme Entra ID',
      'Exchange the code for tokens',
      'Check the ID token',
      'Check what Acme Entra ID sent',
    ]);
  });

  it('shows the test’s state as a word with its icon, never color alone', () => {
    expect(testChip('waiting_for_sign_in')).toEqual({group: 'steps', state: 'pending', label: 'Waiting for your sign-in'});
    expect(testChip('passed')).toEqual({group: 'results', state: 'passed', label: 'Passed'});
    expect(testChip('failed')).toEqual({group: 'results', state: 'failed', label: 'Failed'});
    expect(testChip('expired')).toEqual({group: 'requests', state: 'expired', label: 'Ran out'});
  });

  const test = (would: IdentityProviderTest['would']): IdentityProviderTest => ({
    id: 'ipt_01jfb0q4z6x8n2m4k6h8g0f2d4',
    provider: 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4',
    of: 'live',
    state: 'passed',
    steps: [],
    would,
    started_by: {id: 'mbr_lea', display_name: 'Lea Park'},
    started_at: '2026-12-21T09:30:00Z',
  });

  it('names the member a sign-in with that account would reach, and says the test linked nobody (D320)', () => {
    const lines = wouldLines(test({link_to: {id: 'mbr_lea', display_name: 'Lea Park'}, join: null, teams: [{team: {id: 'team_payments', name: 'Payments'}, role: 'member'}]}), 'Acme');
    expect(lines).toEqual(['Signs in as Lea Park, the member this account is linked to.', 'Teams from groups: Payments as member.', 'The test signed nobody in and linked nobody.']);
  });

  it('says how an account without a member would join, or that it joins nobody', () => {
    expect(wouldLines(test({link_to: null, join: 'domain', teams: []}), 'Acme')[0]).toBe('Joins Acme as a new member, through a verified domain that lets people join.');
    expect(wouldLines(test({link_to: null, join: 'invitation', teams: []}), 'Acme')[0]).toBe('Joins Acme as a new member, through an invitation to this email.');
    expect(wouldLines(test({link_to: null, join: 'group', teams: []}), 'Acme')[0]).toBe('Joins Acme as a new member, through a mapped group.');
    // D352: an account with the verified email of a member who signs in another way would be refused (link-required).
    expect(wouldLines(test({link_to: null, join: 'link_required', teams: []}), 'Acme')[0]).toBe(
      'Would be refused: an Acme member already has this account’s verified email, so it would read “Ask an Acme admin for a link.” Send that member a link instead.',
    );
    expect(wouldLines(test({link_to: null, join: 'nobody', teams: []}), 'Acme')).toEqual([
      'Joins nobody: nothing lets this account into Acme, so it would read “Ask an Acme admin for an invitation.”',
      'No team changes: no mapped group arrived.',
      'The test signed nobody in and linked nobody.',
    ]);
  });
});

describe('a verified domain’s state', () => {
  it('reads as a word with its icon for each state', () => {
    expect(domainChip('pending')).toEqual({group: 'steps', state: 'pending', label: 'Waiting for the record'});
    expect(domainChip('verified')).toEqual({group: 'results', state: 'passed', label: 'Verified'});
    expect(domainChip('failing')).toEqual({group: 'results', state: 'partial', label: 'Record missing'});
    expect(domainChip('lapsed')).toEqual({group: 'claims', state: 'expired', label: 'Lapsed'});
  });
});

describe('the provider form', () => {
  const form = (extra: Partial<ProviderForm> = {}): ProviderForm => ({
    kind: 'entra_id',
    name: 'Acme Entra ID',
    tenant_id: '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f',
    workspace_domain: '',
    issuer: '',
    client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
    client_secret: 's3cret-value-Q7x2',
    client_secret_ends_on: '2027-03-01',
    groups_from: 'groups',
    groups_claim: 'groups',
    reason: 'Acme signs in with Entra ID from January',
    ...extra,
  });

  it('asks for what each kind needs, and refuses tenants Entra ID shares between organizations', () => {
    expect(formErrors(form(), 'create')).toEqual({});
    expect(formErrors(form({tenant_id: 'common'}), 'create')).toEqual({tenant_id: 'Use your own directory id: common, organizations and consumers sign in people of any organization.'});
    expect(formErrors(form({tenant_id: '9188040d-6c67-4c5b-b112-36a304b66dad'}), 'create')).toEqual({tenant_id: 'This is the tenant of personal Microsoft accounts. Use your organization’s directory id.'});
    expect(formErrors(form({tenant_id: 'acme'}), 'create')).toEqual({tenant_id: 'A directory id looks like 0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f.'});
    expect(formErrors(form({kind: 'google_workspace', tenant_id: '', workspace_domain: 'acme'}), 'create')).toEqual({workspace_domain: 'Write the domain your Workspace accounts use, such as acme.example.'});
    expect(formErrors(form({kind: 'oidc', tenant_id: '', issuer: 'id.acme.example'}), 'create')).toEqual({issuer: 'Write the issuer as an address that starts with https://.'});
    // The reason is asked by the dialog that confirms the change, so the form does not check it.
    expect(formErrors(form({client_secret: '', reason: ''}), 'create')).toEqual({client_secret: 'Paste the client secret.'});
  });

  it('keeps the secret when the admin leaves it empty while changing settings', () => {
    expect(formErrors(form({client_secret: ''}), 'change')).toEqual({});
  });

  it('sends only the fields of the chosen kind when adding a provider', () => {
    expect(createPayload(form({workspace_domain: 'stale.example', issuer: 'https://stale.example'}))).toEqual({
      kind: 'entra_id',
      name: 'Acme Entra ID',
      tenant_id: '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f',
      client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
      client_secret: 's3cret-value-Q7x2',
      client_secret_ends_on: '2027-03-01',
      groups_from: 'groups',
      reason: 'Acme signs in with Entra ID from January',
    });
    expect(createPayload(form({kind: 'oidc', tenant_id: '', issuer: 'https://id.acme.example/realms/acme', groups_from: 'claim', groups_claim: 'teams'}))).toEqual({
      kind: 'oidc',
      name: 'Acme Entra ID',
      issuer: 'https://id.acme.example/realms/acme',
      client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
      client_secret: 's3cret-value-Q7x2',
      client_secret_ends_on: '2027-03-01',
      groups_from: 'claim',
      groups_claim: 'teams',
      reason: 'Acme signs in with Entra ID from January',
    });
    expect(createPayload(form({kind: 'google_workspace', tenant_id: '', workspace_domain: 'Acme.Example', client_secret_ends_on: ''}))).toEqual({
      kind: 'google_workspace',
      name: 'Acme Entra ID',
      workspace_domain: 'acme.example',
      client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
      client_secret: 's3cret-value-Q7x2',
      client_secret_ends_on: null,
      groups_from: 'none',
      reason: 'Acme signs in with Entra ID from January',
    });
  });

  it('sends only what changed, and the secret only when a new one was pasted', () => {
    const live = provider();
    expect(updatePayload(form({client_secret: '', name: 'Acme Microsoft'}), live)).toEqual({name: 'Acme Microsoft', reason: 'Acme signs in with Entra ID from January'});
    expect(updatePayload(form({client_secret: 'new-secret-Zz90', groups_from: 'roles'}), live)).toEqual({client_secret: 'new-secret-Zz90', groups_from: 'roles', reason: 'Acme signs in with Entra ID from January'});
  });
});

describe('a new suspension window', () => {
  const preview = (extra: Partial<SignInPolicyPreview> = {}): SignInPolicyPreview => ({suspend_after_days: 3, stopped_at_once: 0, warned_at_once: 0, members: [], ...extra});
  const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
  const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
  const shorter = {saved: 14, chosen: 3, on: true, provider: 'Entra ID'};

  it('says how many members a shorter window stops at once, by name, and who gets the notice, before the admin saves it (AC-398)', () => {
    expect(windowLine({...shorter, preview: preview({stopped_at_once: 2, warned_at_once: 1, members: [ben, raj]}), failed: false})).toEqual({
      text: 'A 3-day window stops 2 members’ agents and devices at once: Ben Okafor and Raj Mehta. 1 more member gets the 2-day notice.',
      retry: false,
      ready: true,
    });
    expect(windowLine({...shorter, chosen: 1, preview: preview({suspend_after_days: 1, stopped_at_once: 1, members: [ben]}), failed: false}).text).toBe('A 1-day window stops 1 member’s agents and devices at once: Ben Okafor.');
  });

  it('names 20 and counts the rest past 20 members (AC-409)', () => {
    const twenty = Array.from({length: 20}, (_, index) => ({id: `mbr_${index}`, display_name: `Member ${String(index + 1).padStart(2, '0')}`}));
    const line = windowLine({...shorter, preview: preview({stopped_at_once: 26, members: twenty}), failed: false}).text!;
    expect(line.startsWith('A 3-day window stops 26 members’ agents and devices at once: Member 01, Member 02,')).toBe(true);
    expect(line.endsWith('Member 19, Member 20 and 6 more.')).toBe(true);
  });

  it('says a shorter window that stops nobody, and who gets the 2-day notice (AC-408)', () => {
    expect(windowLine({...shorter, preview: preview({warned_at_once: 1}), failed: false}).text).toBe('Stops nobody at once; 1 member gets the 2-day notice');
    expect(windowLine({...shorter, preview: preview({warned_at_once: 3}), failed: false}).text).toBe('Stops nobody at once; 3 members get the 2-day notice');
    expect(windowLine({...shorter, preview: preview(), failed: false}).text).toBe('Stops nobody at once');
  });

  it('says a window stops nobody while the provider is off, and nothing for a longer window (AC-407, AC-410)', () => {
    expect(windowLine({...shorter, on: false, provider: 'Google Workspace', preview: null, failed: false})).toEqual({text: 'This window stops nobody now: Google Workspace is off', retry: false, ready: true});
    expect(windowLine({...shorter, chosen: 21, preview: null, failed: false})).toEqual({text: null, retry: false, ready: true});
  });

  it('keeps Save unavailable until the count of a shorter window shows, with Try again when it fails (AC-411)', () => {
    expect(windowLine({...shorter, preview: null, failed: false})).toEqual({text: null, retry: false, ready: false});
    expect(windowLine({...shorter, preview: null, failed: true})).toEqual({text: 'baton could not count who this stops. Nothing is saved.', retry: true, ready: false});
    // A count of another window than the one shown does not count.
    expect(windowLine({...shorter, chosen: 5, preview: preview(), failed: false}).ready).toBe(false);
  });
});

describe('requiring the provider', () => {
  const omar = [{id: 'mbr_omar', display_name: 'Omar Haddad'}];

  it('names each reason it cannot be required yet', () => {
    expect(requireBlockers(settings(), omar, {id: 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4', kind: 'entra_id', name: 'Acme Entra ID'})).toEqual(['Turn Acme Entra ID on first.']);
    const on = settings({provider: provider({status: 'on'})});
    expect(requireBlockers(on, [], {id: null, kind: 'deployment', name: 'Acme ID'})).toEqual([
      'Choose 1 or 2 break-glass admins.',
      'You signed in with Acme ID. Sign in with Acme Entra ID to require it, so you know it works for you.',
    ]);
    expect(requireBlockers(on, omar, {id: 'idp_01jfb0q4z6x8n2m4k6h8g0f2d4', kind: 'entra_id', name: 'Acme Entra ID'})).toEqual([]);
  });
});
