import type {Claim, Handoff, Request, Result} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {inboxItems, initiativeDecisions, planRequest, results, sentHandoff, sentRequests} from '../worlds/inbox.ts';
import {at, members, ref, type Person, type World} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {answerStepApproval, readWhole} from '../worlds/runs.ts';

let world: World | null = null;
let resultRecords: Result[] = results();

/** Adds the inbox area's records to the core world: more inbox items, requests, results, a sent handoff. */
export function reset(reader: Person, scenario: Scenario, core: World): void {
  world = core;
  resultRecords = results();
  if (scenario === 'empty' || scenario === 'new-org') return;
  core.inbox.push(...inboxItems(reader));
  core.decisions.push(...initiativeDecisions(reader));
  if (scenario === 'handoff-released' && reader === 'lea') {
    core.inbox.push({id: 'inb_released', kind: 'notice', ref: 'hof_refunds', project: {id: 'prj_payments', key: 'acme/payments'}, summary: "2 claims left Ana Ruiz's handoff because Ana Ruiz's device ana-mbp was reported lost: src/api/**, docs/refunds.md", created_at: '2026-12-21T09:37:05Z', actions: ['open', 'done']});
  }
  if (reader === 'lea') core.requests.push(planRequest(), ...sentRequests(reader));
  const sent = sentHandoff(core);
  if (sent) {
    core.handoffs.push(sent);
    for (const claim of core.claims) if (claim.id === 'clm_lea_arch') claim.carried_by = sent.id;
  }
}

const now = () => new Date().toISOString();

function finishItem(core: World, ref: string): void {
  for (const item of core.inbox) if (item.ref === ref && !item.done_at) item.done_at = now();
}

