import {existsSync, readFileSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {dirname, join} from 'node:path';
import {expect, request as apiRequest, test as base, type APIResponse, type Browser, type BrowserContext, type Cookie, type Locator, type Page} from '@playwright/test';
import type {Person} from './fixtures/world.ts';
import type {Scenario} from './fixtures/server.ts';

const require = createRequire(import.meta.url);
/** The fixture server of this run. */
export const FIXTURE = `http://127.0.0.1:${process.env['BATON_FIXTURE_PORT'] ?? '4281'}`;
/** True when the flows run against a real baton server (BATON_E2E_BASE_URL); the fixture scenarios do not apply. */
export const realServer = !!process.env['BATON_E2E_BASE_URL'];

/** The demo world's people on the real server: each person's Keycloak username and password (BATON_E2E_PEOPLE). */
const people: Partial<Record<Person, {username: string; password: string}>> = realServer && process.env['BATON_E2E_PEOPLE'] ? JSON.parse(readFileSync(process.env['BATON_E2E_PEOPLE'], 'utf8')) : {};
/** Who the next sign-in is, as the test's world() named them; Lea unless a test reads as someone else. */
let reader: Person = 'lea';

interface ConsoleFixtures {
  /** Console errors of the page; a test fails when one appears that it did not expect. */
  consoleErrors: string[];
  /**
   * Resets the fixture world to a scenario, seen by a reader. On the real server, which keeps its world from one test
   * to the next, `own` names the records the test changes (an answer, a decision): each is created anew for the test
   * through the API, and its fixture id leads to that copy (realId).
   */
  world: (scenario?: Scenario, reader?: Person, own?: string[]) => Promise<void>;
}

export const test = base.extend<ConsoleFixtures>({
  consoleErrors: async ({page}, use) => {
    const errors: string[] = [];
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text());
    });
    page.on('pageerror', (error) => errors.push(error.message));
    await use(errors);
    // A signed-out page asks GET /v1/me and is answered 401 by contract; the browser logs that request.
    const unexpected = errors.filter((text) => !/401 \(Unauthorized\)/.test(text));
    expect(unexpected, 'console errors').toEqual([]);
  },
  world: async ({request, browser}, use) => {
    reader = 'lea';
    await use(async (scenario = 'full', person = 'lea', own = []) => {
      reader = person;
      if (realServer) {
        // The real server holds the demo world, the fixture's full moment; the other scenarios exist only there.
        test.skip(scenario !== 'full', `The ${scenario} scenario exists only on the fixture server.`);
        for (const fixtureId of own) {
          const create = OWN[fixtureId];
          if (!create) throw new Error(`no recipe creates ${fixtureId} on the real server: add it to OWN in e2e/support.ts`);
          owned.set(fixtureId, await create(browser));
        }
        return;
      }
      const answer = await request.post(`${FIXTURE}/__fixture/reset`, {data: {scenario, reader: person}});
      expect(answer.ok()).toBe(true);
    });
    try {
      for (const lookup of owned.values()) await lookup.undo?.();
    } finally {
      owned.clear();
      for (const context of opened.splice(0)) await context.close();
      for (const context of disposed.splice(0)) await context.dispose();
    }
  },
});

export {expect};

/**
 * Signs in through the BFF's /auth/login and lands on `path`. On the real server the provider is Keycloak, whose
 * login form the reader of the test's world fills in; the fixture server signs its reader in at once.
 *
 * The real server lets one address start 20 sign-ins in 10 minutes, fewer than the flows need, so there each person
 * signs in once per run: later tests reuse the console session's cookies, and sign in again only when the server no
 * longer knows that session (a flow signed it out).
 */
