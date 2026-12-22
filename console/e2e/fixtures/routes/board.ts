// The work board of EU fee launch (getBoard) and moving a card (moveItem), with the state machine's moves, a lock
// that keeps work someone is doing from changing hands, and the work-in-progress limit that warns and never blocks.
import type {AssigneeRef, Board, BoardCard, BoardLane, WorkItem} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {members, ref, teams, type Person} from '../world.ts';
import {INITIAL_LANE_LIMITS, INITIAL_LIMITS, MOVES, assignee, buildWorkCards, lockOf, workState} from '../worlds/work.ts';

export function reset(_reader: Person, _scenario: Scenario): void {
  workState.cards = buildWorkCards();
  workState.limits = {...INITIAL_LIMITS};
  workState.laneLimits = {...INITIAL_LANE_LIMITS};
  workState.limitsVersion = 3;
}

const ORDER: BoardCard['state'][] = ['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done', 'canceled'];
const LABELS: Record<BoardCard['state'], string> = {
  backlog: 'Backlog',
  ready: 'Ready',
  in_progress: 'In progress',
  blocked: 'Blocked',
  in_review: 'In review',
  done: 'Done',
  canceled: 'Canceled',
};
const LOADS: Partial<Record<Person, [number, number]>> = {ana: [4, 5], ben: [3, 5], cara: [2, 4], lea: [4, 5], raj: [1, 5]};
const LAUNCH = 'prj_eu_fee_launch';

function laneKey(card: BoardCard, by: string): string {
  const who = card.responsible;
  if (by === 'none') return 'all';
  if (by === 'milestone') return card.milestone?.id ?? 'none';
  if (by === 'plan') return card.plan?.id ?? 'none';
  if (!who) return 'unassigned';
  if (who.kind === 'team') return who.team!.id;
  return who.member!.id;
}

function lanesOf(cards: readonly BoardCard[], by: string, states: readonly BoardCard['state'][], everyone: boolean): BoardLane[] {
  const cell = (key: string, state: BoardCard['state']) => {
    const inCell = cards.filter((card) => laneKey(card, by) === key && card.state === state);
    const laneLimit = workState.laneLimits[state] ?? null;
    return {state, count: inCell.length, lane_limit: laneLimit, over_limit: laneLimit !== null && inCell.length > laneLimit, cards: inCell, next_cursor: null};
  };
  const lane = (key: string, kind: BoardLane['kind'], label: string, holder: AssigneeRef | null, load: [number, number] | null): BoardLane => ({
    key,
    kind,
    label,
    holder,
    load: load ? {open: load[0], capacity: load[1]} : null,
    cells: states.map((state) => cell(key, state)),
  });
  if (by === 'none') return [lane('all', 'all', 'All work', null, null)];
  if (by === 'milestone' || by === 'plan') {
    const keys = [...new Set(cards.map((card) => laneKey(card, by)))];
    return keys.map((key) => {
      const sample = cards.find((card) => laneKey(card, by) === key)!;
      const label = by === 'plan' ? (sample.plan?.title ?? 'In no plan') : (sample.milestone?.name ?? 'No milestone');
      return lane(key, by, label, null, null);
    });
  }
  const lanes: BoardLane[] = [];
  if (everyone || cards.some((card) => !card.responsible)) lanes.push(lane('unassigned', 'unassigned', 'Nobody yet', null, null));
  for (const team of teams) {
    if (cards.some((card) => card.responsible?.kind === 'team' && card.responsible.team?.id === team.id)) {
      lanes.push(lane(team.id, 'team', `${team.name} team`, {kind: 'team', member: null, team: {id: team.id, name: team.name}, agent: null}, null));
    }
  }
  const people = (Object.keys(members) as Person[])
    .filter((person) => cards.some((card) => card.responsible?.member?.id === members[person].id) || (everyone && LOADS[person]))
    .sort((a, b) => members[a].display_name.localeCompare(members[b].display_name));
  for (const person of people) {
    lanes.push(lane(members[person].id, 'person', members[person].display_name, assignee({person}), LOADS[person] ?? null));
  }
  return lanes;
}

