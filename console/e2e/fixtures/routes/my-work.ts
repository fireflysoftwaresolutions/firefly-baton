// My work for the fixture world (listAssignments, console.md "My work"): the open items and steps whose responsible
// is the reader or one of their agents, in every project, in the read's order, with the counts of its context line
// and its team line. Items come from EU fee launch's board and the other projects' items; steps from the plan's runs,
// so a step given with Give to… shows here at once; and one run with no item, Ben's check of the v13 extract, whose
// step 2 is Ana's (AC-421). In the run-long scenario every name is three times its usual length. Test data only.
import type {AssigneeRef, Run, WorkUnit} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule} from '../server.ts';
import {at, members, ref, teams, type Person} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {LAUNCH_PROJECT, planWorkState, runOf} from '../worlds/plan-work.ts';
import {BENCHMARKS_RUN, runsState} from '../worlds/runs.ts';
import {workState} from '../worlds/work.ts';

/** Today in Madrid at the fixture moment: an earlier due date is overdue. */
const TODAY = '2026-12-21';
const OPEN = new Set(['ready', 'in_progress', 'blocked', 'in_review', 'pending', 'running', 'unverified']);
const CLOSED = new Set(['done', 'skipped', 'succeeded', 'failed', 'abandoned', 'canceled']);
/** The organization's names for its item types (ItemType.name). */
const TYPE_NAMES: Record<string, string> = {research: 'Research', writing: 'Writing', analysis: 'Analysis', software: 'Software', task: 'Task', bug: 'Bug', feature: 'Feature', deliverable: 'Deliverable', spike: 'Spike'};

/** Ben's check of the v13 extract of sales.orders: a run in EU fee launch with no item and no plan. */
export const EXTRACT_RUN = 'run_01jfb0q4z6x8n2m4k6h8g0f2d3';
const EXTRACT_GOAL = 'Check the v13 extract of sales.orders';
const EXTRACT_STEPS = [
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0c001', number: 1, name: 'Load the v13 extract', state: 'done', who: 'ben' as Person},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0c002', number: 2, name: 'Compare row counts with v12', state: 'running', who: 'ana' as Person},
  {id: 'stp_01jfb0q4z6x8n2m4k6h8g0c003', number: 3, name: 'Note the differences for the volumes analysis', state: 'pending', who: null},
];

const thrice = (text: string) => (runsState.long ? [text, text, text].join(' ') : text);
const person = (who: Person): AssigneeRef => ({kind: 'person', member: ref(who), team: null, agent: null});

function extractRun(): Run {
  return {
    id: EXTRACT_RUN,
    session: 'ses_01jfb0q4z6x8n2m4k6h8g0f2d3',
    owner: ref('ben'),
    project: LAUNCH_PROJECT,
    plan: null,
    item: null,
    goal: {text: EXTRACT_GOAL, author: ref('ben')},
    mode: 'auto',
    kind_of_work: 'data',
    state: 'running',
    headline: 'now 2. Compare row counts with v12',
    progress: {done: 1, counted: 3, skipped: 0, running: [2], active_minutes: 35},
    started_at: at(-50),
    started_by: {member: ref('ben'), agent: null, device: null, session: null, trust: 'console', at: at(-50)},
    ended_at: null,
    ended_by: null,
    end_reason: null,
    version: 2,
    playbook: 'baton:playbook/data-analysis@1',
    steps: EXTRACT_STEPS.map((one) => ({id: one.id, number: one.number, name: one.name, state: one.state, depends_on: one.number > 1 ? [one.number - 1] : [], needs_recheck: false, skip_reason: null, version: 2, assignee: one.who ? person(one.who) : null, performer: {capability: 'data'}})),
  } as unknown as Run;
}