export async function signIn(page: Page, path = '/inbox'): Promise<void> {
  const saved = realServer ? readSessions()[reader] : undefined;
  if (saved) {
    await page.context().addCookies(saved);
    await page.goto(path);
    const me = await page.request.get('/v1/me');
    if (me.ok()) {
      await page.waitForURL((url) => url.pathname === path.split('?')[0]);
      return;
    }
    writeSession(reader, null);
  }
  await page.goto(`/auth/login?return_to=${encodeURIComponent(path)}`);
  // A browser already signed in at the provider comes straight back; one that is not lands on its login form.
  if (realServer && (await page.locator('#kc-login').count())) await fillProviderLogin(page, reader);
  await page.waitForURL((url) => url.pathname === path.split('?')[0]);
  if (realServer) writeSession(reader, await page.context().cookies());
}

/**
 * Each person's console session on the real server, as the cookies of the browser context that signed in. Kept in a
 * file beside the people file, readable by the user only, since Playwright starts a new worker after a failed test
 * and the run's folder goes with the run.
 */
const sessionsFile = `${process.env['BATON_E2E_PEOPLE'] ?? ''}.sessions.json`;
function readSessions(): Partial<Record<Person, Cookie[]>> {
  return existsSync(sessionsFile) ? JSON.parse(readFileSync(sessionsFile, 'utf8')) : {};
}
function writeSession(person: Person, cookies: Cookie[] | null): void {
  const sessions = readSessions();
  if (cookies) sessions[person] = cookies;
  else delete sessions[person];
  writeFileSync(sessionsFile, JSON.stringify(sessions), {mode: 0o600});
}

/** Fills Keycloak's login form as a person of the demo world. */
async function fillProviderLogin(page: Page, person: Person): Promise<void> {
  const account = people[person];
  if (!account) throw new Error(`BATON_E2E_PEOPLE holds no account for ${person}`);
  await page.locator('#username').fill(account.username);
  await page.locator('#password').fill(account.password);
  await page.locator('#kc-login').click();
}

/** The REST API as one person of the demo world, signed in to the console in a browser context of its own. */
export interface PersonApi {
  get: (path: string) => Promise<APIResponse>;
  post: (path: string, data?: unknown) => Promise<APIResponse>;
}

/**
 * The real server's API as another person than the reader: a flow that changes data creates the records it changes
 * through it, since the real server keeps its world from one test to the next. Signs in through Keycloak in a
 * browser context of its own and sends the console's CSRF echo on every change; the context closes with the test.
 */
export async function apiAs(browser: Browser, person: Person): Promise<PersonApi> {
  if (!realServer) throw new Error('apiAs is for the real server; the fixture world resets per test instead');
  const context = await browser.newContext({baseURL: process.env['BATON_E2E_BASE_URL']});
  opened.push(context);
  const page = await context.newPage();
  const before = reader;
  reader = person;
  try {
    await signIn(page, '/inbox');
  } finally {
    reader = before;
  }
  const csrf = (await context.cookies()).find((cookie) => /baton_csrf$/.test(cookie.name));
  if (!csrf) throw new Error(`the console set no CSRF cookie for ${person}`);
  await page.close();
  return {
    get: (path) => context.request.get(path),
    post: (path, data) => context.request.post(path, {data: data ?? {}, headers: {'X-Baton-CSRF': csrf.value}}),
  };
}
/** The browser contexts apiAs opened in the running test, closed when it ends. */
const opened: BrowserContext[] = [];

type Row = Record<string, unknown>;
/** How a record the fixture world names by id is found on the real server: the list that holds it and its name there. */
interface Lookup {
  /** The list, or a function of the page that gives it (a project's own list needs the project's id first). */
  list: string | ((page: Page) => Promise<string>);
  /** What names the record, said in words for the error when the real server holds none. */
  name: string;
  match: (row: Row) => boolean;
  /** For a record a test created for itself: closes it when the test ends, so the next test finds the world as seeded. */
  undo?: () => Promise<void>;
}

