// Who does what in the EU fee launch plan at the fixture moment (D136): the plan's items, the steps of their runs,
// each with its four roles, the people's load, Ana's request to take Source review for FR fees, and the
// distribution baton proposes. The items are the work board's own (worlds/work.ts), so the board, the list and Who
// does what show the same work. Test data only.
import {createHash} from 'node:crypto';
import type {AssigneeRef, ChangelogEntry, DistributionPreview, DistributionUnit, Load, MemberRef, PlanWork, Request, Run, WorkUnit} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {AGENTS as WORLD_AGENTS, at, members, ref, teams, type AgentKey, type Person} from '../world.ts';
import {assignee, buildWorkCards} from './work.ts';
import {BENCHMARKS_RUN as RUN, answered, benchmarksRun, lengthened, runsState} from './runs.ts';

export const LAUNCH_PLAN = 'P-ii8w0plan01';
export const LAUNCH_PROJECT = 'prj_eu_fee_launch';

/** The items of the plan, in its rank order. */
export const PLAN_ITEMS = [
  'RS-ii8vx2k4m9pq',
  'RS-ii8w0b7qnv5c',
  'RS-ii8w0a1mzk3d',
  'DOC-ii8w0c3fbyxa',
  'DOC-ii8w0cbx4twn',
  'DAT-ii8w0d9kq2re',
  'DAT-ii8w0dmw3vxa',
  'F-ii8w0f5tz7mo',
  'F-ii8w0fqy8nb2',
] as const;

const BENCHMARKS_RUN = RUN;
const CAPS_RUN = 'run_01jfb0q4z6x8n2m4k6h8g0f2c2';

interface StepSeed {
  id: string;
  item: string;
  run: string;
  number: number;
  name: string;
  state: string;
  who: AssigneeRef | null;
  accountable: Person;
  capability: string;
}

const STEPS: StepSeed[] = [
  // The playbook's names (contracts/playbooks/market-research.v1.json); a fact check by the findings' author does not
  // count (ADR 0032 decision 5), so Ben Okafor's Claude Cowork has it.
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0s006', item: 'RS-ii8vx2k4m9pq', run: BENCHMARKS_RUN, number: 6, name: 'Fact check', state: 'running', who: assignee({person: 'ben', agent: 'ben-cowork'}), accountable: 'lea', capability: 'review'},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0s007', item: 'RS-ii8vx2k4m9pq', run: BENCHMARKS_RUN, number: 7, name: 'Write the report', state: 'pending', who: null, accountable: 'lea', capability: 'writing'},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0s008', item: 'RS-ii8vx2k4m9pq', run: BENCHMARKS_RUN, number: 8, name: 'Review and approve', state: 'pending', who: assignee({person: 'lea'}), accountable: 'lea', capability: 'review'},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0s103', item: 'F-ii8w0f5tz7mo', run: CAPS_RUN, number: 3, name: 'Review the caps', state: 'pending', who: null, accountable: 'raj', capability: 'review'},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0s105', item: 'F-ii8w0f5tz7mo', run: CAPS_RUN, number: 5, name: 'Fee caps for ES', state: 'pending', who: null, accountable: 'raj', capability: 'code'},
];

const ACCOUNTABLE: Record<string, Person> = {'F-ii8w0f5tz7mo': 'raj', 'F-ii8w0fqy8nb2': 'raj'};
const CAPABILITY: Record<string, string> = {research: 'research', writing: 'writing', analysis: 'data', software: 'code'};

/** Each person's open work of their capacity (R59.5), and their agents'. */
export const LOADS: Record<string, Load> = {
  mbr_ana: {open: 4, capacity: 5},
  mbr_ben: {open: 3, capacity: 5},
  mbr_cara: {open: 2, capacity: 4},
  mbr_lea: {open: 4, capacity: 5},
  mbr_raj: {open: 1, capacity: 5},
  [WORLD_AGENTS['ana-claude'].id]: {open: 1, capacity: 3},
  [WORLD_AGENTS['ben-codex'].id]: {open: 3, capacity: 3},
  [WORLD_AGENTS['ben-cowork'].id]: {open: 1, capacity: 3},
  [WORLD_AGENTS['lea-cowork'].id]: {open: 1, capacity: 3},
  [WORLD_AGENTS['cara-code'].id]: {open: 2, capacity: 2},
};

