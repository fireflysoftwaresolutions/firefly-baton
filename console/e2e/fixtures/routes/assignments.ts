// Who does what for the fixture world (ADR 0044): the EU fee launch plan's work and its people's load, assigning,
// reassigning and handing back with a reason, taking or asking to take, answering a take request, and a distribution
// previewed and applied exactly as previewed (412 stale-version with a fresh preview when anything changed in
// between). The file sorts before inbox.ts, so it answers take requests before the inbox's request handlers.
import type {AssigneeRef, AssigneeWrite, Request, WorkUnit} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {members, ref, teams, type Person} from '../world.ts';
import {AGENTS, ELIGIBLE, LAUNCH_PLAN, LAUNCH_PROJECT, buildPlanWorkWorld, inputsDigest, planWork, planWorkState, preview, runOf, teamRef} from '../worlds/plan-work.ts';
import {workState} from '../worlds/work.ts';
import {momentOf, runsState, readWhole} from '../worlds/runs.ts';

export function reset(_reader: Person, scenario: Scenario): void {
  // The plan's step states follow the run's moment, which the scenario picks (worlds/runs.ts).
  runsState.moment = momentOf(scenario);
  runsState.withdrawn = scenario === 'run-withdrawn';
  runsState.answered = null;
  runsState.reason = null;
  runsState.long = scenario === 'run-long';
  planWorkState.world = buildPlanWorkWorld();
  snapshots.clear();
}

/** What each preview read, by its digest, so a stale apply can say what changed since. */
const snapshots = new Map<string, Map<string, string>>();
let position = 48_210;
let nextId = 1;

const words = (who: AssigneeRef | null | undefined): string => {
  if (!who) return 'Nobody';
  if (who.kind === 'team') return `${who.team?.name} team`;
  return who.agent ? `${who.member?.display_name} · ${who.agent.label}` : (who.member?.display_name ?? 'A former member');
};

function holderOf(write: AssigneeWrite | null | undefined): AssigneeRef | null {
  if (!write) return null;
  if (write.team) return {kind: 'team', member: null, team: teams.find((team) => team.id === write.team) ? teamRef : {id: write.team, name: 'A'}, agent: null};
  if (write.agent) return ELIGIBLE.find((who) => who.agent?.id === write.agent) ?? null;
  return ELIGIBLE.find((who) => !who.agent && who.member?.id === write.member) ?? {kind: 'person', member: Object.values(members).map((one) => ({id: one.id, display_name: one.display_name})).find((one) => one.id === write.member) ?? null, team: null, agent: null};
}

function setResponsible(unit: WorkUnit, who: AssigneeRef | null): void {
  unit.responsible = who;
  unit.version += 1;
  const card = workState.cards.find((one) => one.id === unit.id);
  if (card) card.responsible = who;
}

