// The work board of a project (getBoard) and moving a card (moveItem), with the state machine's moves, a lock that
// keeps work someone is doing from changing hands, and the work-in-progress limit that warns and never blocks. EU
// fee launch's cards come from worlds/work.ts; every other project's from its items in worlds/items.ts, so a
// project's board, its work list, its items and My work read the same work, as the server's one table of items does.
import type {AssigneeRef, Board, BoardCard, BoardLane, WorkItem} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {members, ref, teams, type Person} from '../world.ts';
import {itemsState} from '../worlds/items.ts';
import {INITIAL_LANE_LIMITS, INITIAL_LIMITS, MOVES, assignee, buildWorkCards, lockHolderOf, workState} from '../worlds/work.ts';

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
/** Today in Madrid at the fixture moment: an earlier due date is overdue. */
const TODAY = '2026-12-21';

/** An item of a project other than EU fee launch (worlds/items.ts) as its board reads it. */
function itemCard(item: WorkItem, index: number): BoardCard {
  const who = item.assignee;
  const responsible: AssigneeRef | null = who ? {kind: who.team ? 'team' : who.agent ? 'agent' : 'person', member: who.member ?? null, team: who.team ?? null, agent: who.agent ?? null} : null;
  const closed = item.state === 'done' || item.state === 'canceled';
  const labels = item.labels ?? [];
  return {
    id: item.id,
    title: item.title,
    type: item.type,
    source: null,
    state: item.state,
    responsible,
    lock_holder: item.lock && item.lock.holder.id !== who?.member?.id ? item.lock.holder : null,
    priority: item.priority,
    due_date: item.due_date ?? null,
    overdue: !closed && !!item.due_date && item.due_date < TODAY,
    blocked_by: item.blocked_by_open ?? [],
    milestone: item.milestone ?? null,
    plan: item.plan ?? null,
    labels: labels.slice(0, 2),
    more_labels: Math.max(0, labels.length - 2),
    steps: null,
    marks: [],
    take_requested: false,
    take_requested_by: null,
    rank: `i${String(index).padStart(4, '0')}`,
    version: item.version,
    moves: MOVES[item.state],
  };
}

/** The items of the projects other than EU fee launch, or of one of them. */
function otherItems(project: string | null): WorkItem[] {
  return itemsState.world.items.filter((item) => !!item.project && item.project.id !== LAUNCH && (!project || item.project.id === project));
}

/** The cards a board reads: one project's, or for My work every project's. */
function cardsOf(project: string | null, mine: boolean): BoardCard[] {
  const others = otherItems(project).map(itemCard);
  if (project === LAUNCH || (!project && !mine)) return workState.cards;
  return project ? others : [...workState.cards, ...others];
}

function laneKey(card: BoardCard, by: string): string {
  const who = card.responsible;
  if (by === 'none') return 'all';
  if (by === 'milestone') return card.milestone?.id ?? 'none';
  if (by === 'plan') return card.plan?.id ?? 'none';
  if (!who) return 'unassigned';
  if (who.kind === 'team') return who.team!.id;
  return who.member!.id;
}

