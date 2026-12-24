// The organization's sign-in (ADR 0049, ADR 0051) as the fixture serves it: getSignInSettings and the writes of the
// Organization › Sign-in page, previewSignInPolicy, a test sign-in that comes back through a stand-in provider page,
// and the member's own link (getMyIdentityLink, startMyIdentityLink). Writes need an admin with a sign-in under 15
// minutes old and a reason of 10 to 500 characters, as the contract says; versioned writes check If-Match.
import type {IdentityLink, IdentityProvider, IdentityProviderTest, MemberRef} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteContext, RouteModule, Scenario} from '../server.ts';
import {NOW, at, members, ref, signInState, teams, type Person, type World} from '../world.ts';
import {PROVIDER, TEST, passedTest, previewOf, signInWorld, type SignInWorld} from '../worlds/sign-in.ts';

let current: SignInWorld = signInWorld('full');
let scenarioNow: Scenario = 'full';
let next = 0;

/** Every reset rebuilds Acme's sign-in and how the reader's console session signed in. */
export function reset(reader: Person, scenario: Scenario, _world: World): void {
  current = signInWorld(scenario);
  scenarioNow = scenario;
  const provider = current.settings.provider;
  const on = provider?.status === 'on';
  // In the required scenarios the admin came through Acme Entra ID, so Require is offered; elsewhere Acme ID.
  const throughProvider = scenario === 'sso-required' && provider;
  signInState.through = throughProvider ? {id: provider.id, kind: provider.kind, name: provider.name} : {id: null, kind: 'deployment', name: 'Acme ID'};
  signInState.breakGlass = scenario === 'sso-break-glass' && reader === 'omar';
  signInState.organizationProviders = on;
  signInState.acmeProvider = on && provider ? {id: provider.id, kind: provider.kind, name: provider.name} : null;
}

const id = (prefix: string) => `${prefix}_01jfc4m8k2p6r0t4v8x2z6b${(next++).toString(32).padStart(3, '0').replace(/[ilou]/g, 'a')}`;
const version = (value: string | undefined) => (value ? Number(value.replace(/[^0-9]/g, '')) : null);

function refresh(): void {
  const provider = current.settings.provider;
  const on = provider?.status === 'on';
  signInState.organizationProviders = on;
  signInState.acmeProvider = on && provider ? {id: provider.id, kind: provider.kind, name: provider.name} : null;
  current.settings = {...current.settings, version: current.settings.version + 1};
}

/** The checks every sign-in write shares; answers the refusal and returns false when one fails. */
async function writable(context: RouteContext, options: {fresh?: boolean; reason?: boolean} = {}): Promise<Record<string, unknown> | null> {
  const {problem, freshAdmin, reader, body} = context;
  if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), null);
  if (options.fresh !== false && !freshAdmin) return (problem(403, 'recent-sign-in-required'), null);
  const input = await body();
  if (options.reason !== false) {
    const reason = String(input['reason'] ?? '').trim().length;
    if (reason < 10 || reason > 500) return (problem(422, 'validation', {detail: 'reason: 10 to 500 characters'}), null);
  }
  return input;
}

function settingsOf(input: Record<string, unknown>, before?: IdentityProvider['settings']): IdentityProvider['settings'] {
  const kind = String(input['kind'] ?? 'entra_id');
  const tenant = (input['tenant_id'] as string | undefined) ?? before?.tenant_id ?? null;
  const issuer =
    kind === 'google_workspace' ? 'https://accounts.google.com' : kind === 'oidc' ? String(input['issuer'] ?? before?.issuer ?? '') : `https://login.microsoftonline.com/${tenant}/v2.0`;
  const typedSecret = input['client_secret'] as string | undefined;
  return {
    issuer,
    tenant_id: kind === 'entra_id' ? tenant : null,
    workspace_domain: kind === 'google_workspace' ? ((input['workspace_domain'] as string | undefined) ?? before?.workspace_domain ?? null) : null,
    client_id: String(input['client_id'] ?? before?.client_id ?? ''),
    client_secret: typedSecret
      ? {last4: typedSecret.slice(-4), ends_on: (input['client_secret_ends_on'] as string | null | undefined) ?? null, set_at: NOW.toISOString(), ending: false}
      : (before?.client_secret ?? {last4: '????', set_at: NOW.toISOString(), ending: false}),
    groups_from: (input['groups_from'] as IdentityProvider['settings']['groups_from']) ?? before?.groups_from ?? 'none',
    groups_claim: (input['groups_claim'] as string | null | undefined) ?? before?.groups_claim ?? null,
  };
}