const assignments: RouteModule = async ({path, method, url, reader, scenario, json, problem, refusesQueryId, body, emit, world: core}) => {
  const world = planWorkState.world;
  const me = members[reader].id;
  const owner = me === 'mbr_lea';
  const mayAssign = (unit: WorkUnit) => owner || unit.accountable?.id === me || members[reader].org_role === 'admin';

  if (path === '/v1/agents' && method === 'GET') {
    // As the server's listAgents: member is a member id, never "me" (422 before any role check); admins and auditors
    // list everyone's agents; any other member lists their own, and asking for another member's is refused.
    if (refusesQueryId('member', 'mbr')) return true;
    const overseer = members[reader].org_role === 'admin' || members[reader].org_role === 'auditor';
    const asked = url.searchParams.get('member');
    if (!overseer && asked && asked !== me) return (problem(403, 'forbidden', {detail: "Another member's devices and agents are open to admins and auditors only."}), true);
    const member = overseer ? asked : me;
    // The empty world has no device (routes/devices.ts), so no agent runs anywhere either.
    const agents = scenario === 'empty' ? [] : AGENTS;
    return (json(200, {items: agents.filter((agent) => !member || agent.member.id === member), next_cursor: null}), true);
  }
  const run = /^\/v1\/runs\/(run_[0-9a-z]+)$/.exec(path);
  if (run && method === 'GET') {
    const found = runOf(world, run[1]);
    if (!found) return false;
    // A read of a past moment answers the moment it resolved to and its journal position, as the server does.
    const past: Record<string, string> = url.searchParams.get('as_of') ? {'Baton-As-Of': '2026-12-21T09:05:00Z', 'Baton-Journal-Position': '1204400'} : {};
    return (json(200, found, past), true);
  }

  if (path === `/v1/plans/${LAUNCH_PLAN}/work` && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    return (json(200, planWork(world)), true);
  }

  if (path === `/v1/plans/${LAUNCH_PLAN}/distribution` && method === 'GET') {
    const by = (url.searchParams.get('by') ?? 'hand').split(',');
    const reassign = url.searchParams.get('reassign_not_started') === 'true';
    const answer = preview(world, by, reassign, ++position);
    snapshots.set(answer.basis.inputs_sha256, new Map(world.units.map((unit) => [unit.unit, words(unit.responsible)])));
    return (json(200, {...answer, can_apply: owner}), true);
  }
  if (path === `/v1/plans/${LAUNCH_PLAN}/distribution` && method === 'POST') {
    if (!owner) return (problem(403, 'forbidden'), true);
    const input = (await body()) as {basis?: {inputs_sha256?: string; by?: string[]; reassign_not_started?: boolean}; changes?: {unit: string; responsible: AssigneeWrite}[]; reason?: string};
    if (typeof input.reason !== 'string' || input.reason.trim().length < 10) return (problem(422, 'reason-required'), true);
    const basis = input.basis ?? {};
    if (basis.inputs_sha256 !== inputsDigest(world)) {
      const before = snapshots.get(basis.inputs_sha256 ?? '') ?? new Map<string, string>();
      const differences = world.units.filter((unit) => before.has(unit.unit) && before.get(unit.unit) !== words(unit.responsible)).map((unit) => `${unit.title}: ${before.get(unit.unit)} → ${words(unit.responsible)}`);
      const fresh = preview(world, basis.by ?? ['capability', 'load'], !!basis.reassign_not_started, ++position);
      snapshots.set(fresh.basis.inputs_sha256, new Map(world.units.map((unit) => [unit.unit, words(unit.responsible)])));
      return (problem(412, 'stale-version', {preview: fresh, differences}), true);
    }
    const changed: WorkUnit[] = [];
    for (const change of input.changes ?? []) {
      const unit = world.units.find((one) => one.unit === change.unit);
      if (!unit) return (problem(422, 'validation', {detail: `${change.unit} was not offered`}), true);
      setResponsible(unit, holderOf(change.responsible));
      changed.push(unit);
      emit(unit.kind === 'item' ? 'item.assigned' : 'step.assigned', unit.unit, LAUNCH_PROJECT);
    }
    emit('distribution.applied', `plan:${LAUNCH_PLAN}`, LAUNCH_PROJECT);
    return (json(200, {distribution: `dst_01jfb0q4z6x8n2m4k6h8g0d${String(nextId++).padStart(3, '0')}`, applied: changed.length, units: changed, warnings: []}), true);
  }

  if (path === `/v1/plans/${LAUNCH_PLAN}/settings` && method === 'PATCH') {
    if (!owner) return (problem(403, 'forbidden'), true);
    const input = (await body()) as {open_to_take?: boolean};
    if (typeof input.open_to_take === 'boolean') world.openToTake = input.open_to_take;
    world.settingsVersion += 1;
    emit('plan.settings_changed', `plan:${LAUNCH_PLAN}`, LAUNCH_PROJECT);
    return (json(200, {id: LAUNCH_PLAN, settings: {open_to_take: world.openToTake, default_accountable: ref('lea'), milestone: {id: 'mst_pricing', name: 'Pricing proposal'}, version: world.settingsVersion}}), true);
  }

  // Assigning: an item's or a step's four roles in one change (R54).
  const assign = /^\/v1\/items\/([^/:]+):assign$/.exec(path) ?? /^\/v1\/runs\/[^/]+\/steps\/([^/:]+):assign$/.exec(path);
  if (assign && method === 'POST') {
    const unit = world.units.find((one) => one.id === assign[1]);
    if (!unit) return false;
    const input = (await body()) as {responsible?: AssigneeWrite | null; reason?: string};
    const handingBack = input.responsible === null;
    const own = unit.responsible?.member?.id === me;
    if (!mayAssign(unit) && !(own && handingBack)) return (problem(403, 'forbidden'), true);
    if (!['backlog', 'ready', 'pending'].includes(unit.state)) return (problem(409, 'work-in-progress', {detail: `${words(unit.responsible)} is working on it`}), true);
    const replaces = !!unit.responsible;
    if ((replaces || handingBack) && (typeof input.reason !== 'string' || input.reason.trim().length < 10)) return (problem(422, 'reason-required'), true);
    setResponsible(unit, handingBack ? null : holderOf(input.responsible));
    emit(unit.kind === 'item' ? 'item.assigned' : 'step.assigned', unit.unit, LAUNCH_PROJECT);
    return (json(200, {item: null, step: null, warnings: []}), true);
  }

  // Taking at once, or asking to take (R56).
  const take = /^\/v1\/items\/([^/:]+):take$/.exec(path) ?? /^\/v1\/runs\/[^/]+\/steps\/([^/:]+):take$/.exec(path);
  if (take && method === 'POST') {
    const unit = world.units.find((one) => one.id === take[1]);
    if (!unit) return false;
    if (!['backlog', 'ready', 'pending'].includes(unit.state)) return (problem(409, 'work-in-progress'), true);
    const input = (await body()) as {note?: string};
    const team = unit.responsible?.kind === 'team' ? teams.find((one) => one.id === unit.responsible?.team?.id) : null;
    const inTeam = !!team?.members?.some((one) => one.member.id === me);
    if (inTeam || (!unit.responsible && world.openToTake)) {
      setResponsible(unit, ELIGIBLE.find((who) => !who.agent && who.member?.id === me) ?? null);
      emit('item.assigned', unit.unit, LAUNCH_PROJECT);
      return (json(200, {outcome: 'taken', unit, request: null, decider: null, passed_over: [], warnings: []}), true);
    }
    const request = {
      id: `req_01jfb0q4z6x8n2m4k6h8g0tk${String(nextId++).padStart(3, '0')}`,
      kind: 'take',
      project: LAUNCH_PROJECT,
      subject: unit.unit,
      from: {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: new Date().toISOString()},
      to: {member: ref('lea'), team: null, agent: null},
      text: {text: input.note ?? '', author: ref(reader)},
      due_at: new Date(Date.now() + 86_400_000).toISOString(),
      state: 'open',
      created_at: new Date().toISOString(),
      version: 1,
      take: {unit: unit.unit, for: 'person', requester_load: null, decider_basis: 'plan_owner', passed_over: []},
    } as unknown as Request;
    world.requests.push(request);
    unit.take_requests_open += 1;
    emit('request.opened', `request:${request.id}`, LAUNCH_PROJECT);
    return (json(200, {outcome: 'requested', unit, request, decider: ref('lea'), passed_over: [], warnings: []}), true);
  }

  // Take requests of the plan, received or sent (listRequests with project).
  if (path === '/v1/requests' && method === 'GET' && url.searchParams.get('project') === LAUNCH_PROJECT) {
    const sent = url.searchParams.get('direction') === 'sent';
    const wanted = url.searchParams.get('state');
    const all = [...world.requests, ...core.requests.filter((one) => one.project === LAUNCH_PROJECT)];
    const found = all.filter((request) => (sent ? request.from.member?.id === me : request.to.member?.id === me) && (!wanted || request.state === wanted));
    return (json(200, {items: found, next_cursor: null}), true);
  }
  // One take request, as its decider's inbox reads it (getRequest).
  const one = /^\/v1\/requests\/([^/:]+)$/.exec(path);
  if (one && method === 'GET') {
    const found = world.requests.find((request) => request.id === one[1]);
    if (found) return (json(200, readWhole(found)), true);
  }
  const answer = /^\/v1\/requests\/([^/:]+):(answer|decline|withdraw)$/.exec(path);
  if (answer && method === 'POST') {
    const request = world.requests.find((one) => one.id === answer[1]);
    if (!request) return false;
    if (request.state !== 'open') return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const unit = world.units.find((one) => one.unit === request.subject);
    const input = await body();
    if (answer[2] === 'answer') {
      if (request.to.member?.id !== me) return (problem(403, 'forbidden'), true);
      request.state = 'answered';
      if (unit && input['accept'] === true) setResponsible(unit, ELIGIBLE.find((who) => !who.agent && who.member?.id === request.from.member?.id) ?? null);
    } else if (answer[2] === 'decline') {
      if (typeof input['reason'] !== 'string' || input['reason'].trim().length < 10) return (problem(422, 'reason-required'), true);
      request.state = 'declined';
    } else {
      request.state = 'withdrawn';
    }
    if (unit) unit.take_requests_open = world.requests.filter((one) => one.subject === unit.unit && one.state === 'open').length;
    // An answered request leaves its decider's inbox (Done).
    for (const item of core.inbox) if (item.ref === request.id && !item.done_at) item.done_at = new Date().toISOString();
    emit(`request.${request.state}`, `request:${request.id}`, LAUNCH_PROJECT);
    return (json(200, request), true);
  }

  // The plan's items keep their assignment history (listItemChangelog).
  const changelog = /^\/v1\/items\/([^/:]+)\/changelog$/.exec(path);
  if (changelog && method === 'GET' && world.changes.has(changelog[1])) return (json(200, {items: world.changes.get(changelog[1]), next_cursor: null}), true);

  return false;
};

export default assignments;