/** The fixture world's ids that flows open by deep link, each with the name that finds it on the real server. */
const LOOKUPS: Record<string, Lookup> = {
  team_payments: {list: '/v1/teams', name: 'the team Payments', match: (team) => team['name'] === 'Payments'},
  mst_pricing: {
    list: async (page) => `/v1/projects/${await realId(page, 'prj_eu_fee_launch')}/milestones`,
    name: 'the milestone Pricing proposal of EU fee launch',
    match: (milestone) => milestone['name'] === 'Pricing proposal',
  },
  prj_eu_fee_launch: {list: '/v1/projects', name: 'the project acme/eu-fee-launch', match: (project) => project['key'] === 'acme/eu-fee-launch'},
  prj_payments: {list: '/v1/projects', name: 'the project acme/payments', match: (project) => project['key'] === 'acme/payments'},
  run_01jfb0q4z6x8n2m4k6h8g0f2b1: {list: '/v1/runs', name: 'the run EU fee benchmarks', match: (run) => text(run['goal']) === 'EU fee benchmarks' || run['headline'] === 'EU fee benchmarks'},
  clm_ana_api: {
    list: '/v1/claims',
    name: 'Ana’s claim on src/api/**',
    match: (claim) => JSON.stringify((claim['resource'] as Row | undefined)?.['patterns'] ?? []) === '["src/api/**"]' && JSON.stringify(claim['holder'] ?? '').includes('Ana Ruiz'),
  },
  inb_handoff: {list: '/v1/inbox', name: 'Ana Ruiz’s handoff of Refunds API in Lea’s inbox', match: (item) => item['kind'] === 'handoff' && (item['project'] as Row | null)?.['key'] === 'acme/payments'},
  inb_study: {list: '/v1/inbox', name: 'Lea Park’s handoff of the study in Ben’s inbox', match: (item) => item['kind'] === 'handoff' && (item['project'] as Row | null)?.['key'] === 'acme/fee-pricing'},
  inb_approval: {list: '/v1/inbox', name: 'Ben’s request that Lea approve commit 7e8f9a0', match: (item) => item['kind'] === 'approval' && String(item['ref']).startsWith('res_') && (item['project'] as Row | null)?.['key'] === 'acme/payments'},
  inb_plan: {list: '/v1/inbox', name: 'Ana’s request that Lea approve version 5 of Refunds redesign', match: (item) => item['kind'] === 'approval' && String(item['ref']).startsWith('req_') && (item['project'] as Row | null)?.['key'] === 'acme/payments'},
  'P-ii8hmdz02jjq': {
    list: async (page) => `/v1/plans?project=${await realId(page, 'prj_payments')}`,
    name: 'the plan Refunds redesign of Payments',
    match: (plan) => plan['title'] === 'Refunds redesign',
  },
  inb_eu_take: {list: '/v1/inbox', name: 'Ana’s request to take Source review for FR fees', match: (item) => item['kind'] === 'request' && item['summary'] === 'Asked to take Source review for FR fees'},
};

/** The records this test created for itself (world's own), by fixture id: they win over the demo world's. */
const owned = new Map<string, Lookup>();

/** The id of one member of the demo world, by display name, as `api` sees the organization. */
async function memberId(api: PersonApi, name: string): Promise<string> {
  const answer = await api.get('/v1/members?limit=200');
  expect(answer.ok(), 'GET /v1/members').toBe(true);
  const rows = Object.values((await answer.json()) as Row).find(Array.isArray) as Row[];
  const member = rows.find((row) => row['display_name'] === name || (row['person'] as Row | undefined)?.['display_name'] === name);
  if (!member) throw new Error(`no member ${name} on the real server`);
  return String(member['id']);
}