/** The handoff, request, decision, result and inbox mutations of the inbox, and the lists the core does not serve. */
const inbox: RouteModule = async ({path, method, url, json, problem, body, reader, emit, scenario, response}) => {
  const core = world;
  if (!core) return false;
  if (scenario === 'error' && path === '/v1/inbox') return (problem(500, 'unavailable'), true);
  const me = members[reader].id;

  if (path === '/v1/handoffs' && method === 'GET') {
    const sent = url.searchParams.get('direction') === 'sent';
    const pending = url.searchParams.get('pending') === 'true';
    const found = core.handoffs.filter(
      (handoff) => (sent ? handoff.sender.member?.id === me : handoff.receiver.member?.id === me) && (!pending || handoff.state === 'proposed' || handoff.state === 'acknowledged'),
    );
    return (json(200, {items: found, next_cursor: null}), true);
  }
  if (path === '/v1/handoffs' && method === 'POST') {
    const input = await body();
    const receiver = input['receiver'] as {kind: string; member?: string};
    const tokens = (input['claims'] as {claim: string; fencing_token: number}[] | undefined) ?? [];
    const claims = core.claims.filter((claim) => tokens.some((token) => token.claim === claim.id));
    const carried = claims.find((claim) => claim.carried_by);
    if (carried) return (problem(409, 'carried-elsewhere'), true);
    const person = Object.values(members).find((one) => one.id === receiver.member);
    const sender = core.sessions.find((one) => one.id === input['session']);
    const created: Handoff = {
      id: `hof_${core.handoffs.length + 1}`,
      project: (input['project'] as string) ?? null,
      sender: {member: ref(reader), agent: sender?.agent ?? null, device: sender?.device ?? null, session: sender ? {id: sender.id, host_kind: sender.host_kind, started_at: sender.started_at} : null, trust: 'console', at: now()},
      sender_kind: 'session',
      receiver: {kind: 'member', member: person ? {id: person.id, display_name: person.display_name} : null},
      state: 'proposed',
      claims,
      items: [],
      runs: [],
      context: {current_state: input['context'] && (input['context'] as {current_state?: string}).current_state ? {text: (input['context'] as {current_state: string}).current_state, author: ref(reader)} : null},
      evidence: [],
      expires_at: {at: at(16 * 60), seconds_remaining: 16 * 3600},
      created_at: now(),
      version: 1,
    };
    for (const claim of claims) claim.carried_by = created.id;
    core.handoffs.push(created);
    for (const request of core.requests) {
      if (request.kind === 'handoff' && request.state === 'open' && request.from.member?.id === receiver.member && claims.some((claim) => request.subject === `claim:${claim.id}`)) {
        request.state = 'answered';
        request.answered_at = now();
        request.answered_by = {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: now()};
        finishItem(core, request.id);
      }
    }
    emit('handoff.proposed', `handoff:${created.id}`, created.project ?? null);
    return (json(201, created), true);
  }
  const handoffAction = /^\/v1\/handoffs\/([^/:]+):(acknowledge|accept|decline|withdraw)$/.exec(path);
  if (handoffAction && method === 'POST') {
    const handoff = core.handoffs.find((one) => one.id === handoffAction[1]);
    if (!handoff) return (problem(404, 'not-found'), true);
    const action = handoffAction[2];
    const open = handoff.state === 'proposed' || handoff.state === 'acknowledged';
    if (!open) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const input = await body();
    if (action === 'acknowledge') {
      handoff.state = 'acknowledged';
      handoff.acknowledged_at = now();
      emit('handoff.acknowledged', `handoff:${handoff.id}`, handoff.project ?? null);
      return (json(200, handoff), true);
    }
    if (action === 'withdraw') {
      if (handoff.sender.member?.id !== me) return (problem(403, 'forbidden'), true);
      handoff.state = 'withdrawn';
      for (const claim of handoff.claims) {
        const live = core.claims.find((one) => one.id === claim.id);
        if (live) live.carried_by = null;
      }
      return (json(200, handoff), true);
    }
    if (handoff.receiver.member?.id !== me) return (problem(403, 'forbidden'), true);
    if (action === 'decline') {
      if (typeof input['reason'] !== 'string' || input['reason'].trim().length < 10) return (problem(422, 'reason-required'), true);
      handoff.state = 'declined';
      handoff.decided_at = now();
      handoff.decided_by = ref(reader);
      handoff.decline_reason = {text: input['reason'], author: ref(reader)};
      for (const claim of handoff.claims) {
        const live = core.claims.find((one) => one.id === claim.id);
        if (live) live.carried_by = null;
      }
      finishItem(core, handoff.id);
      emit('handoff.declined', `handoff:${handoff.id}`, handoff.project ?? null);
      return (json(200, handoff), true);
    }
    const sessionId = input['session'] as string | undefined;
    const target = sessionId ? core.sessions.find((one) => one.id === sessionId) : undefined;
    if (sessionId && (!target || target.state === 'ended' || target.member?.id !== me || target.project?.id !== handoff.project)) return (problem(409, 'session-not-eligible'), true);
    const coding = target ?? core.sessions.find((one) => one.member?.id === me && one.project?.id === handoff.project && one.state !== 'ended' && one.device.kind !== 'connector');
    handoff.state = 'accepted';
    handoff.decided_at = now();
    handoff.decided_by = ref(reader);
    handoff.accepting_session = coding?.id ?? null;
    handoff.claims_parked_until = coding ? null : at(8 * 60);
    for (const claim of handoff.claims) {
      const live: Claim | undefined = core.claims.find((one) => one.id === claim.id);
      if (!live) continue;
      live.carried_by = null;
      live.holder = {
        member: ref(reader),
        your_other_session: false,
        agent: coding?.agent ?? null,
        device: coding?.device ?? null,
        session: coding ? {id: coding.id, host_kind: coding.host_kind, started_at: coding.started_at, state: coding.state} : null,
      };
      if (!coding) live.lease_class = 'parked';
    }
    finishItem(core, handoff.id);
    emit('handoff.accepted', `handoff:${handoff.id}`, handoff.project ?? null);
    return (json(200, handoff), true);
  }

  if (path === '/v1/requests' && method === 'GET') {
    const sent = url.searchParams.get('direction') === 'sent';
    const wanted = url.searchParams.get('state');
    const found = core.requests.filter((request) => (sent ? request.from.member?.id === me : request.to.member?.id === me) && (!wanted || request.state === wanted));
    return (json(200, {items: found, next_cursor: null}), true);
  }
  // getRequest reads a request whole: a step approval carries what its addressee wrote of the step's inputs.
  const one = /^\/v1\/requests\/([^/:]+)$/.exec(path);
  if (one && method === 'GET') {
    const request: Request | undefined = core.requests.find((candidate) => candidate.id === one[1]);
    return request ? (json(200, readWhole(request)), true) : (problem(404, 'not-found'), true);
  }
  const requestAction = /^\/v1\/requests\/([^/:]+):(answer|decline|withdraw)$/.exec(path);
  if (requestAction && method === 'POST') {
    const request: Request | undefined = core.requests.find((one) => one.id === requestAction[1]);
    if (!request) return (problem(404, 'not-found'), true);
    if (request.state !== 'open') return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    const input = await body();
    // A run step's approval (D115): the run world records the approval or the rejection and closes the step.
    if (requestAction[2] === 'answer' && request.subject?.startsWith('step:')) {
      const refused = answerStepApproval(input);
      if (refused) return (problem(422, refused), true);
      request.state = 'answered';
      request.answered_at = now();
      request.answered_by = {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: now()};
      finishItem(core, request.id);
      finishItem(core, request.subject);
      emit('step.transitioned', request.subject, request.project ?? null);
      return (json(200, request), true);
    }
    if (requestAction[2] === 'answer') {
      request.state = 'answered';
      request.answer = {text: String(input['text'] ?? ''), author: ref(reader)};
      request.answered_at = now();
      request.answered_by = {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: now()};
    } else if (requestAction[2] === 'decline') {
      if (typeof input['reason'] !== 'string' || input['reason'].trim().length < 10) return (problem(422, 'reason-required'), true);
      request.state = 'declined';
    } else {
      request.state = 'withdrawn';
    }
    finishItem(core, request.id);
    emit(`request.${request.state}`, `request:${request.id}`, request.project ?? null);
    return (json(200, request), true);
  }

  const decideMatch = /^\/v1\/decisions\/([^/:]+):decide$/.exec(path);
  if (decideMatch && method === 'POST') {
    const decision = core.decisions.find((one) => one.id === decideMatch[1]);
    if (!decision) return (problem(404, 'not-found'), true);
    const input = await body();
    decision.state = 'taken';
    decision.chosen = input['chosen'] as 'A' | 'B' | 'C' | 'D';
    decision.decided_by = ref(reader);
    decision.decided_at = now();
    decision.version += 1;
    finishItem(core, decision.id);
    emit('decision.taken', `decision:${decision.id}`, decision.project ?? null);
    return (json(200, decision), true);
  }

  const resultMatch = /^\/v1\/results\/([^/:]+)(:approve|:reject)?$/.exec(path);
  if (resultMatch) {
    const result = resultRecords.find((one) => one.id === resultMatch[1]);
    // A run's results (worlds/runs.ts) are read here too, as History reads the run a result came from.
    const recorded = result ?? itemsState.world.results.find((one) => one.id === resultMatch[1]);
    if (!resultMatch[2] && recorded) return (json(200, recorded), true);
    if (!result) return false;
    if (result.attribution?.member?.id === me) return (problem(409, 'self-approval'), true);
    const input = await body();
    const approve = resultMatch[2] === ':approve';
    if (!approve && (typeof input['reason'] !== 'string' || input['reason'].trim().length < 10)) return (problem(422, 'reason-required'), true);
    result.state = approve ? 'approved' : 'rejected';
    result.version += 1;
    finishItem(core, result.id);
    emit('approval.recorded', `result:${result.id}`, result.project ?? null);
    return (json(201, {id: `apr_${result.id}`, target_kind: 'result', target: result.id, verdict: approve ? 'approved' : 'rejected', evidence: (input['evidence'] as string[]) ?? [], approver: {member: ref(reader), agent: null, device: null, session: null, trust: 'console', at: now()}, self_approved_single_member: false, created_at: now()}), true);
  }

  const inboxAction = /^\/v1\/inbox\/([^/:]+):(done|take)$/.exec(path);
  if (inboxAction && method === 'POST') {
    const item = core.inbox.find((one) => one.id === inboxAction[1]);
    if (!item) return (problem(404, 'not-found'), true);
    if (inboxAction[2] === 'take') {
      if (item.taken_by) return (problem(409, 'already-accepted', {holder: {member: item.taken_by, your_other_session: false}}), true);
      item.taken_by = ref(reader);
      emit('inbox.item_taken', `inbox:${item.id}`, item.project?.id ?? null);
      return (json(200, item), true);
    }
    item.done_at = now();
    emit('inbox.item_done', `inbox:${item.id}`, item.project?.id ?? null);
    response.writeHead(204);
    response.end();
    return true;
  }
  return false;
};

export default inbox;