/** Who may take work in EU fee launch: its contributors and maintainers, and their agents (Tom is a viewer). */
export const ELIGIBLE: AssigneeRef[] = [
  assignee({person: 'ana'})!,
  assignee({person: 'ben'})!,
  assignee({person: 'cara'})!,
  assignee({person: 'lea'})!,
  assignee({person: 'raj'})!,
  assignee({person: 'ana', agent: 'ana-claude'})!,
  assignee({person: 'ben', agent: 'ben-codex'})!,
  assignee({person: 'lea', agent: 'lea-cowork'})!,
  assignee({person: 'cara', agent: 'cara-code'})!,
];

/**
 * Every agent of the world, each on its device or connector, with what it can do and the surfaces it runs on by their
 * product names, sorted (listAgents, R46.1, R46.4); a chat through the Claude connector is claude.ai (D1039).
 */
const CAN_DO: Record<AgentKey, {capabilities: string[]; surfaces: string[]; capacity: number; created: string}> = {
  'lea-cowork': {capabilities: ['review', 'writing'], surfaces: ['claude.ai'], capacity: 3, created: '2026-12-20T09:05:00Z'},
  'lea-code': {capabilities: ['code', 'review', 'writing'], surfaces: ['Claude Code'], capacity: 3, created: '2026-11-02T09:10:00Z'},
  'ana-claude': {capabilities: ['research', 'review', 'writing'], surfaces: ['claude.ai'], capacity: 3, created: '2026-12-17T09:05:00Z'},
  'ana-code': {capabilities: ['code', 'research'], surfaces: ['Claude Code'], capacity: 3, created: '2026-11-02T09:10:00Z'},
  'ana-codex': {capabilities: ['code'], surfaces: ['Codex CLI', 'Codex cloud'], capacity: 3, created: '2026-11-20T09:10:00Z'},
  'ben-codex': {capabilities: ['code', 'data', 'review'], surfaces: ['Codex CLI'], capacity: 3, created: '2026-11-02T09:10:00Z'},
  'ben-cowork': {capabilities: ['research', 'review'], surfaces: ['claude.ai'], capacity: 3, created: '2026-12-15T09:05:00Z'},
  'ben-chatgpt': {capabilities: ['data', 'writing'], surfaces: ['ChatGPT'], capacity: 3, created: '2026-12-16T09:05:00Z'},
  'tom-cowork': {capabilities: ['writing'], surfaces: ['claude.ai'], capacity: 2, created: '2026-12-19T09:05:00Z'},
  'cara-code': {capabilities: ['code'], surfaces: ['Claude Code on the web'], capacity: 2, created: '2026-11-02T09:10:00Z'},
};
export const AGENTS = (Object.keys(WORLD_AGENTS) as AgentKey[]).map((key) => {
  const agent = WORLD_AGENTS[key];
  return {id: agent.id, member: agent.member, host_kind: agent.host_kind, label: agent.label, device: agent.device, capabilities: CAN_DO[key].capabilities, surfaces: CAN_DO[key].surfaces, capacity: CAN_DO[key].capacity, created_at: CAN_DO[key].created, version: 1};
});

export const holderKey = (who: AssigneeRef | null | undefined): string => (!who ? 'nobody' : who.kind === 'team' ? `team:${who.team?.id}` : who.agent ? `agent:${who.agent.id}` : `person:${who.member?.id}`);

const personOf = (id: string | undefined): Person | null => (Object.keys(members) as Person[]).find((one) => members[one].id === id) ?? null;

export function freeCapacity(who: AssigneeRef): number {
  const person = LOADS[who.member?.id ?? ''];
  const own = who.agent ? LOADS[who.agent.id] : null;
  const free = person ? person.capacity - person.open : 0;
  return own ? Math.min(free, own.capacity - own.open) : free;
}

export interface PlanWorkWorld {
  units: WorkUnit[];
  requests: Request[];
  changes: Map<string, ChangelogEntry[]>;
  openToTake: boolean;
  settingsVersion: number;
}