/** A decision `from` asks Lea Park in `project`, as the fixture world holds it; its inbox item is the lookup. */
function decision(from: Person, fixtureProject: string, question: string, options: [string, string], recommended: 'A' | 'B', dueAt: string | null, inboxName: string) {
  return async (browser: Browser): Promise<Lookup> => {
    const api = await apiAs(browser, from);
    const lea = await memberId(api, 'Lea Park');
    const project = await idAs(api, fixtureProject);
    const answer = await api.post('/v1/decisions', {
      project,
      question,
      options: [
        {letter: 'A', text: options[0]},
        {letter: 'B', text: options[1]},
      ],
      recommended,
      mode: 'guided',
      addressee: lea,
      ...(dueAt ? {due_at: dueAt} : {}),
    });
    expect(answer.status(), `POST /v1/decisions: ${await answer.text()}`).toBe(201);
    const id = String(((await answer.json()) as Row)['id']);
    return {
      list: '/v1/inbox',
      name: inboxName,
      match: (item) => item['kind'] === 'decision' && String(item['ref']).endsWith(id),
      // Withdrawn unless the test took it; either way it no longer waits for Lea.
      undo: async () => {
        await api.post(`/v1/decisions/${id}:withdraw`, {reason: 'The flow that asked it has ended.'});
        const after = await api.get(`/v1/decisions/${id}`);
        expect(((await after.json()) as Row)['state'], `decision ${id} still open after its flow`).not.toBe('open');
      },
    };
  };
}

/** A project's id by its fixture id, as `api` sees it. */
async function idAs(api: PersonApi, fixtureProject: string): Promise<string> {
  const key = {prj_payments: 'acme/payments', prj_eu_fee_launch: 'acme/eu-fee-launch', prj_fee_study: 'acme/fee-pricing'}[fixtureProject];
  const answer = await api.get('/v1/projects?limit=200');
  const rows = Object.values((await answer.json()) as Row).find(Array.isArray) as Row[];
  const project = rows.find((row) => row['key'] === key);
  if (!project) throw new Error(`no project ${key} on the real server`);
  return String(project['id']);
}

/** A day from now, when a decision's answer is needed: the real server refuses a due time in the past. */
function tomorrowAt(hourUtc: number): string {
  const day = new Date(Date.now() + 24 * 3600_000);
  day.setUTCHours(hourUtc, 0, 0, 0);
  return day.toISOString();
}

/**
 * The REST API as an agent's session of the demo world, by the session's token: the run's tokens file, beside the
 * people file, holds the tokens the flows act with (``ana-refunds``, Ana's Claude Code session on Refunds API).
 */
async function apiAsSession(session: string): Promise<PersonApi> {
  const tokens = JSON.parse(readFileSync(join(dirname(process.env['BATON_E2E_PEOPLE'] ?? ''), 'tokens.json'), 'utf8')) as Record<string, string>;
  if (!tokens[session]) throw new Error(`the run's tokens file holds no token for ${session}`);
  const context = await apiRequest.newContext({baseURL: process.env['BATON_E2E_BASE_URL'], extraHTTPHeaders: {Authorization: `Bearer ${tokens[session]}`}});
  disposed.push(context);
  return {get: (path) => context.get(path), post: (path, data) => context.post(path, {data: data ?? {}})};
}
/** The API contexts apiAsSession opened in the running test, disposed when it ends. */
const disposed: {dispose: () => Promise<void>}[] = [];

/** The rows of a list answer, whatever the list's field is named. */
async function rowsOf(answer: APIResponse, what: string): Promise<Row[]> {
  expect(answer.ok(), `${what}: ${await answer.text()}`).toBe(true);
  return Object.values((await answer.json()) as Row).find(Array.isArray) as Row[];
}

/** What a claim holds, whatever its kind: a path claim's patterns, a document's part, a question's name. */
function holds(claim: Row): string {
  const resource = claim['resource'] as Row;
  return JSON.stringify([resource['kind'], resource['patterns'] ?? [], resource['named'] ?? null, (resource['part'] as Row | undefined)?.['label'] ?? null, resource['document'] ?? resource['uri'] ?? null]);
}

/** The display name of a handoff's party (sender or receiver), as the handoff names its member. */
function party(handoff: Row, side: 'sender' | 'receiver'): string {
  return String(((handoff[side] as Row)['member'] as Row)['display_name']);
}

/**
 * A handoff a session of the demo world proposes once, by the people at either end, its project, the session token
 * that proposed it (in the run's tokens file) and the name an error gives. A flow answers that one, and its undo
 * proposes it again as the session did, so the next flow finds it as seeded. An accepted handoff first goes back:
 * the receiver hands the claims, items and runs to the sender, who accepts them into the session that proposed it.
 */
