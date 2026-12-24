// Acme's organization sign-in (ADR 0049, ADR 0051) for the Sign-in page, the link page and the sign-in page's
// routing: Acme's own Microsoft Entra ID tenant beside the deployment's provider, Acme ID. Test data only; the
// tenant, client and record values are fictional.
import type {
  GroupMappings,
  IdentityLink,
  IdentityProvider,
  IdentityProviderTest,
  SignInPolicy,
  SignInPolicyPreview,
  SignInSettings,
  VerifiedDomain,
} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {Scenario} from '../server.ts';
import {NOW, at, members, ref, type Person} from '../world.ts';

export const PROVIDER = 'idp_01jfc4m8k2p6r0t4v8x2z6b0aa';
export const TEST = 'ipt_01jfc4m8k2p6r0t4v8x2z6b0ab';
export const TENANT = '0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f';
// Link ids in the contract's alphabet, told apart by their last two letters.
export const ANA_LINK = 'lnk_01jfc4m8k2p6r0t4v8x2z6b0ac';
export const BEN_LINK = 'lnk_01jfc4m8k2p6r0t4v8x2z6b0ad';
export const TOM_LINK = 'lnk_01jfc4m8k2p6r0t4v8x2z6b0ae';
export const LEA_LINK = 'lnk_01jfc4m8k2p6r0t4v8x2z6b0af';
export const CALLBACK = 'https://baton.acme.example/auth/callback';

export interface SignInWorld {
  settings: SignInSettings;
  mappings: GroupMappings;
  links: IdentityLink[];
  tests: Map<string, IdentityProviderTest>;
  /** Days since each linked member's last accepted sign-in, for previewSignInPolicy (ADR 0051 decision 3). */
  lastSignIn: Partial<Record<Person, number>>;
}

const secret = (ending: boolean) => ({last4: 'Q7x2', ends_on: ending ? '2027-01-10' : '2027-09-01', set_at: '2026-12-01T09:00:00Z', ending});

function provider(status: IdentityProvider['status'], extra: Partial<IdentityProvider> = {}): IdentityProvider {
  return {
    id: PROVIDER,
    kind: 'entra_id',
    name: 'Acme Entra ID',
    status,
    settings: {
      issuer: `https://login.microsoftonline.com/${TENANT}/v2.0`,
      tenant_id: TENANT,
      client_id: '8c1e2f40-7d3b-4a5e-9f60-1b2c3d4e5f60',
      client_secret: secret(status === 'on'),
      groups_from: 'groups',
    },
    staged: null,
    last_test: null,
    callback_uri: CALLBACK,
    turned_on_at: status === 'on' ? '2026-12-01T09:00:00Z' : null,
    created_at: '2026-11-28T09:00:00Z',
    version: 4,
    ...extra,
  };
}

const domain = (id: string, name: string, status: VerifiedDomain['status'], join: boolean, extra: Partial<VerifiedDomain> = {}): VerifiedDomain => ({
  id,
  domain: name,
  status,
  join,
  record: {type: 'TXT', name: `_baton-challenge.${name}`, value: `baton-domain-verification=${id.slice(-6)}4Yq8m2Rk7Tz1Lw9Hc3Vb6Nd0Pf5Xs8Ja`},
  verified_at: status === 'pending' ? null : '2026-12-02T09:00:00Z',
  last_checked_at: '2026-12-21T06:00:00Z',
  failing_since: status === 'failing' ? '2026-12-19T06:00:00Z' : null,
  created_at: '2026-12-01T09:00:00Z',
  version: 2,
});

/** The test Lea ran of the live settings this morning: every step passed, and it names whom a sign-in reaches. */
export function passedTest(of: IdentityProviderTest['of'] = 'live'): IdentityProviderTest {
  return {
    id: TEST,
    provider: PROVIDER,
    of,
    state: 'passed',
    steps: (['discovery', 'keys', 'sign_in', 'token', 'id_token', 'claims'] as const).map((step) => ({step, outcome: 'passed' as const})),
    arrived: {
      issuer: `https://login.microsoftonline.com/${TENANT}/v2.0`,
      subject: '5d1e9c40-2b7a-4f1e-8c3d-9a0b1c2d3e4f',
      email: 'lea@acme.example',
      email_verified: true,
      name: 'Lea Park',
      groups: ['2f6b8c10-0000-4000-8000-0000000000a1', '2f6b8c10-0000-4000-8000-0000000000b2'],
    },
    would: {link_to: ref('lea'), join: null, teams: [{team: {id: 'team_payments', name: 'Payments'}, role: 'lead'}]},
    started_by: ref('lea'),
    started_at: at(-11),
    ended_at: at(-10),
  };
}

function link(id: string, person: Person, state: IdentityLink['state'], extra: Partial<IdentityLink> = {}): IdentityLink {
  return {
    id,
    member: ref(person),
    provider: PROVIDER,
    state,
    url: `https://baton.acme.example/link/${id}`,
    created_by: ref('lea'),
    created_at: '2026-12-18T09:00:00Z',
    expires_at: '2026-12-25T09:00:00Z',
    ...extra,
  };
}

const policy = (extra: Partial<SignInPolicy> = {}): SignInPolicy => ({required: false, break_glass_admins: [], suspend_after_days: 7, version: 3, changed_at: '2026-12-01T09:00:00Z', required_since: null, ...extra});