const CAPS_GOAL: Run['goal'] = {text: 'Fee caps for DE and NL', author: ref('raj')};
const CLOSED = new Set(['done', 'skipped', 'succeeded', 'failed', 'abandoned', 'canceled']);

/** The first step not yet closed that a pending step depends on, in number order (D516); null for any other step. */
function waitsFor(run: Run | null, number: number, state: string): WorkUnit['waits_for'] {
  if (!run || state !== 'pending') return null;
  const own = run.steps.find((one) => one.number === number);
  const open = run.steps.filter((one) => own?.depends_on?.includes(one.number) && !CLOSED.has(one.state)).sort((a, b) => a.number - b.number)[0];
  return open ? {number: open.number, name: open.name} : null;
}

function buildUnits(): WorkUnit[] {
  const cards = new Map(buildWorkCards().map((card) => [card.id, card]));
  const units: WorkUnit[] = [];
  for (const id of PLAN_ITEMS) {
    const card = cards.get(id)!;
    const accountable = ref(ACCOUNTABLE[id] ?? 'lea');
    units.push({
      unit: `item:${id}`,
      kind: 'item',
      id,
      title: card.title,
      item: null,
      run_goal: null,
      waits_for: null,
      run: STEPS.find((step) => step.item === id)?.run ?? null,
      project: LAUNCH_PROJECT,
      plan: LAUNCH_PLAN,
      state: card.state,
      responsible: card.responsible ?? null,
      accountable,
      consulted: id === 'F-ii8w0fqy8nb2' ? [assignee({person: 'cara'})!] : [],
      informed: id === 'F-ii8w0fqy8nb2' ? [assignee({person: 'lea'})!] : [],
      due_date: card.due_date ?? null,
      overdue: card.overdue,
      milestone: card.milestone ? {id: card.milestone.id, name: card.milestone.name} : null,
      capability: CAPABILITY[card.type] ?? null,
      estimate_minutes: null,
      take_requests_open: id === 'RS-ii8w0b7qnv5c' ? 1 : 0,
      version: 3,
    } as WorkUnit);
    const moment = id === 'RS-ii8vx2k4m9pq' ? benchmarksRun(runsState.moment, () => undefined) : null;
    for (const step of STEPS.filter((one) => one.item === id)) {
      const state = moment?.steps.find((one) => one.id === step.id)?.state ?? step.state;
      units.push({
        unit: `step:${step.id}`,
        kind: 'step',
        id: step.id,
        title: step.name,
        item: {id, title: card.title},
        run_goal: moment?.goal ?? CAPS_GOAL,
        // The fee caps run's steps depend on none, so only the benchmarks run's pending steps wait.
        waits_for: waitsFor(moment, step.number, state),
        run: step.run,
        project: LAUNCH_PROJECT,
        plan: LAUNCH_PLAN,
        state,
        responsible: step.who,
        accountable: ref(step.accountable),
        consulted: [],
        informed: [],
        due_date: null,
        overdue: false,
        milestone: null,
        capability: step.capability,
        estimate_minutes: null,
        take_requests_open: 0,
        version: 2,
        number: step.number,
      } as WorkUnit);
    }
  }
  return units;
}

/** Ana asks Lea, the plan's owner, to take Source review for FR fees (R56.3). */
function buildRequests(): Request[] {
  return [
    {
      id: 'req_01jfb0q4z6x8n2m4k6h8g0take1',
      kind: 'take',
      project: LAUNCH_PROJECT,
      subject: 'item:RS-ii8w0b7qnv5c',
      from: {member: ref('ana'), agent: null, device: null, session: null, trust: 'console', at: at(-30)},
      to: {member: ref('lea'), team: null, agent: null},
      text: {text: 'I have the FR sources open already from the benchmarks.', author: ref('ana')},
      due_at: at(24 * 60 - 30),
      state: 'open',
      created_at: at(-30),
      version: 1,
      take: {unit: 'item:RS-ii8w0b7qnv5c', for: 'person', requester_load: LOADS['mbr_ana'], decider_basis: 'plan_owner', passed_over: []},
    } as unknown as Request,
  ];
}