function seededHandoff(receiver: Person, sender: Person, fixtureProject: string, token: string, name: string) {
  return async (browser: Browser): Promise<Lookup> => {
    const [to, from] = [await apiAs(browser, receiver), await apiAs(browser, sender)];
    const project = await idAs(to, fixtureProject);
    const pending = async (api: PersonApi, direction: string) =>
      rowsOf(await api.get(`/v1/handoffs?project=${project}&direction=${direction}&pending=true&limit=200`), 'GET /v1/handoffs');
    const [seeded] = await pending(to, 'received');
    if (!seeded) throw new Error(`the real server holds no ${name}`);
    const id = String(seeded['id']);
    const context = seeded['context'] as Row;
    const body = {
      project,
      items: seeded['items'],
      runs: seeded['runs'],
      context: {current_state: text(context['current_state']), next_steps: text(context['next_steps'])},
    };
    // An answered handoff's claims live on under new ids (declined: back to the sender's session; accepted: the
    // receiver's), so each is found again by what it holds: the live, granted claim on the same resource.
    const carried = ((seeded['claims'] as Row[]) ?? []).map(holds);
    const live = async (api: PersonApi) => {
      const held = (await rowsOf(await api.get(`/v1/claims?project=${project}&live=true&limit=200`), 'GET /v1/claims')).filter((claim) => claim['state'] === 'granted');
      return carried.map((resource) => {
        const claim = held.find((one) => holds(one) === resource);
        if (!claim) throw new Error(`no live claim on ${resource} to hand on`);
        return {claim: claim['id'], fencing_token: claim['fencing_token']};
      });
    };
    return {
      list: '/v1/inbox',
      name,
      match: (item) => item['kind'] === 'handoff' && String(item['ref']).endsWith(id),
      undo: async () => {
        const after = (await (await to.get(`/v1/handoffs/${id}`)).json()) as Row;
        // Not answered (the flow failed before it acted): it still waits as seeded.
        if (after['state'] === 'proposed' || after['state'] === 'acknowledged') return;
        const senderSession = ((seeded['sender'] as Row)['session'] as Row)['id'];
        if (after['state'] === 'accepted') {
          const back = await to.post('/v1/handoffs', {...body, claims: await live(to), receiver: {kind: 'member', member: await memberId(to, party(seeded, 'sender'))}});
          expect(back.status(), `${receiver} hands it back: ${await back.text()}`).toBe(201);
          const returned = String(((await back.json()) as Row)['id']);
          const accepted = await from.post(`/v1/handoffs/${returned}:accept`, {session: senderSession});
          expect(accepted.ok(), `${sender} takes it back: ${await accepted.text()}`).toBe(true);
        }
        // Proposed by the sender's session, as the seed did: a handoff from the sender's console names another sender.
        const session = await apiAsSession(token);
        const proposed = await session.post('/v1/handoffs', {...body, claims: await live(session), session: senderSession, receiver: {kind: 'member', member: await memberId(from, party(seeded, 'receiver'))}});
        expect(proposed.status(), `${sender} proposes it again: ${await proposed.text()}`).toBe(201);
        expect(await pending(to, 'received'), `the ${name} waits again`).toHaveLength(1);
      },
    };
  };
}

/**
 * A request for one of the reader's claims that a member of the demo world sent once, by the people at either end,
 * its project, its words and the name an error gives. A flow hands the claim over, which sends the asker a handoff
 * from the reader's session; its undo withdraws that handoff, so the claim goes back to the session, and, when the
 * request no longer waits for the reader, the asker withdraws it and asks again for the claim as the seed did.
 */