const work: RouteModule = async ({path, method, url, json, problem, scenario, reader, body}) => {
  // The board's WIP limits as a whole set, checked against the version the client read (putBoardLimits).
  if (path === '/v1/board/limits' && method === 'PUT') {
    const input = (await body()) as {columns?: {state: BoardCard['state']; limit: number | null; lane_limit?: number | null}[]; base_version?: number};
    if (input.base_version !== undefined && input.base_version !== workState.limitsVersion) return (problem(412, 'stale-version'), true);
    workState.limits = Object.fromEntries((input.columns ?? []).filter((column) => column.limit !== null).map((column) => [column.state, column.limit]));
    workState.laneLimits = Object.fromEntries((input.columns ?? []).filter((column) => column.lane_limit !== undefined && column.lane_limit !== null).map((column) => [column.state, column.lane_limit]));
    workState.limitsVersion += 1;
    return (json(200, {scope: {kind: 'project', id: LAUNCH}, columns: input.columns ?? [], version: workState.limitsVersion}), true);
  }
  if (path === '/v1/board' && method === 'GET') {
    if (scenario === 'error') return (problem(500, 'unavailable'), true);
    if (scenario === 'denied') return (problem(403, 'forbidden'), true);
    if (scenario === 'slow') await new Promise((resolve) => setTimeout(resolve, 15_000));
    const project = url.searchParams.get('project');
    const mine = url.searchParams.get('mine') === 'true';
    const by = url.searchParams.get('by') ?? (mine ? 'none' : 'person');
    const hidden = new Set((url.searchParams.get('columns') ?? 'backlog,canceled').split(',').filter(Boolean));
    const asOf = url.searchParams.get('as_of');
    let cards = scenario === 'empty' || scenario === 'new-org' || (project && project !== LAUNCH) ? [] : workState.cards;
    if (mine) cards = cards.filter((card) => card.responsible?.member?.id === members[reader].id);
    const milestone = url.searchParams.get('milestone');
    if (milestone) cards = cards.filter((card) => card.milestone?.id === milestone);
    const responsible = url.searchParams.get('responsible');
    if (responsible) cards = cards.filter((card) => (responsible === 'unassigned' ? !card.responsible : card.responsible?.member?.id === responsible || card.responsible?.team?.id === responsible));
    if (url.searchParams.get('overdue') === 'true') cards = cards.filter((card) => card.overdue);
    if (url.searchParams.get('blocked') === 'true') cards = cards.filter((card) => card.state === 'blocked');
    const states = ORDER.filter((state) => !hidden.has(state));
    const readOnly = !!asOf;
    const shown = readOnly ? cards.map((card) => ({...card, moves: []})) : cards;
    const answer: Board = {
      scope: mine ? {kind: 'mine', id: null, label: 'My work'} : {kind: 'project', id: LAUNCH, label: 'EU fee launch'},
      by: by as Board['by'],
      columns: states.map((state) => {
        const count = shown.filter((card) => card.state === state).length;
        const limit = workState.limits[state] ?? null;
        return {state, label: LABELS[state], count, limit, lane_limit: workState.laneLimits[state] ?? null, over_limit: limit !== null && count > limit};
      }),
      lanes: lanesOf(shown, by, states, !mine && !milestone && !responsible),
      read_only: readOnly,
      read_only_reason: readOnly ? 'as_of' : null,
      lane_moves: by === 'person' || by === 'team' || by === 'agent',
      limits_version: workState.limitsVersion,
      generated_at: '2026-12-21T09:42:05Z',
    };
    json(200, answer, asOf ? {'Baton-As-Of': '2026-12-20T16:00:00Z', 'Baton-Journal-Position': '1204330'} : {});
    return true;
  }
  const move = /^\/v1\/items\/([^/:]+):move$/.exec(path);
  if (move && method === 'POST') {
    const card = workState.cards.find((one) => one.id === move[1]);
    if (!card) return (problem(404, 'not-found'), true);
    const request = (await body()) as {event?: string; responsible?: {member?: string; team?: string} | null; after?: string; before?: string};
    const next = {...card};
    if (request.event) {
      const step = MOVES[card.state].find((one) => one.event === request.event);
      if (!step) return (problem(409, 'transition-not-allowed', {detail: `${card.title} cannot go from ${LABELS[card.state]} that way.`}), true);
      next.state = step.to;
      next.moves = MOVES[step.to];
    }
    if (request.responsible !== undefined) {
      const lock = lockOf(card.id);
      if (lock) return (problem(409, 'item-locked', {detail: `${lock} is working on it: ask for a handoff instead.`}), true);
      const to = request.responsible;
      const person = to?.member ? (Object.keys(members) as Person[]).find((one) => members[one].id === to.member) : undefined;
      next.responsible = !to ? null : to.team ? assignee({team: 'payments'}) : person ? assignee({person}) : card.responsible;
    }
    next.version = card.version + 1;
    workState.cards = workState.cards.map((one) => (one.id === card.id ? next : one));
    if (request.before) {
      const others = workState.cards.filter((one) => one.id !== card.id);
      const at = others.findIndex((one) => one.id === request.before);
      workState.cards = [...others.slice(0, Math.max(0, at)), next, ...others.slice(Math.max(0, at))];
    }
    const inColumn = workState.cards.filter((one) => one.state === next.state).length;
    const limit = workState.limits[next.state];
    const item = {
      id: next.id,
      type: next.type,
      project: LAUNCH,
      title: next.title,
      state: next.state,
      bucket: 'now',
      priority: next.priority,
      criteria: [],
      allowed_transitions: [],
      labels: next.labels,
      watching: false,
      created_at: '2026-12-01T09:00:00Z',
      updated_at: '2026-12-21T09:42:05Z',
      version: next.version,
    } as unknown as WorkItem;
    json(200, {
      item,
      card: next,
      take_request: null,
      warnings: limit && inColumn > limit && card.state !== next.state ? [{code: 'over_wip_limit', text: `${LABELS[next.state]} is over its limit of ${limit}.`}] : [],
    });
    return true;
  }
  void ref;
  return false;
};

export default work;