function lanesOf(cards: readonly BoardCard[], by: string, states: readonly BoardCard['state'][], everyone: boolean, laneLimits: Partial<Record<BoardCard['state'], number>>): BoardLane[] {
  const cell = (key: string, state: BoardCard['state']) => {
    const inCell = cards.filter((card) => laneKey(card, by) === key && card.state === state);
    const laneLimit = laneLimits[state] ?? null;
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

const work: RouteModule = async ({path, method, url, json, problem, scenario, reader, body, world}) => {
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
    let cards = scenario === 'empty' || scenario === 'new-org' ? [] : cardsOf(project, mine);
    // The WIP limits are EU fee launch's (putBoardLimits); the other projects set none.
    const launch = !project || project === LAUNCH;
    const limits = launch ? workState.limits : {};
    const laneLimits = launch ? workState.laneLimits : {};
    if (mine) cards = cards.filter((card) => card.responsible?.member?.id === members[reader].id);
    const type = url.searchParams.get('type');
    if (type) cards = cards.filter((card) => card.type === type);
    const milestone = url.searchParams.get('milestone');
    if (milestone) cards = cards.filter((card) => card.milestone?.id === milestone);
    const responsible = url.searchParams.get('responsible');
    if (responsible) cards = cards.filter((card) => (responsible === 'unassigned' ? !card.responsible : card.responsible?.member?.id === responsible || card.responsible?.team?.id === responsible));
    if (url.searchParams.get('overdue') === 'true') cards = cards.filter((card) => card.overdue);
    if (url.searchParams.get('blocked') === 'true') cards = cards.filter((card) => card.state === 'blocked');
    const states = ORDER.filter((state) => !hidden.has(state));
    const readOnly = !!asOf;
    const asked = (card: BoardCard): BoardCard => ({...card, take_requested: card.take_requested_by?.id === members[reader].id});
    const shown = readOnly ? cards.map((card) => ({...asked(card), moves: []})) : cards.map(asked);
    const answer: Board = {
      scope: mine ? {kind: 'mine', id: null, label: 'My work'} : {kind: 'project', id: project ?? LAUNCH, label: world.projects.find((one) => one.id === (project ?? LAUNCH))?.name ?? 'EU fee launch'},
      by: by as Board['by'],
      columns: states.map((state) => {
        const count = shown.filter((card) => card.state === state).length;
        const limit = limits[state] ?? null;
        return {state, label: LABELS[state], count, limit, lane_limit: laneLimits[state] ?? null, over_limit: limit !== null && count > limit};
      }),
      lanes: lanesOf(shown, by, states, !mine && !milestone && !responsible, laneLimits),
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
    const other = otherItems(null).find((one) => one.id === move[1]);
    const card = workState.cards.find((one) => one.id === move[1]) ?? (other ? itemCard(other, otherItems(other.project!.id).indexOf(other)) : undefined);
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
      // An item under another member's lock changes hands only by a handoff (R54.7): 409 work-in-progress names the holder.
      const holder = lockHolderOf(card.id) ?? other?.lock?.holder ?? null;
      if (holder) return (problem(409, 'work-in-progress', {detail: "Another member holds this item's lock: the holder or a maintainer delegates it.", holder: {member: holder, your_other_session: false}}), true);
      // A contributor who moves someone else's card into their own lane may not assign it to themselves: the move
      // opens a request to take it, which Lea decides as EU fee launch's maintainer, and the card stays where it was.
      const self = members[reader].id;
      if (!other && reader !== 'lea' && request.responsible?.member === self && card.responsible?.member && card.responsible.member.id !== self) {
        const asked = {...card, take_requested: true, take_requested_by: ref(reader)};
        workState.cards = workState.cards.map((one) => (one.id === card.id ? {...one, take_requested_by: ref(reader)} : one));
        const takeRequest = {
          id: `req_take_${card.id}`,
          kind: 'take',
          project: LAUNCH,
          subject: `item:${card.id}`,
          run: null,
          from: {member: ref(reader), agent: null},
          to: {member: ref('lea'), team: null, agent: null},
          text: {text: (request as {assignment_reason?: string}).assignment_reason ?? ''},
          due_at: '2026-12-22T09:42:05Z',
          state: 'open',
          created_at: '2026-12-21T09:42:05Z',
          version: 1,
          take: {unit: `item:${card.id}`, for: 'person', decider_basis: 'maintainer', passed_over: []},
        };
        json(200, {item: {id: card.id}, card: asked, take_request: takeRequest, warnings: []});
        return true;
      }
      const to = request.responsible;
      const person = to?.member ? (Object.keys(members) as Person[]).find((one) => members[one].id === to.member) : undefined;
      next.responsible = !to ? null : to.team ? assignee({team: 'payments'}) : person ? assignee({person}) : card.responsible;
    }
    next.version = card.version + 1;
    if (other) {
      // Another project's card is its item: the item keeps the move, so its board, list, page and My work agree.
      other.state = next.state;
      other.assignee = next.responsible ? {kind: next.responsible.kind === 'lane' ? 'agent' : next.responsible.kind, member: next.responsible.member, team: next.responsible.team, agent: next.responsible.agent} : null;
      other.version = next.version;
      json(200, {item: other, card: next, take_request: null, warnings: []});
      return true;
    }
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
