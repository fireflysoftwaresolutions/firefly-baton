// A stand-in for the baton server's console endpoints, for the end-to-end flows and visual captures until the real
// endpoints land. It follows contracts/openapi.yaml: cookie session through /auth, the CSRF header on writes,
// problem details on errors, and the live stream over SSE. Test code only: it is never part of a console build.
//
//   node e2e/fixtures/server.ts            listens on 127.0.0.1:4281 (BATON_FIXTURE_PORT)
//   POST /__fixture/reset {"scenario": "full", "reader": "lea"}   a fresh world
//   GET /auth/login?scenario=empty&reader=ana&return_to=/inbox   a fresh world, then the sign-in (visual captures)
import {readdirSync, statSync} from 'node:fs';
import {createServer, type IncomingMessage, type ServerResponse} from 'node:http';
import {dirname, join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import type {Claim, Problem, Session} from '../../projects/baton-ui/src/lib/api/index.ts';
import {globMatch} from '../../projects/baton-ui/src/lib/glob/glob.ts';
import {chooseOrganization, startPendingSignIn, startsPendingSignIn} from './routes/organizations.ts';
import {readWhole} from './worlds/runs.ts';
import {NOW, buildWorld, handOverResearch, meOf, meta, members, organization, ownedRunStepWords, placeholder, runStepOf, signInState, teams, type Person, type World} from './world.ts';

/**
 * full: the design's moment. empty: no sessions or claims. new-org: no projects. error: the main read of a page
 * answers 500. denied: it answers 403. slow: it answers after 15 seconds. signed-out: every call answers 401.
 * old-sign-in: the reader signed in at 08:10, so admin actions need a fresh sign-in until GET /auth/login?step_up=true.
 */
export type Scenario =
  | 'full'
  | 'empty'
  | 'new-org'
  | 'error'
  | 'denied'
  | 'slow'
  | 'signed-out'
  | 'old-sign-in'
  // The organization's sign-in (routes/sign-in.ts): no provider yet, one that is off and untested, one off with a
  // passing test to turn on, one on with saved changes waiting for a test, and one required with a break-glass admin.
  | 'sso-none'
  | 'sso-off'
  | 'sso-ready'
  | 'sso-staged'
  | 'sso-required'
  | 'sso-break-glass'
  // The EU fee benchmarks run (worlds/runs.ts): its last step waits for Lea's approval; ended by its owner early.
  | 'run-approval'
  | 'run-ended'
  // The same run pinned to Vendor due diligence version 1, which Omar withdrew and fixed by version 2 (D114).
  | 'run-withdrawn'
  // The same run with its names and authored text three times their usual length, for the long-content captures.
  | 'run-long'
  // The run controls (routes/run-controls.ts, AC-453): step 6 is Lea's with Claude Code and pending, her run Fee table
  // refresh is orphaned, and her Claude Code session on lea-mbp works in Payments; in run-controls-carry it works in
  // EU fee launch (AC-456); in run-controls-stale the console lists it in EU fee launch, but it moved to Payments.
  | 'run-controls'
  | 'run-controls-carry'
  | 'run-controls-stale'
  // AC-431: Ben's only Claude Cowork session is in Fee pricing study, so no session of EU fee launch runs step 6.
  | 'cowork-elsewhere'
  // Acme's surfaces (routes/surfaces.ts): Claude connectors off (AC-450), off with the contact the IT service desk.
  // saved, and every surface on (AC-448's second visit).
  | 'surfaces-connectors-off'
  | 'surfaces-desk'
  | 'surfaces-on'
  // The reader revoked every computer and connector of theirs (routes/devices.ts); baton still lists their agents.
  | 'devices-revoked'
  // AC-468 (routes/claims-map.ts): Raj Mehta also holds src/pricing/page.tsx in acme/fee-engine from a live session,
  // and nobody waits for it.
  | 'needs-attention'
  // Ana's device was revoked as lost, so a claim her handoff to Lea carried was released: Lea's inbox has the notice.
  | 'handoff-released'
  // Ana hands Lea the desk research of EU fee benchmarks from her Claude chat (world.ts): Lea's inbox leads with it.
  | 'research-handoff'
  // Work types (routes/definitions.ts, AC-273): Lea publishes version 2 of the type an admin edits while he edits it,
  // so his publish answers stale-version and the type's versions lead with hers.
  | 'definition-stale'
  // Work types: Acme's Market brief version 2 fixes version 1, which still serves items, so an admin may withdraw it.
  | 'definition-withdrawable';

/** What a route module of routes/ receives: the request, its URL and body, and the helpers to answer. */
export interface RouteContext {
  readonly request: IncomingMessage;
  readonly response: ServerResponse;
  readonly url: URL;
  readonly path: string;
  readonly method: string;
  readonly world: World;
  readonly reader: Person;
  readonly scenario: Scenario;
  /** The reader is an admin signed in within 15 minutes (ADR 0024). */
  readonly freshAdmin: boolean;
  /** The reader signed in within 15 minutes, admin or not (ADR 0043: a maintainer's policy change). */
  readonly freshSignIn: boolean;
  readonly body: () => Promise<Record<string, unknown>>;
  readonly json: (status: number, body: unknown, headers?: Record<string, string>) => void;
  readonly problem: (status: number, slug: string, extra?: Partial<Problem>) => void;
  /**
   * As the server's query_id: when the query parameter `name` is present and is not a `prefix`_ id ("me", say),
   * answers its 422 and returns true. A fixture id is the prefix and a word (mbr_lea), the stand-in for a TypeID.
   */
  readonly refusesQueryId: (name: string, prefix: string) => boolean;
  readonly emit: (type: string, subject: string, project: string | null) => void;
}

/**
 * A route module answers the requests it knows and returns true; otherwise false. It may also export
 * `reset(reader, scenario, world)`, called on POST /__fixture/reset after the core world is built, to rebuild its area's
 * records; it may add records to the core world (inbox items, for example) so the core endpoints answer them too.
 */
export type RouteModule = (context: RouteContext) => Promise<boolean> | boolean;

interface State {
  world: World;
  scenario: Scenario;
  /** The reader signed in again for admin actions (step-up) since the last reset. */
  steppedUp: boolean;
  /** The import placeholder was merged into a member since the last reset. */
  mergedPlaceholder: boolean;
  liveId: number;
  streams: Set<ServerResponse>;
}

const state: State = {world: buildWorld('lea'), scenario: 'full', steppedUp: false, mergedPlaceholder: false, liveId: 1000, streams: new Set()};
const PROBLEMS = 'https://baton.firefly.dev/problems/';
/** The part of a resource id after its prefix and underscore, as the server's id codec writes it. */
const ID_BODY = /^[0-9a-z_]+$/;

function json(response: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}): void {
  response.writeHead(status, {'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers});
  response.end(JSON.stringify(body));
}

function problem(response: ServerResponse, status: number, slug: string, extra: Partial<Problem> = {}): void {
  const body: Problem = {type: PROBLEMS + slug, title: slug.replace(/-/g, ' '), status, slug: slug as Problem['slug'], ...extra};
  response.writeHead(status, {'Content-Type': 'application/problem+json'});
  response.end(JSON.stringify(body));
}

async function body(request: IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  const text = Buffer.concat(chunks).toString('utf8');
  return text ? (JSON.parse(text) as Record<string, unknown>) : {};
}

const signedIn = (request: IncomingMessage) => /(?:^|;\s*)baton_session=fixture/.test(request.headers.cookie ?? '');

/** Literal path or `*` and `**` glob: whether one pattern can match a path the other matches (fixture-sized). */
function overlaps(a: string, b: string): boolean {
  const literal = (glob: string) => glob.replace(/\*+/g, '');
  return globMatch(a, literal(b)) || globMatch(b, literal(a)) || a === b;
}

function emit(type: string, subject: string, project: string | null): void {
  const id = ++state.liveId;
  const event = {
    specversion: '1.0',
    id: `jre_${id}`,
    source: `/orgs/acme/projects/${project ?? 'none'}`,
    type: `io.firefly.baton.${type}`,
    subject,
    time: new Date().toISOString(),
    datacontenttype: 'application/json',
    data: {},
  };
  for (const stream of state.streams) stream.write(`id: ${id}\nevent: io.firefly.baton.${type}\ndata: ${JSON.stringify(event)}\n\n`);
}

/**
 * Who waits for a claim, first in line first: paths by their overlapping patterns; a document's part, a dataset, a
 * named part or a whole folder (no patterns) by the resource they claim.
 */
function queueOf(claim: Claim): Claim[] {
  const held = claim.resource.patterns ?? [];
  const waitsFor = (other: Claim) => (held.length ? (other.resource.patterns ?? []).some((pattern) => held.some((one) => overlaps(one, pattern))) : other.resource_key === claim.resource_key);
  return state.world.claims.filter((other) => other.state === 'waiting' && waitsFor(other)).sort((a, b) => (a.queue_position ?? 0) - (b.queue_position ?? 0));
}

/** Ends a granted claim and gives it to the first waiter, as the server's queue does. */
function endClaim(claim: Claim, how: Claim['state']): void {
  const queue = queueOf(claim);
  claim.state = how;
  claim.ended_at = new Date().toISOString();
  claim.queue_length = 0;
  const first = queue[0];
  if (first) {
    first.state = 'granted';
    first.queue_position = null;
    first.granted_at = new Date().toISOString();
    first.lease_end = {at: new Date(Date.now() + 600_000).toISOString(), seconds_remaining: 600};
    first.fencing_token = (claim.fencing_token ?? 0) + 100;
    emit('claim.granted', `claim:${first.id}`, first.project ?? null);
  }
  const session = state.world.sessions.find((one) => one.id === claim.holder.session?.id);
  if (session) session.claims_held = state.world.claims.filter((one) => one.holder.session?.id === session.id && one.state === 'granted').length;
}

/** Whether a session holds a claim now: a direct session (the person herself) is listed only then (D726). */
const holdsClaim = (world: World, session: Session) => world.claims.some((claim) => claim.holder.session?.id === session.id && claim.state === 'granted');

/** Ends every session but the reader's console sign-in: she is signed in, so the server keeps its session. */
function keepSignIn(world: World): void {
  world.sessions.splice(0, world.sessions.length, ...world.sessions.filter((session) => session.device.kind === 'web_console'));
}

function reset(scenario: Scenario, reader: Person): void {
  state.scenario = scenario;
  state.steppedUp = false;
  state.mergedPlaceholder = false;
  state.world = buildWorld(reader);
  for (const resetArea of resets) {
    try {
      resetArea(reader, scenario, state.world);
    } catch (error) {
      console.error(`fixture reset hook failed: ${(error as Error).message}`);
    }
  }
  if (scenario === 'research-handoff') handOverResearch(state.world);
  if (scenario === 'cowork-elsewhere') {
    const index = state.world.sessions.findIndex((session) => session.id === 'ses_ben_factcheck');
    if (index >= 0) state.world.sessions.splice(index, 1);
  }
  if (scenario === 'empty') {
    keepSignIn(state.world);
    state.world.claims.length = 0;
    state.world.handoffs.length = 0;
    state.world.inbox.length = 0;
  }
  if (scenario === 'new-org') {
    state.world.projects.length = 0;
    keepSignIn(state.world);
    state.world.claims.length = 0;
    state.world.handoffs.length = 0;
    state.world.inbox.length = 0;
  }
}

const isWrite = (method: string | undefined) => method === 'POST' || method === 'PUT' || method === 'PATCH' || method === 'DELETE';

async function handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
  await loadRoutes();
  const url = new URL(request.url ?? '/', 'http://fixture');
  const path = decodeURIComponent(url.pathname);
  const method = request.method ?? 'GET';
  const world = state.world;
  const reader = world.reader;

  if (path === '/__fixture/reset' && method === 'POST') {
    const input = await body(request);
    reset((input['scenario'] as Scenario) ?? 'full', (input['reader'] as Person) ?? 'lea');
    return json(response, 200, {scenario: state.scenario, reader: state.world.reader});
  }
  if (path === '/__fixture/emit' && method === 'POST') {
    const input = await body(request);
    emit(String(input['type']), String(input['subject'] ?? ''), (input['project'] as string) ?? null);
    return json(response, 200, {sent: state.streams.size});
  }
  if (path === '/__fixture/state') return json(response, 200, state.world);
  if (path === '/__fixture/health') return json(response, 200, {ok: true});

  if (path === '/v1/meta') {
    // Organization sign-in (R61.6): whether to ask for the email first, and Acme's provider for ?organization=acme.
    const named = url.searchParams.get('organization') === 'acme' ? signInState.acmeProvider : null;
    return json(response, 200, {...meta, time: NOW.toISOString(), auth: {...meta.auth, organization_providers: signInState.organizationProviders, organization_provider: named}});
  }
  // Choosing an organization runs on the pending sign-in, before any console session exists (D160): its own cookie,
  // and on the choice the CSRF header that echoes the cookie set with it (D180), both checked by the route.
  const choice = {request, response, path, method, scenario: state.scenario, reader, json: (status: number, payload: unknown) => json(response, status, payload), problem: (status: number, slug: string, detail?: string) => problem(response, status, slug, detail ? {detail} : {})};
  if (chooseOrganization(choice)) return;
  if (path === '/auth/login') {
    // A capture recipe starts from one URL: ?scenario=…&reader=… resets the world before the sign-in, so a replay sees
    // the same world as the first capture.
    const scenario = url.searchParams.get('scenario') as Scenario | null;
    if (scenario) reset(scenario, (url.searchParams.get('reader') as Person | null) ?? 'lea');
    if (url.searchParams.get('step_up') === 'true') state.steppedUp = true;
    const back = url.searchParams.get('return_to') ?? '/inbox';
    if (startsPendingSignIn(url)) return startPendingSignIn(response, back);
    response.writeHead(302, {Location: back.startsWith('/') && !back.startsWith('//') ? back : '/inbox', 'Set-Cookie': 'baton_session=fixture; Path=/; HttpOnly; SameSite=Lax'});
    return void response.end();
  }
  if (path === '/auth/logout' && method === 'POST') {
    response.writeHead(204, {'Set-Cookie': 'baton_session=; Path=/; Max-Age=0'});
    return void response.end();
  }
  if (state.scenario === 'signed-out' || !signedIn(request)) return problem(response, 401, 'unauthorized');
  if (isWrite(method) && request.headers['x-baton-csrf'] !== 'csrf-fixture') return problem(response, 403, 'forbidden', {detail: 'missing CSRF header'});
  if (isWrite(method) && !request.headers['idempotency-key']) return problem(response, 400, 'bad-request', {detail: 'missing Idempotency-Key'});

  if (path === '/v1/me') return json(response, 200, meOf(reader, state.scenario === 'old-sign-in' && !state.steppedUp ? 'old' : state.steppedUp ? 'now' : 'recent'));
  // PATCH goes to routes/surfaces.ts, which checks and saves whom to ask.
  if (path === '/v1/organization' && method === 'GET') return json(response, 200, organization);
  if (path === '/v1/projects' && method === 'GET') return json(response, 200, {items: world.projects, next_cursor: null});
  if (path === '/v1/teams') return json(response, 200, {items: teams, next_cursor: null});
  if (path === '/v1/stream') {
    response.writeHead(200, {'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', Connection: 'keep-alive'});
    response.write(': open\n\n');
    state.streams.add(response);
    const keepAlive = setInterval(() => response.write(': keep-alive\n\n'), 15_000);
    request.on('close', () => {
      clearInterval(keepAlive);
      state.streams.delete(response);
    });
    return;
  }
  if (path === '/v1/inbox') {
    const done = url.searchParams.get('done');
    const wanted = (item: (typeof world.inbox)[number]) => (done === 'false' ? !item.done_at : done === 'true' ? Boolean(item.done_at) : true);
    // listInbox's order (x-baton-sort): the newest first, the id last.
    const items = world.inbox.filter(wanted).sort((a, b) => b.created_at.localeCompare(a.created_at) || a.id.localeCompare(b.id));
    return json(response, 200, {items, next_cursor: null});
  }
  if (path === '/v1/reports/who') {
    if (state.scenario === 'error') return problem(response, 500, 'unavailable');
    if (state.scenario === 'denied') return problem(response, 403, 'forbidden');
    if (state.scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    const project = url.searchParams.get('project');
    // As the server's reportWho: a direct session (the person herself in the console or a terminal) is listed only
    // while it holds a claim or runs a step (D726).
    const sessions = world.sessions.filter((session) => (!project || session.project?.id === project) && (session.host_kind !== 'direct' || holdsClaim(world, session) || runStepOf(session)));
    return json(response, 200, {
      generated_at: new Date().toISOString(),
      sessions: sessions.map((session) => ({
        session,
        // The step the session runs (R16.24), always sent; and the deprecated words as the server fills them, from
        // the run the session owns, which may name a step another agent runs.
        run_step: runStepOf(session),
        step: ownedRunStepWords(session),
        claims: world.claims.filter((claim) => claim.holder.session?.id === session.id && (claim.state === 'granted' || claim.state === 'waiting')),
      })),
    });
  }
  if (path === '/v1/presence') {
    const project = url.searchParams.get('project');
    // As the server's getPresence: a direct session is listed only while it holds a claim or a lock (D726).
    const sessions = world.sessions.filter((session) => (!project || session.project?.id === project) && (session.host_kind !== 'direct' || holdsClaim(world, session)));
    const devices = new Map<string, {device: (typeof sessions)[number]['device']; member: (typeof sessions)[number]['member']; sessions: typeof sessions; locks: Claim[]}>();
    for (const session of sessions) {
      const key = session.device.id ?? session.device.name;
      const entry = devices.get(key) ?? {device: session.device, member: session.member, sessions: [], locks: []};
      entry.sessions.push(session);
      devices.set(key, entry);
    }
    return json(response, 200, {devices: [...devices.values()]});
  }
  if (path === '/v1/claims' && method === 'GET') {
    let claims = world.claims;
    const holder = url.searchParams.get('holder');
    const overlap = url.searchParams.get('overlaps');
    const claimState = url.searchParams.get('state');
    const project = url.searchParams.get('project');
    if (holder) claims = claims.filter((claim) => claim.holder.session?.id === holder || claim.holder.member?.id === holder);
    if (url.searchParams.get('live') === 'true') claims = claims.filter((claim) => claim.state === 'granted' || claim.state === 'waiting');
    if (claimState) claims = claims.filter((claim) => claim.state === claimState);
    if (project) claims = claims.filter((claim) => claim.project === project);
    if (overlap) claims = claims.filter((claim) => (claim.resource.patterns ?? []).some((pattern) => overlaps(pattern, overlap)));
    return json(response, 200, {items: claims, next_cursor: null});
  }
  const claimMatch = /^\/v1\/claims\/([^/:]+)(\/queue|:break|:release)?$/.exec(path);
  if (claimMatch) {
    const claim = world.claims.find((one) => one.id === claimMatch[1]);
    if (!claim) return problem(response, 404, 'not-found');
    const action = claimMatch[2];
    if (!action) return json(response, 200, claim);
    if (action === '/queue') return json(response, 200, queueOf(claim));
    if (claim.state !== 'granted') return problem(response, 409, 'claim-no-longer-held', {holder: claim.holder, claim_state: claim.state});
    const input = await body(request);
    if (action === ':break') {
      const project = world.projects.find((one) => one.id === claim.project);
      if (project?.your_role !== 'maintainer' && members[reader].org_role !== 'admin') return problem(response, 403, 'forbidden');
      if (typeof input['reason'] !== 'string' || input['reason'].trim().length < 10) return problem(response, 422, 'reason-required');
      const holderState = world.sessions.find((one) => one.id === claim.holder.session?.id)?.state;
      if ((holderState === 'active' || holderState === 'idle') && input['confirm_active'] !== true) return problem(response, 409, 'confirmation-required', {holder: claim.holder});
      endClaim(claim, 'broken');
      emit('claim.broken', `claim:${claim.id}`, claim.project ?? null);
      return json(response, 200, claim);
    }
    if (claim.holder.member?.id !== members[reader].id) return problem(response, 403, 'forbidden');
    if (input['fencing_token'] !== claim.fencing_token) return problem(response, 409, 'claim-no-longer-held');
    endClaim(claim, 'released');
    emit('claim.released', `claim:${claim.id}`, claim.project ?? null);
    return json(response, 200, claim);
  }
  const sessionMatch = /^\/v1\/sessions\/([^/:]+)(:end)?$/.exec(path);
  const knownSession = sessionMatch ? world.sessions.find((one) => one.id === sessionMatch[1]) : undefined;
  // A session the core world does not know may belong to an area module (the trace's older sessions).
  if (sessionMatch && (knownSession || sessionMatch[2])) {
    const session = knownSession;
    if (!session) return problem(response, 404, 'not-found');
    if (!sessionMatch[2]) return json(response, 200, session);
    if (session.state === 'ended') return problem(response, 409, 'transition-not-allowed', {allowed_transitions: []});
    const input = await body(request);
    const own = session.member?.id === members[reader].id;
    if (!own && members[reader].org_role !== 'admin') return problem(response, 403, 'forbidden');
    if (!own && (typeof input['admin_reason'] !== 'string' || input['admin_reason'].trim().length < 10)) return problem(response, 422, 'reason-required');
    // Claims in a pending handoff stay with it (R35.5); the others are released to their first waiter.
    for (const claim of world.claims.filter((one) => one.holder.session?.id === session.id && one.state === 'granted' && !one.carried_by)) endClaim(claim, 'released');
    for (const claim of world.claims.filter((one) => one.holder.session?.id === session.id && one.state === 'waiting')) claim.state = 'released';
    session.state = 'ended';
    session.ended_at = new Date().toISOString();
    session.end_reason = own ? 'cli' : 'admin';
    session.claims_held = 0;
    emit('session.ended', `session:${session.id}`, session.project?.id ?? null);
    response.writeHead(202);
    return void response.end();
  }
  if (path === '/v1/sessions' && method === 'GET') {
    const project = url.searchParams.get('project');
    const memberParam = url.searchParams.get('member');
    const member = memberParam === 'me' ? members[reader].id : memberParam;
    const live = url.searchParams.get('live') === 'true';
    const sessionState = url.searchParams.get('state');
    const sessions = world.sessions.filter(
      (session) =>
        (!project || session.project?.id === project) &&
        (!member || session.member?.id === member) &&
        (!live || session.state !== 'ended') &&
        (!sessionState || session.state === sessionState),
    );
    return json(response, 200, {items: sessions, next_cursor: null});
  }
  if (path === '/v1/members' && method === 'GET') {
    const status = url.searchParams.get('status');
    const all = [...Object.values(members), ...(state.mergedPlaceholder ? [] : [placeholder])];
    return json(response, 200, {items: all.filter((member) => !status || member.status === status), next_cursor: null});
  }
  const memberMatch = /^\/v1\/members\/([^/:]+)(:merge-preview|:merge|:deactivate)$/.exec(path);
  if (memberMatch) {
    if (members[reader].org_role !== 'admin') return problem(response, 403, 'forbidden');
    if (memberMatch[2] === ':merge-preview') {
      const into = Object.values(members).find((one) => one.id === url.searchParams.get('into'));
      if (memberMatch[1] !== placeholder.id || !into) return problem(response, 404, 'not-found');
      return json(response, 200, {
        placeholder: {id: placeholder.id, display_name: placeholder.display_name},
        into: {id: into.id, display_name: into.display_name},
        counts: {imported_records: 1204, items: 312, plans: 4, lessons: 2400, comments: 88, session_lines: 640},
      });
    }
    const freshAdmin = state.scenario !== 'old-sign-in' || state.steppedUp;
    if (!freshAdmin) return problem(response, 403, 'recent-sign-in-required');
    const input = await body(request);
    if (String(input['reason'] ?? '').trim().length < 10) return problem(response, 422, 'reason-required');
    if (memberMatch[2] === ':merge') {
      state.mergedPlaceholder = true;
      // The ask to merge it leaves every admin's inbox once the placeholder is merged.
      for (let index = state.world.inbox.length - 1; index >= 0; index--) if (state.world.inbox[index].ref === `placeholder:${placeholder.id}`) state.world.inbox.splice(index, 1);
      emit('inbox.changed', `member:${placeholder.id}`, null);
      return json(response, 200, {...placeholder, status: 'deactivated'});
    }
    const member = Object.values(members).find((one) => one.id === memberMatch[1]);
    if (!member) return problem(response, 404, 'not-found');
    emit('member.deactivated', `member:${member.id}`, null);
    return json(response, 200, {...member, status: 'deactivated'});
  }
  const requestMatch = /^\/v1\/requests\/([^/:]+)$/.exec(path);
  if (requestMatch && method === 'GET') {
    // A request the core does not hold may be an area's (a take request of the plan): its route module answers it.
    // getRequest reads it whole: a step approval carries what its addressee wrote of the step's inputs (readWhole).
    const found = world.requests.find((one) => one.id === requestMatch[1]);
    if (found) return json(response, 200, readWhole(found));
  }
  const decisionMatch = /^\/v1\/decisions\/([^/:]+)$/.exec(path);
  if (decisionMatch && method === 'GET') {
    const found = world.decisions.find((one) => one.id === decisionMatch[1]);
    return found ? json(response, 200, found) : problem(response, 404, 'not-found');
  }
  const handoffMatch = /^\/v1\/handoffs\/([^/:]+)$/.exec(path);
  if (handoffMatch && method === 'GET') {
    const handoff = world.handoffs.find((one) => one.id === handoffMatch[1]);
    return handoff ? json(response, 200, handoff) : problem(response, 404, 'not-found');
  }
  const policyMatch = /^\/v1\/projects\/([^/]+)\/policy$/.exec(path);
  if (policyMatch && method === 'GET') {
    const policy = world.policies.get(policyMatch[1]);
    return policy ? json(response, 200, policy, {ETag: `"${policy.version}"`}) : problem(response, 404, 'not-found');
  }
  if (path === '/v1/search') {
    const query = (url.searchParams.get('q') ?? '').toLowerCase();
    const hits = query.includes('refund')
      ? [
          {kind: 'item', ref: 'T-ihu5cyodam75', title: 'Refunds API', snippet: 'Refunds are a single 900-line handler that mixes currency rules, webhooks and retries.', project: 'prj_payments', rank: 0.9},
          {kind: 'plan', ref: 'P-ii8hmdz02jjq', title: 'Refunds redesign', snippet: 'Split the refund handler into three services and keep the original currency.', project: 'prj_payments', rank: 0.8},
          {kind: 'note_section', ref: 'acme/payments#current-state', title: 'Payments · Current state', snippet: 'Refunds split landed; partial refunds are next.', project: 'prj_payments', rank: 0.6},
        ]
      : [];
    return json(response, 200, {items: hits, next_cursor: null});
  }
  const context: RouteContext = {
    request,
    response,
    url,
    path,
    method,
    world,
    reader,
    scenario: state.scenario,
    freshAdmin: members[reader].org_role === 'admin' && (state.scenario !== 'old-sign-in' || state.steppedUp),
    freshSignIn: state.scenario !== 'old-sign-in' || state.steppedUp,
    body: () => body(request),
    json: (status, payload, headers) => json(response, status, payload, headers),
    problem: (status, slug, extra) => problem(response, status, slug, extra),
    refusesQueryId: (name, prefix) => {
      const value = url.searchParams.get(name);
      if (value === null || (value.startsWith(`${prefix}_`) && ID_BODY.test(value.slice(prefix.length + 1)))) return false;
      problem(response, 422, 'validation', {title: 'Validation failed', detail: `${name} is not a ${prefix}_ id.`, errors: [{pointer: `/query/${name}`, message: `not a ${prefix}_ id`}]});
      return true;
    },
    emit,
  };
  for (const route of routes) if (await route(context)) return;
  return problem(response, 404, 'not-found', {detail: `The fixture server has no ${method} ${path}`});
}

// Every module in routes/ adds the endpoints of one area of the console (claims map, trace, items, plans…). They
// load again when a file changes, so a running server picks up a new area without a restart.
const routesDir = join(dirname(fileURLToPath(import.meta.url)), 'routes');
let routes: RouteModule[] = [];
type ResetHook = (reader: Person, scenario: Scenario, world: World) => void;
let resets: ResetHook[] = [];
let loadedStamp = '';

async function loadRoutes(): Promise<void> {
  const files = readdirSync(routesDir).filter((name) => name.endsWith('.ts')).sort();
  const stamp = files.map((file) => `${file}@${statSync(join(routesDir, file)).mtimeMs}`).join('|');
  if (stamp === loadedStamp) return;
  const nextRoutes: RouteModule[] = [];
  const nextResets: typeof resets = [];
  for (const file of files) {
    const href = `${pathToFileURL(join(routesDir, file)).href}?v=${statSync(join(routesDir, file)).mtimeMs}`;
    let module: {default: RouteModule; reset?: ResetHook};
    try {
      module = (await import(href)) as typeof module;
    } catch (error) {
      // A module that does not load yet (being written) leaves the other areas working.
      console.error(`fixture routes/${file} did not load: ${(error as Error).message}`);
      continue;
    }
    nextRoutes.push(module.default);
    if (module.reset) nextResets.push(module.reset);
  }
  routes = nextRoutes;
  resets = nextResets;
  loadedStamp = stamp;
  // Rebuild the world with every area's hook once: running the hooks again on the current world would add their
  // records twice.
  reset(state.scenario, state.world.reader);
}

const port = Number(process.env['BATON_FIXTURE_PORT'] ?? 4281);
createServer((request, response) => {
  handle(request, response).catch((error: unknown) => {
    console.error(error);
    if (!response.headersSent) problem(response, 500, 'unavailable');
  });
}).listen(port, '127.0.0.1', () => console.log(`baton fixture server on http://127.0.0.1:${port}`));