/** Every open item and step of the world with its roles, as listAssignments reads them before the reader's filter. */
function everyUnit(): WorkUnit[] {
  const world = planWorkState.world;
  const cards = new Map(workState.cards.map((card) => [card.id, card]));
  const base = {accountable: null, consulted: [], informed: [], milestone: null, capability: null, estimate_minutes: null, take_requests_open: 0, version: 1, plan: null, run_goal: null, waits_for: null};
  const units: WorkUnit[] = [];
  for (const card of workState.cards) {
    units.push({...base, unit: `item:${card.id}`, kind: 'item', id: card.id, number: null, title: thrice(card.title), run: null, item_type: {key: card.type, name: TYPE_NAMES[card.type] ?? card.type}, item: null, project: LAUNCH_PROJECT, plan: card.plan?.id ?? null, state: card.state, responsible: card.responsible ?? null, due_date: card.due_date ?? null, overdue: card.overdue, version: card.version});
  }
  for (const item of itemsState.world.items) {
    if (cards.has(item.id) || !item.project) continue;
    const who = item.assignee ? ({kind: item.assignee.team ? 'team' : item.assignee.agent ? 'agent' : 'person', member: item.assignee.member ?? null, team: item.assignee.team ?? null, agent: item.assignee.agent ?? null} as AssigneeRef) : null;
    units.push({...base, unit: `item:${item.id}`, kind: 'item', id: item.id, number: null, title: thrice(item.title), run: null, item_type: {key: item.type, name: TYPE_NAMES[item.type] ?? item.type}, item: null, project: item.project.id, state: item.state, responsible: who, due_date: item.due_date ?? null, overdue: !!item.due_date && item.due_date < TODAY, version: item.version});
  }
  for (const step of world.units.filter((unit) => unit.kind === 'step')) {
    const owner = world.units.find((unit) => unit.kind === 'item' && unit.run === step.run);
    const card = owner ? cards.get(owner.id) : undefined;
    const run = step.run ? runOf(world, step.run) : null;
    units.push({...step, title: thrice(step.title), item: owner ? {id: owner.id, title: thrice(card?.title ?? owner.title)} : null, item_type: null, run_goal: null, waits_for: waitsFor(run, step), due_date: card?.due_date ?? null, overdue: !!card?.overdue});
  }
  const extract = extractRun();
  for (const one of EXTRACT_STEPS) {
    units.push({...base, unit: `step:${one.id}`, kind: 'step', id: one.id, number: one.number, title: thrice(one.name), run: EXTRACT_RUN, item_type: null, item: null, run_goal: {text: thrice(EXTRACT_GOAL), author: ref('ben')}, project: LAUNCH_PROJECT, state: one.state, responsible: one.who ? person(one.who) : null, waits_for: waitsFor(extract, {state: one.state, number: one.number}), due_date: null, overdue: false});
  }
  return units;
}

/** The first step not yet closed that a pending step depends on, in number order (D516); null for any other step. */
function waitsFor(run: Run | null, step: Pick<WorkUnit, 'state' | 'number'>): WorkUnit['waits_for'] {
  if (!run || step.state !== 'pending') return null;
  const own = run.steps.find((one) => one.number === step.number);
  const open = run.steps.filter((one) => own?.depends_on?.includes(one.number) && !CLOSED.has(one.state)).sort((a, b) => a.number - b.number)[0];
  // runOf already lengthens the benchmarks run's names in the run-long scenario.
  return open ? {number: open.number, name: run.id === BENCHMARKS_RUN ? open.name : thrice(open.name)} : null;
}

/** listAssignments' order (x-baton-sort): due date, undated last; items before steps; a run's steps by number; the unit. */
function inOrder(a: WorkUnit, b: WorkUnit): number {
  const due = (unit: WorkUnit) => unit.due_date ?? '9999-12-31';
  return due(a).localeCompare(due(b)) || a.kind.localeCompare(b.kind) || (a.run ?? '').localeCompare(b.run ?? '') || (a.number ?? 0) - (b.number ?? 0) || a.unit.localeCompare(b.unit);
}

const myWork: RouteModule = async ({path, method, url, reader, scenario, json, problem}) => {
  if (path === `/v1/runs/${EXTRACT_RUN}` && method === 'GET') return (json(200, extractRun()), true);
  if (path !== '/v1/assignments' || method !== 'GET') return false;
  if (scenario === 'error') return (problem(500, 'unavailable'), true);
  if (scenario === 'denied') return (problem(403, 'forbidden'), true);
  if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
  const params = url.searchParams;
  const me = members[reader].id;
  const working = new Set(teams.filter((team) => (team.members ?? []).some((one) => one.member.id === me && one.role !== 'viewer')).map((team) => team.id));
  const all = scenario === 'empty' || scenario === 'new-org' ? [] : everyUnit().filter((unit) => OPEN.has(unit.state));
  // The reader and their agents (holder=me), never work given to a team they are in (D472).
  const mine = all.filter((unit) => unit.responsible && unit.responsible.kind !== 'team' && unit.responsible.member?.id === me).sort(inOrder);
  const team = all.filter((unit) => unit.responsible?.kind === 'team' && working.has(unit.responsible.team?.id ?? ''));
  const offset = Number(params.get('cursor') ?? 0);
  const limit = Number(params.get('limit') ?? 50);
  const first = !params.get('cursor') && (params.get('role') ?? 'responsible') === 'responsible' && params.get('open') !== 'false' && !params.get('as_of');
  return (
    json(200, {
      items: mine.slice(offset, offset + limit),
      next_cursor: offset + limit < mine.length ? String(offset + limit) : null,
      counts: first
        ? {items: mine.filter((unit) => unit.kind === 'item').length, steps: mine.filter((unit) => unit.kind === 'step').length, team_items: team.filter((unit) => unit.kind === 'item').length, team_steps: team.filter((unit) => unit.kind === 'step').length}
        : null,
    }),
    true
  );
};

export default myWork;