const change = (minutes: number, by: Person, via: string, to: Person | null, reason: string | null): ChangelogEntry =>
  ({
    at: at(minutes),
    attribution: {member: ref(by), agent: null, device: null, session: null, trust: 'console', at: at(minutes)},
    type: 'item.assigned',
    change: {via, assignee_to: to ? assignee({person: to}) : null},
    reason: reason ? {text: reason, author: ref(by)} : null,
    entry: `jre_01jfb0q4z6x8n2m4k6h8g0c${String(Math.abs(minutes) % 1000).padStart(3, '0')}`,
  }) as unknown as ChangelogEntry;

function buildChanges(): Map<string, ChangelogEntry[]> {
  return new Map([
    ['RS-ii8w0a1mzk3d', [change(-62, 'lea', 'assign', 'ana', 'Ana has the DE contacts.')]],
    ['F-ii8w0fqy8nb2', [change(-17 * 60 - 32, 'lea', 'distribution', 'raj', 'Ana is out until Thursday; spreading her steps.')]],
    ['DAT-ii8w0dmw3vxa', [change(-46 * 60 - 40, 'ben', 'hand_back', null, 'Out of scope for the Jan 15 proposal.'), change(-48 * 60, 'lea', 'assign', 'ben', null)]],
  ]);
}

export function buildPlanWorkWorld(): PlanWorkWorld {
  return {units: buildUnits(), requests: buildRequests(), changes: buildChanges(), openToTake: false, settingsVersion: 2};
}

export const planWorkState: {world: PlanWorkWorld} = {world: buildPlanWorkWorld()};

/** Each responsible person on the plan with their load, in name order (never by load, R36.2). */
export function planLoads(units: readonly WorkUnit[]): {person: MemberRef; load: Load}[] {
  const people = new Map<string, MemberRef>();
  for (const unit of units) if (unit.responsible?.member && unit.responsible.kind !== 'team') people.set(unit.responsible.member.id, unit.responsible.member);
  return [...people.values()].sort((a, b) => a.display_name.localeCompare(b.display_name)).map((person) => ({person, load: LOADS[person.id] ?? {open: 0, capacity: 5}}));
}