/** The world of one scenario; scenarios outside sign-in see Acme with its provider on. */
export function signInWorld(scenario: Scenario): SignInWorld {
  const tests = new Map<string, IdentityProviderTest>();
  const mappings: GroupMappings = {
    items: [
      {id: 'gmp_01jfc4m8k2p6r0t4v8x2z6b0ba', group: '2f6b8c10-0000-4000-8000-0000000000a1', group_name: 'Payments team', team: {id: 'team_payments', name: 'Payments'}, role: 'member'},
      {id: 'gmp_01jfc4m8k2p6r0t4v8x2z6b0bb', group: '2f6b8c10-0000-4000-8000-0000000000c3', group_name: 'Ledger leads', team: {id: 'team_ledger', name: 'Ledger'}, role: 'lead'},
    ],
    groups_supported: true,
    version: 2,
  };
  const lastSignIn: SignInWorld['lastSignIn'] = {ben: 18, raj: 16, ana: 13, tom: 5, cara: 4, ida: 2, omar: 1, lea: 0};
  const base = (extra: Partial<SignInSettings>): SignInSettings => ({
    policy: policy(),
    provider: provider('on'),
    deployment_provider: {id: null, kind: 'deployment', name: 'Acme ID'},
    domains: [domain('dom_01jfc4m8k2p6r0t4v8x2z6b0ca', 'acme.example', 'verified', true), domain('dom_01jfc4m8k2p6r0t4v8x2z6b0cb', 'acme-research.example', 'pending', false)],
    callback_uri: CALLBACK,
    notices: [],
    version: 3,
    ...extra,
  });
  const links = [
    link(ANA_LINK, 'ana', 'open'),
    link(BEN_LINK, 'ben', 'used', {used_at: '2026-12-19T08:20:00Z'}),
    link(TOM_LINK, 'tom', 'expired', {created_at: '2026-12-10T09:00:00Z', expires_at: '2026-12-17T09:00:00Z'}),
    link(LEA_LINK, 'lea', 'open'),
  ];
  switch (scenario) {
    case 'sso-none':
      return {settings: base({provider: null, domains: [], policy: policy({version: 1})}), mappings, links: [], tests, lastSignIn};
    case 'sso-off':
      return {settings: base({provider: provider('off'), domains: []}), mappings: {...mappings, items: []}, links: [], tests, lastSignIn};
    case 'sso-ready': {
      tests.set(TEST, passedTest());
      const ready = provider('off', {last_test: {id: TEST, of: 'live', state: 'passed', ended_at: at(-10)}, turn_on_until: at(24 * 60 - 10)});
      return {settings: base({provider: ready}), mappings, links: [], tests, lastSignIn};
    }
    case 'sso-staged': {
      const live = provider('on');
      const staged = provider('on', {
        staged: {...live.settings, client_id: '1d7f3a20-6c4e-4b8a-9e10-2a3b4c5d6e7f', client_secret: {last4: 'Zm81', ends_on: '2027-12-01', set_at: at(-30), ending: false}},
        staged_at: at(-30),
        last_test: {id: TEST, of: 'live', state: 'passed', ended_at: '2026-12-01T09:05:00Z'},
      });
      return {
        settings: base({
          provider: staged,
          domains: [domain('dom_01jfc4m8k2p6r0t4v8x2z6b0ca', 'acme.example', 'verified', true), domain('dom_01jfc4m8k2p6r0t4v8x2z6b0cc', 'acme-labs.example', 'failing', false)],
          notices: [
            {kind: 'secret_ending', text: 'Acme’s Entra ID secret ends Jan 10, 2027. Sign-in through Entra ID stops then.', at: at(-120)},
            {kind: 'domain_failing', text: 'acme-labs.example has had no TXT record since Dec 19. It lapses on Dec 26.', at: at(-200)},
          ],
        }),
        mappings,
        links,
        tests,
        lastSignIn,
      };
    }
    case 'sso-required':
    case 'sso-break-glass':
      tests.set(TEST, passedTest());
      return {
        settings: base({
          provider: provider('on', {last_test: {id: TEST, of: 'live', state: 'passed', ended_at: at(-10)}}),
          policy: policy({required: true, break_glass_admins: [ref('omar')], suspend_after_days: 7, version: 4, required_since: '2026-12-15T09:00:00Z'}),
          notices: scenario === 'sso-break-glass' ? [{kind: 'break_glass_used', text: 'Omar Haddad signed in as a break-glass admin at 10:40.', at: at(-2)}] : [],
        }),
        mappings,
        links,
        tests,
        lastSignIn,
      };
    default:
      tests.set(TEST, passedTest());
      return {
        settings: base({
          provider: provider('on', {last_test: {id: TEST, of: 'live', state: 'passed', ended_at: at(-10)}}),
          notices: [{kind: 'secret_ending', text: 'Acme’s Entra ID secret ends Jan 10, 2027. Sign-in through Entra ID stops then.', at: at(-120)}],
        }),
        mappings,
        links,
        tests,
        lastSignIn,
      };
  }
}

/** previewSignInPolicy over the fixture's last sign-ins, by ADR 0051 decision 3's rule. */
export function previewOf(world: SignInWorld, days: number): SignInPolicyPreview {
  if (world.settings.provider?.status !== 'on') return {suspend_after_days: days, stopped_at_once: 0, warned_at_once: 0, members: []};
  const linked = (Object.keys(world.lastSignIn) as Person[]).filter((person) => members[person].status === 'active');
  const stopped = linked.filter((person) => (world.lastSignIn[person] ?? 0) >= days);
  const warned = linked.filter((person) => {
    const ago = world.lastSignIn[person] ?? 0;
    return ago < days && ago >= days - 2;
  });
  const names = stopped.map((person) => ref(person)).sort((a, b) => a.display_name.localeCompare(b.display_name) || a.id.localeCompare(b.id));
  return {suspend_after_days: days, stopped_at_once: stopped.length, warned_at_once: warned.length, members: names.slice(0, 20)};
}

export const fixtureNow = NOW;