function seededClaimRequest(receiver: Person, sender: Person, fixtureProject: string, words: string, name: string) {
  return async (browser: Browser): Promise<Lookup> => {
    const [to, from] = [await apiAs(browser, receiver), await apiAs(browser, sender)];
    const project = await idAs(to, fixtureProject);
    const asked = async () => (await rowsOf(await from.get('/v1/requests?direction=sent&limit=200'), 'GET /v1/requests')).find((one) => text(one['text']) === words && one['state'] === 'open');
    const seeded = await asked();
    if (!seeded) throw new Error(`the real server holds no ${name}`);
    const claimId = String(seeded['subject']).replace(/^claim:/, '');
    const claim = (await rowsOf(await to.get(`/v1/claims?project=${project}&live=true&limit=200`), 'GET /v1/claims')).find((one) => one['id'] === claimId);
    if (!claim) throw new Error(`no live claim ${claimId} for the ${name}`);
    const resource = holds(claim);
    const [asker, reader] = (['from', 'to'] as const).map((side) => String(((seeded[side] as Row)['member'] as Row)['display_name']));
    const waiting = async (id: string) =>
      (await rowsOf(await to.get('/v1/inbox?limit=200'), 'GET /v1/inbox')).some((item) => String(item['ref']).endsWith(id) && !item['done_at']);
    return {
      list: '/v1/inbox',
      name,
      match: (item) => item['kind'] === 'request' && String(item['ref']).endsWith(String(seeded['id'])),
      undo: async () => {
        const sent = await rowsOf(await to.get(`/v1/handoffs?project=${project}&direction=sent&pending=true&limit=200`), 'GET /v1/handoffs');
        for (const handoff of sent.filter((one) => party(one, 'receiver') === asker)) {
          const withdrawn = await to.post(`/v1/handoffs/${String(handoff['id'])}:withdraw`);
          expect(withdrawn.ok(), `${receiver} withdraws the hand-over: ${await withdrawn.text()}`).toBe(true);
        }
        const held = (await rowsOf(await to.get(`/v1/claims?project=${project}&live=true&limit=200`), 'GET /v1/claims')).find((one) => one['state'] === 'granted' && holds(one) === resource);
        expect(held, `the claim the ${name} asks for is the reader's again`).toBeTruthy();
        const open = await asked();
        // The withdrawn hand-over gave the claim back under a new id: a request that still names the old one asks for
        // nothing the reader holds, so it is asked again.
        if (open && open['subject'] === `claim:${String(held!['id'])}` && (await waiting(String(open['id'])))) return;
        if (open) {
          const withdrawn = await from.post(`/v1/requests/${String(open['id'])}:withdraw`);
          expect(withdrawn.ok(), `${sender} withdraws the answered request: ${await withdrawn.text()}`).toBe(true);
        }
        const again = await from.post('/v1/requests', {kind: seeded['kind'], to_member: await memberId(from, reader!), project, text: words, due_hours: 24, subject: `claim:${String(held!['id'])}`});
        expect(again.status(), `${sender} asks again: ${await again.text()}`).toBe(201);
        expect(await waiting(String(((await again.json()) as Row)['id'])), `the ${name} waits again`).toBe(true);
      },
    };
  };
}

/**
 * A step of the demo world that a flow gives to someone else, by the reader who gives it, its project, its title and
 * the name an error gives. Its undo gives it back to the member who held it when the test began, as the Work page's
 * Give to… sends it, so the next flow finds it with them as seeded.
 */
function seededResponsible(giver: Person, fixtureProject: string, title: string, name: string) {
  return async (browser: Browser): Promise<Lookup> => {
    const api = await apiAs(browser, giver);
    const list = `/v1/items?project=${await idAs(api, fixtureProject)}&limit=200`;
    const seeded = (await rowsOf(await api.get(list), 'GET /v1/items')).find((item) => item['title'] === title);
    if (!seeded) throw new Error(`the real server holds no ${name}`);
    const id = String(seeded['id']);
    const holderOf = (item: Row) => ((item['assignee'] as Row | null)?.['member'] as Row | null | undefined)?.['id'];
    const holder = holderOf(seeded);
    if (!holder) throw new Error(`no member holds the ${name} on the real server`);
    const now = async () => {
      const answer = await api.get(`/v1/items/${id}`);
      expect(answer.ok(), `GET /v1/items/${id}: ${await answer.text()}`).toBe(true);
      return (await answer.json()) as Row;
    };
    return {
      list,
      name,
      match: (item) => item['id'] === id,
      undo: async () => {
        const item = await now();
        if (holderOf(item) === holder) return;
        const back = await api.post(`/v1/items/${id}:move`, {base_version: item['version'], responsible: {member: holder}, assignment_reason: 'The flow that gave it away has ended.'});
        expect(back.ok(), `${giver} gives the ${name} back: ${await back.text()}`).toBe(true);
        expect(holderOf(await now()), `the ${name} is with its member again`).toBe(holder);
      },
    };
  };
}