export function planWork(world: PlanWorkWorld): PlanWork {
  const open = new Set(['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'pending', 'running', 'unverified']);
  const byState: Record<string, number> = {};
  for (const unit of world.units) byState[unit.state] = (byState[unit.state] ?? 0) + 1;
  return {
    plan: {id: LAUNCH_PLAN, title: 'EU fee launch plan', owner: ref('lea'), owner_active: true, open_to_take: world.openToTake},
    units: world.units,
    runs: [BENCHMARKS_RUN, CAPS_RUN],
    totals: {
      by_state: byState,
      unassigned: world.units.filter((unit) => !unit.responsible && open.has(unit.state)).length,
      overdue: world.units.filter((unit) => unit.overdue).length,
      blocked: world.units.filter((unit) => unit.state === 'blocked').length,
      take_requests_waiting: world.requests.filter((request) => request.state === 'open').length,
      load: planLoads(world.units),
    },
    next_cursor: null,
  } as PlanWork;
}

const NOT_STARTED = new Set(['backlog', 'ready', 'pending']);

/** Why a unit is left alone, in the server's fixed words (R55.2). */
function leftAlone(unit: WorkUnit, reassign: boolean): string | null {
  if (!NOT_STARTED.has(unit.state)) return 'work someone is doing changes hands only by a handoff.';
  if (unit.id === 'DOC-ii8w0c3fbyxa') return 'under Lea Park’s lock.';
  if (unit.responsible && !reassign) return 'assigned, and “Also reassign work nobody has started” is off.';
  if (unit.kind === 'step' && unit.responsible?.member?.id === unit.accountable?.id) return `${unit.accountable?.display_name} is its accountable.`;
  return null;
}

/** Who baton proposes for a unit: the first eligible holder with the capability and the most free capacity. */
function propose(unit: WorkUnit, by: readonly string[]): {proposed: AssigneeRef | null; why: string} {
  if (!by.includes('capability') && !by.includes('load')) return {proposed: null, why: 'Pick someone'};
  const capability = unit.capability ?? 'research';
  const able = ELIGIBLE.filter((who) => {
    if (!by.includes('capability')) return true;
    const agent = who.agent ? AGENTS.find((one) => one.id === who.agent?.id) : null;
    const person = personOf(who.member?.id);
    // A code step goes to coding agents; people list software, which code steps do not ask for.
    const can = agent ? agent.capabilities : person ? (members[person].capabilities ?? []) : [];
    return can.includes(capability);
  });
  const room = able.filter((who) => who.member?.id !== 'mbr_raj' && freeCapacity(who) > 0).sort((a, b) => freeCapacity(b) - freeCapacity(a) || holderKey(a).localeCompare(holderKey(b)));
  const first = room[0];
  if (!first) return {proposed: null, why: `No one with ${capability} has free capacity: Raj Mehta is away until Jan 6.`};
  return {proposed: first, why: `has ${capability}; free capacity ${freeCapacity(first)}`};
}

/** SHA-256 of what a preview read: each unit's responsible and version, so a change in between makes it stale. */
export function inputsDigest(world: PlanWorkWorld): string {
  return createHash('sha256').update(JSON.stringify(world.units.map((unit) => [unit.unit, holderKey(unit.responsible), unit.version]))).digest('hex');
}

export function preview(world: PlanWorkWorld, by: readonly string[], reassign: boolean, position: number): DistributionPreview {
  const units: DistributionUnit[] = world.units.map((unit) => {
    const alone = leftAlone(unit, reassign);
    const candidates = ELIGIBLE.map((holder) => ({holder, free_capacity: freeCapacity(holder), load: LOADS[holder.agent?.id ?? holder.member?.id ?? ''] ?? {open: 0, capacity: 5}}));
    if (alone) return {unit, current: unit.responsible ?? null, proposed: null, why: alone, offered: false, candidates: []};
    const {proposed, why} = propose(unit, by);
    const same = proposed && holderKey(proposed) === holderKey(unit.responsible);
    return {unit, current: unit.responsible ?? null, proposed: same ? null : proposed, why: same ? 'stays: already the best fit' : why, offered: true, candidates};
  });
  const offered = units.filter((one) => one.offered);
  return {
    plan: LAUNCH_PLAN,
    basis: {position, by: [...by], reassign_not_started: reassign, inputs_sha256: inputsDigest(world)},
    units,
    remaining: 0,
    message: offered.length ? null : 'This plan has no work to assign.',
    can_apply: true,
  } as DistributionPreview;
}

export const teamRef = {id: teams[0].id, name: teams[0].name};

/** The runs of the plan's items (getRun): EU fee benchmarks whole, at the scenario's moment; the fee caps run's steps. */
export function runOf(world: PlanWorkWorld, id: string): Run | null {
  const responsible = (step: string) => {
    const unit = world.units.find((one) => one.id === step);
    return unit ? (unit.responsible ?? null) : undefined;
  };
  if (id === BENCHMARKS_RUN) return lengthened(answered(benchmarksRun(runsState.moment, responsible)));
  const steps = STEPS.filter((step) => step.run === id);
  if (!steps.length) return null;
  const states = steps.map((step) => world.units.find((unit) => unit.id === step.id)?.state ?? step.state);
  return {
    id,
    session: 'ses_01jfb0q4z6x8n2m4k6h8g0f2c2',
    owner: ref('raj'),
    project: LAUNCH_PROJECT,
    plan: LAUNCH_PLAN,
    item: steps[0].item,
    goal: CAPS_GOAL,
    mode: 'auto',
    state: 'running',
    headline: `now ${steps[0].number}. ${steps[0].name}`,
    progress: {done: 2, counted: 5, skipped: 0, running: [], active_minutes: 90},
    started_at: '2026-12-19T09:00:00Z',
    started_by: {member: ref('raj'), agent: null, device: null, session: null, trust: 'console', at: '2026-12-19T09:00:00Z'},
    ended_at: null,
    ended_by: null,
    end_reason: null,
    version: 3,
    playbook: 'baton:playbook/code-change@1',
    steps: steps.map((step, index) => ({id: step.id, number: step.number, name: step.name, state: states[index], depends_on: [], needs_recheck: false, skip_reason: null, version: 2, assignee: responsible(step.id) ?? null, performer: {capability: step.capability}})),
  } as unknown as Run;
}