const signInRoutes: RouteModule = async (context) => {
  const {path, method, url, json, problem, reader, scenario} = context;

  // A stand-in for the provider's sign-in page: a test or a link comes back through /auth/callback, here at once.
  if (path === '/auth/fixture-provider' && method === 'GET') {
    const test = url.searchParams.get('test');
    const link = url.searchParams.get('link');
    if (test && current.tests.has(test)) {
      const waiting = current.tests.get(test)!;
      const done = {...passedTest(waiting.of), id: test, started_at: waiting.started_at, applied: waiting.of === 'staged'};
      current.tests.set(test, done);
      const provider = current.settings.provider;
      if (provider) {
        const settings = waiting.of === 'staged' && provider.staged ? provider.staged : provider.settings;
        current.settings.provider = {...provider, settings, staged: null, last_test: {id: test, of: waiting.of, state: 'passed', ended_at: NOW.toISOString()}, turn_on_until: at(24 * 60), version: provider.version + 1};
        refresh();
      }
      context.response.writeHead(302, {Location: `/org/sign-in/tested?test=${test}`});
      return (context.response.end(), true);
    }
    if (link) {
      current.links = current.links.map((one) => (one.id === link ? {...one, state: 'used', used_at: NOW.toISOString()} : one));
      context.response.writeHead(302, {Location: '/inbox'});
      return (context.response.end(), true);
    }
    context.response.writeHead(302, {Location: '/org/sign-in/tested?problem=expired-token'});
    return (context.response.end(), true);
  }

  // The member's own link (R61.9): only its member reads it.
  const mine = /^\/v1\/me\/identity-links\/([^/:]+)(:start)?$/.exec(path);
  if (mine) {
    const link = current.links.find((one) => one.id === mine[1]);
    if (!link || link.member.id !== members[reader].id) return (problem(404, 'not-found'), true);
    const provider = current.settings.provider!;
    if (!mine[2] && method === 'GET') {
      return (json(200, {id: link.id, organization: {slug: 'acme', name: 'Acme'}, provider: {id: provider.id, kind: provider.kind, name: provider.name}, member: link.member, state: link.state, expires_at: link.expires_at}), true);
    }
    if (mine[2] && method === 'POST') {
      if (link.state !== 'open') return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
      return (json(200, {authorization_url: `/auth/fixture-provider?link=${link.id}`}), true);
    }
    return false;
  }

  if (!path.startsWith('/v1/organization/')) return false;
  if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);

  if (path === '/v1/organization/sign-in' && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    return (json(200, current.settings, {ETag: `"${current.settings.version}"`}), true);
  }

  if (path === '/v1/organization/sign-in/policy:preview' && method === 'GET') {
    const days = Number(url.searchParams.get('suspend_after_days'));
    if (!Number.isInteger(days) || days < 1 || days > 30) return (problem(422, 'validation'), true);
    if (scenarioNow === 'sso-staged' && days === 2) return (problem(503, 'unavailable'), true);
    return (json(200, previewOf(current, days)), true);
  }

  if (path === '/v1/organization/sign-in/policy' && method === 'PUT') {
    const input = await writable(context);
    if (!input) return true;
    if (version(context.request.headers['if-match'] as string | undefined) !== current.settings.version) return (problem(412, 'stale-version'), true);
    const required = input['required'] === true;
    const breakGlass = (input['break_glass_admins'] as string[] | undefined) ?? [];
    const provider = current.settings.provider;
    if (required && (!provider || provider.status !== 'on' || !breakGlass.length || signInState.through.id !== provider.id)) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const admins: MemberRef[] = breakGlass.map((one) => ref((Object.keys(members) as Person[]).find((person) => members[person].id === one) ?? 'omar'));
    const before = current.settings.policy;
    current.settings.policy = {
      required,
      break_glass_admins: admins,
      suspend_after_days: Number(input['suspend_after_days'] ?? before.suspend_after_days),
      version: before.version + 1,
      changed_at: NOW.toISOString(),
      required_since: required ? (before.required_since ?? NOW.toISOString()) : null,
    };
    refresh();
    return (json(200, current.settings.policy, {ETag: `"${current.settings.version}"`}), true);
  }

  if (path === '/v1/organization/identity-providers' && method === 'POST') {
    const input = await writable(context);
    if (!input) return true;
    if (current.settings.provider) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const created: IdentityProvider = {
      id: PROVIDER,
      kind: input['kind'] as IdentityProvider['kind'],
      name: String(input['name']),
      status: 'off',
      settings: settingsOf(input),
      staged: null,
      last_test: null,
      callback_uri: current.settings.callback_uri,
      created_at: NOW.toISOString(),
      version: 1,
    };
    current.settings.provider = created;
    current.mappings = {items: [], groups_supported: created.kind !== 'google_workspace', note: created.kind === 'google_workspace' ? 'Google Workspace sends no groups at sign-in, so teams are set in baton.' : null, version: 1};
    refresh();
    return (json(201, created, {ETag: '"1"'}), true);
  }

  const providerMatch = /^\/v1\/organization\/identity-providers\/([^/:]+)(:test|:enable|:disable|:remove|\/group-mappings|\/tests\/([^/]+))?$/.exec(path);
  if (providerMatch) {
    const provider = current.settings.provider;
    if (!provider || provider.id !== providerMatch[1]) return (problem(404, 'not-found'), true);
    const action = providerMatch[2];
    if (!action && method === 'PATCH') {
      const input = await writable(context);
      if (!input) return true;
      if (version(context.request.headers['if-match'] as string | undefined) !== provider.version) return (problem(412, 'stale-version'), true);
      const changed = settingsOf({...input, kind: provider.kind}, provider.staged ?? provider.settings);
      const reaches = ['tenant_id', 'issuer', 'workspace_domain', 'client_id', 'client_secret', 'groups_from', 'groups_claim'].some((key) => key in input);
      const name = (input['name'] as string | undefined) ?? provider.name;
      current.settings.provider =
        provider.status === 'on' && reaches
          ? {...provider, name, staged: changed, staged_at: NOW.toISOString(), version: provider.version + 1}
          : {...provider, name, settings: changed, last_test: reaches ? null : provider.last_test, turn_on_until: reaches ? null : provider.turn_on_until, version: provider.version + 1};
      refresh();
      return (json(200, current.settings.provider), true);
    }
    if (action === ':test' && method === 'POST') {
      if (members[reader].org_role !== 'admin') return (problem(403, 'forbidden'), true);
      if (!context.freshAdmin) return (problem(403, 'recent-sign-in-required'), true);
      const test: IdentityProviderTest = {
        id: TEST.replace(/b$/, '0123456789acdefghjkmnpqrstvwxyz'[next++ % 31]),
        provider: provider.id,
        of: provider.staged ? 'staged' : 'live',
        state: 'waiting_for_sign_in',
        authorization_url: null,
        steps: [
          {step: 'discovery', outcome: 'passed'},
          {step: 'keys', outcome: 'passed'},
        ],
        started_by: ref(reader),
        started_at: NOW.toISOString(),
      };
      test.authorization_url = `/auth/fixture-provider?test=${test.id}`;
      current.tests.set(test.id, test);
      return (json(201, test), true);
    }
    if (providerMatch[3] && method === 'GET') {
      const test = current.tests.get(providerMatch[3]);
      if (!test || test.started_by.id !== members[reader].id) return (problem(404, 'not-found'), true);
      return (json(200, {...test, authorization_url: null}), true);
    }
    if ((action === ':enable' || action === ':disable' || action === ':remove') && method === 'POST') {
      const input = await writable(context);
      if (!input) return true;
      if (action === ':enable') {
        const passed = provider.last_test?.state === 'passed' && provider.last_test.of === 'live' && provider.turn_on_until && Date.parse(provider.turn_on_until) > NOW.getTime();
        if (!passed) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
        current.settings.provider = {...provider, status: 'on', turned_on_at: NOW.toISOString(), version: provider.version + 1};
      } else if (action === ':disable') {
        if (current.settings.policy.required) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
        current.settings.provider = {...provider, status: 'off', version: provider.version + 1};
      } else {
        if (provider.status === 'on') return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
        current.settings.provider = null;
      }
      refresh();
      return (json(200, current.settings.provider ?? {...provider, status: 'removed'}), true);
    }
    if (action === '/group-mappings' && method === 'GET') return (json(200, current.mappings, {ETag: `"${current.mappings.version}"`}), true);
    if (action === '/group-mappings' && method === 'PUT') {
      const input = await writable(context);
      if (!input) return true;
      if (version(context.request.headers['if-match'] as string | undefined) !== current.mappings.version) return (problem(412, 'stale-version'), true);
      const items = (input['items'] as {group: string; group_name?: string | null; team: string; role: 'member' | 'lead'}[]).map((one) => {
        const team = teams.find((candidate) => candidate.id === one.team)!;
        return {id: id('gmp'), group: one.group, group_name: one.group_name ?? null, team: {id: team.id, name: team.name}, role: one.role};
      });
      current.mappings = {...current.mappings, items, version: current.mappings.version + 1};
      return (json(200, current.mappings), true);
    }
    return false;
  }

  if (path === '/v1/organization/domains' && method === 'POST') {
    const input = await writable(context);
    if (!input) return true;
    const name = String(input['domain']).toLowerCase();
    if (name === 'lumen.example') return (problem(409, 'domain-taken'), true);
    const created = {
      id: id('dom'),
      domain: name,
      status: 'pending' as const,
      join: input['join'] === true,
      record: {type: 'TXT' as const, name: `_baton-challenge.${name}`, value: 'baton-domain-verification=8Hq2m7Rk1Tz4Lw6Hc9Vb3Nd5Pf0Xs2Ja7Ge1Uo8Ki3'},
      created_at: NOW.toISOString(),
      version: 1,
    };
    current.settings.domains = [...current.settings.domains, created];
    refresh();
    return (json(201, created), true);
  }
  const domainMatch = /^\/v1\/organization\/domains\/([^/:]+)(:verify|:remove)?$/.exec(path);
  if (domainMatch) {
    const domain = current.settings.domains.find((one) => one.id === domainMatch[1]);
    if (!domain) return (problem(404, 'not-found'), true);
    if (domainMatch[2] === ':verify' && method === 'POST') {
      // The pending research domain has no record yet; any other domain is found.
      if (domain.domain === 'acme-research.example' || domain.domain === 'acme-labs.example') return (problem(422, 'domain-unverified'), true);
      Object.assign(domain, {status: 'verified', verified_at: NOW.toISOString(), last_checked_at: NOW.toISOString(), failing_since: null, version: domain.version + 1});
      refresh();
      return (json(200, domain), true);
    }
    const input = await writable(context);
    if (!input) return true;
    if (domainMatch[2] === ':remove' && method === 'POST') current.settings.domains = current.settings.domains.filter((one) => one.id !== domain.id);
    else if (!domainMatch[2] && method === 'PATCH') Object.assign(domain, {join: input['join'] === true, version: domain.version + 1});
    else return false;
    refresh();
    return (json(200, domain), true);
  }

  if (path === '/v1/organization/identity-links' && method === 'GET') return (json(200, {items: current.links, next_cursor: null}), true);
  if (path === '/v1/organization/identity-links' && method === 'POST') {
    const input = await writable(context);
    if (!input) return true;
    const wanted = input['all_unlinked'] === true ? (['ana', 'cara', 'tom', 'raj'] as Person[]).map((person) => members[person].id) : ((input['members'] as string[]) ?? []);
    const items: IdentityLink[] = [];
    const skipped: {member: MemberRef; reason: 'already_linked' | 'has_open_link' | 'not_active'}[] = [];
    for (const memberId of wanted) {
      const person = (Object.keys(members) as Person[]).find((one) => members[one].id === memberId);
      if (!person) continue;
      if (current.links.some((one) => one.member.id === memberId && one.state === 'open')) {
        skipped.push({member: ref(person), reason: 'has_open_link'});
        continue;
      }
      const created: IdentityLink = {id: id('lnk'), member: ref(person), provider: PROVIDER, state: 'open', url: '', created_by: ref(reader), created_at: NOW.toISOString(), expires_at: at(7 * 24 * 60)};
      created.url = `https://baton.acme.example/link/${created.id}`;
      items.push(created);
    }
    current.links = [...current.links, ...items];
    return (json(201, {items, skipped}), true);
  }
  const revoke = /^\/v1\/organization\/identity-links\/([^/:]+):revoke$/.exec(path);
  if (revoke && method === 'POST') {
    const link = current.links.find((one) => one.id === revoke[1]);
    if (!link) return (problem(404, 'not-found'), true);
    if (link.state !== 'open') return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    link.state = 'revoked';
    return (json(200, link), true);
  }
  return false;
};

export default signInRoutes;