/** The records a test that changes them creates for itself on the real server, by the fixture world's id. */
const OWN: Record<string, (browser: Browser) => Promise<Lookup>> = {
  inb_handoff: seededHandoff('lea', 'ana', 'prj_payments', 'ana-refunds', 'Ana Ruiz’s handoff of Refunds API in Lea’s inbox'),
  inb_study: seededHandoff('ben', 'lea', 'prj_fee_study', 'lea-study', 'Lea Park’s handoff of the study in Ben’s inbox'),
  inb_request: seededClaimRequest('lea', 'cara', 'prj_payments', 'Could you hand src/ledger/export.py to me when you reach a stopping point?', 'Cara Lind’s request for src/ledger/export.py in Lea’s inbox'),
  inb_decision: decision('ben', 'prj_payments', 'Round JPY refunds up or down?', ['Round half up', 'Round half to even'], 'B', tomorrowAt(16), 'Ben Okafor’s decision on JPY refunds'),
  'F-ii8w0fqy8nb2': seededResponsible('lea', 'prj_eu_fee_launch', 'Fee cap tests for DE and NL', 'step Fee cap tests for DE and NL of EU fee launch'),
  inb_eu_decision: decision('ana', 'prj_eu_fee_launch', 'Include NL in the summary? NL fees passed the fact check, but its source is from 2024.', ['Include NL with a note on the source', 'Leave NL out until the 2026 source is in'], 'A', null, 'Ana Ruiz’s decision on NL'),
};

/** Authored text's words, or the string itself. */
function text(value: unknown): unknown {
  return value && typeof value === 'object' ? (value as Row)['text'] : value;
}

/**
 * The id a record has where the flow runs. The fixture world gives its records fixed ids (inb_handoff,
 * run_01jfb…, team_payments), which a deep link names; the real server gives its own, so there the record is found
 * by its name through the API, as the signed-in reader sees it. The page must be signed in.
 */
export async function realId(page: Page, fixtureId: string): Promise<string> {
  if (!realServer) return fixtureId;
  const lookup = owned.get(fixtureId) ?? LOOKUPS[fixtureId];
  if (!lookup) throw new Error(`no name finds ${fixtureId} on the real server: add it to LOOKUPS in e2e/support.ts`);
  let path: string | null = typeof lookup.list === 'string' ? lookup.list : await lookup.list(page);
  while (path) {
    const answer = await page.request.get(path);
    expect(answer.ok(), `GET ${path}`).toBe(true);
    const body = (await answer.json()) as Row;
    const rows = (Object.values(body).find(Array.isArray) ?? []) as Row[];
    const found = rows.find(lookup.match);
    if (found) return String(found['id']);
    const cursor = body['next_cursor'];
    path = typeof cursor === 'string' && cursor ? `${path.split('?')[0]}?cursor=${encodeURIComponent(cursor)}` : null;
  }
  throw new Error(`the real server holds no ${lookup.name} (${fixtureId}) for this reader`);
}

/** A console path with each fixture id it names replaced by the record's id where the flow runs. */
export async function realPath(page: Page, path: string): Promise<string> {
  if (!realServer) return path;
  let resolved = path;
  for (const fixtureId of new Set([...owned.keys(), ...Object.keys(LOOKUPS)])) {
    if (new RegExp(`(^|[/=&?])${fixtureId}($|[/?&#])`).test(resolved)) resolved = resolved.replaceAll(fixtureId, await realId(page, fixtureId));
  }
  return resolved;
}

/**
 * Signs in and opens `path`, a console path that may name records by their fixture ids (/org/teams/team_payments).
 * On the real server the sign-in lands on the Inbox first, since only a signed-in reader can find the records by name.
 * Returns the path as it was opened.
 */
export async function signInTo(page: Page, path: string): Promise<string> {
  if (!realServer) {
    await signIn(page, path);
    return path;
  }
  await signIn(page, '/inbox');
  const resolved = await realPath(page, path);
  await page.goto(resolved);
  return resolved;
}

/** Sends one live event through the fixture server's stream. */
export async function emitLive(page: Page, type: string, subject = '', project: string | null = null): Promise<void> {
  if (realServer) return;
  await page.request.post(`${FIXTURE}/__fixture/emit`, {data: {type, subject, project}});
}

/**
 * Waits until no finite CSS transition or animation runs. A control revealed on hover or focus fades in over 150 ms
 * and a sheet slides in over 200 ms; axe measures the contrast of whatever opacity it finds, so a check during the
 * fade reports text that is never shown that way at rest. Endless animations (a live dot's pulse) never settle and
 * are not waited for.
 */
export async function settled(page: Page): Promise<void> {
  await page.waitForFunction(() =>
    document.getAnimations().every((animation) => animation.playState !== 'running' || animation.effect?.getComputedTiming().iterations === Infinity),
  );
}

/**
 * The page scrolled to the anchor: it starts just below the sticky top bar, where the reader sees it whole, or as
 * near to it as the page can scroll when the anchor is close to the page's end.
 */
export async function expectLandedOn(anchor: Locator): Promise<void> {
  await expect(anchor).toBeAttached();
  const where = () =>
    anchor.evaluate((element) => {
      const bar = document.querySelector('header.top')!.getBoundingClientRect().bottom;
      const top = element.getBoundingClientRect().top;
      const atTheEnd = window.scrollY >= document.documentElement.scrollHeight - window.innerHeight - 1;
      if (top < bar - 1) return `under the top bar, at ${top} px above its edge at ${bar} px`;
      return top <= bar + 48 || (atTheEnd && top < window.innerHeight) ? 'landed' : `not scrolled to: at ${top} px, the page at ${window.scrollY} px`;
    });
  await expect.poll(where).toBe('landed');
}

/**
 * Loads axe-core into the page. Through the DevTools protocol, not a script tag: the real server's Content Security
 * Policy admits only the console's own scripts and Trusted Types, so a tag would be refused, and the flows keep the
 * policy on to see what it refuses.
 */
export async function injectAxe(page: Page): Promise<void> {
  axeSource ??= readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8');
  await page.evaluate(axeSource);
}
let axeSource: string | undefined;

/** Runs axe-core in the page and fails with the violations it finds (WCAG 2.2 AA rules). */
export async function expectAccessible(page: Page, include?: string): Promise<void> {
  await settled(page);
  await injectAxe(page);
  const violations = await page.evaluate(async (selector) => {
    type Results = {id: string; nodes: {target: string[]; any: {data?: {messageKey?: string} | null}[]}[]}[];
    const axe = (window as unknown as {axe: {run: (context: unknown, options: unknown) => Promise<{violations: Results; incomplete: Results}>}}).axe;
    const result = await axe.run(selector ? {include: [selector]} : document, {runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']}});
    // Text over a gradient is contrast axe cannot check, which would hide a real failure: the console paints none.
    const unchecked = result.incomplete
      .filter((rule) => rule.id === 'color-contrast')
      .flatMap((rule) => rule.nodes.filter((node) => node.any.some((check) => check.data?.messageKey === 'bgGradient')))
      .map((node) => `color-contrast not checked over a gradient at ${node.target.join(' ')}`);
    return [...result.violations.flatMap((violation) => violation.nodes.map((node) => `${violation.id} at ${node.target.join(' ')}`)), ...unchecked];
  }, include ?? null);
  expect(violations).toEqual([]);
}
