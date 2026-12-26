import {
  capitalize,
  firstName,
  teamName,
  type AssigneeRef,
  type Board,
  type BoardCard,
  type CardChip,
  type IconName,
  type LaneMark,
  type WorkCard,
  type WorkColumn,
  type WorkLane,
} from 'baton-ui';

/** The kinds of work as a card names them, with their icon: a non-code kind first. */
const KINDS: Record<string, {readonly word: string; readonly icon: IconName}> = {
  research: {word: 'Research', icon: 'text-quote'},
  writing: {word: 'Writing', icon: 'file-type'},
  analysis: {word: 'Analysis', icon: 'chart-column'},
  software: {word: 'Software', icon: 'folder-git-2'},
  deliverable: {word: 'Deliverable', icon: 'package'},
  task: {word: 'Task', icon: 'list-checks'},
  bug: {word: 'Bug', icon: 'circle-alert'},
  feature: {word: 'Feature', icon: 'rocket'},
};

const STATE_WORDS: Record<BoardCard['state'], string> = {
  backlog: 'Backlog',
  ready: 'Ready',
  in_progress: 'In progress',
  blocked: 'Blocked',
  in_review: 'In review',
  done: 'Done',
  canceled: 'Canceled',
};

/** States that are open work: Ready, In progress, Blocked and In review. Done and the backlog are counted apart. */
export const OPEN_STATES: ReadonlySet<BoardCard['state']> = new Set(['ready', 'in_progress', 'blocked', 'in_review']);

/** Every column of a board, in its order (R57.2). */
export const BOARD_STATES: readonly BoardCard['state'][] = ['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done', 'canceled'];

/** The columns a reader may hide or show; the open states always show. */
export const OPTIONAL_COLUMNS: readonly BoardCard['state'][] = ['backlog', 'done', 'canceled'];

/** The board opens on Ready to Done (D165): Backlog and Canceled are hidden until the reader shows them. */
export const DEFAULT_COLUMNS: ReadonlySet<BoardCard['state']> = new Set(['ready', 'in_progress', 'blocked', 'in_review', 'done']);

/**
 * The shown columns from the address (`columns=backlog,ready,…`), with the open states always in; null when the
 * address names no column, so the remembered or the default columns apply.
 */
export function columnsFrom(value: string | null | undefined): ReadonlySet<BoardCard['state']> | null {
  const named = new Set((value ?? '').split(',').map((one) => one.trim()));
  const optional = OPTIONAL_COLUMNS.filter((state) => named.has(state));
  if (!BOARD_STATES.some((state) => named.has(state))) return null;
  return new Set(BOARD_STATES.filter((state) => OPEN_STATES.has(state) || optional.includes(state)));
}

/** The shown columns as the address writes them, in the board's order. */
export function columnsParam(shown: ReadonlySet<string>): string {
  return BOARD_STATES.filter((state) => shown.has(state)).join(',');
}

/** The columns the board hides: every state not shown. */
export function hiddenColumns(shown: ReadonlySet<string>): ReadonlySet<string> {
  return new Set(BOARD_STATES.filter((state) => !shown.has(state)));
}

export function kindOf(type: string): {readonly word: string; readonly icon: IconName} {
  return KINDS[type] ?? {word: capitalize(type.replace(/[_-]+/g, ' ')), icon: 'list-checks'};
}

/** "Jan 9" from an ISO date, in the reader's calendar (dates have no time zone). */
export function shortDate(date: string): string {
  const [year, month, day] = date.split('-').map(Number);
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'});
}

/** In text the person comes first: "Ana Ruiz · Claude", "Payments team", "Nobody yet". */
export function assigneeWords(who: AssigneeRef | null | undefined): string {
  if (!who) return 'Nobody yet';
  if (who.kind === 'team') return teamName(who.team?.name ?? 'A');
  const person = who.member?.display_name ?? 'A former member';
  return who.agent ? `${person} · ${who.agent.label ?? 'an agent'}` : person;
}

const MARKS: Record<string, CardChip> = {
  source_changed: {kind: 'state', group: 'marks', state: 'sourceChanged'},
  source_missing: {kind: 'state', group: 'marks', state: 'sourceMissing'},
  input_changed: {kind: 'state', group: 'marks', state: 'inputChanged', label: 'Input changed'},
};

/** One card of the board, in the words of the design (DESIGN.md, Work cards). */
export function cardOf(card: BoardCard, lane: string, titles: ReadonlyMap<string, string>): WorkCard {
  const kind = kindOf(card.type);
  const who = card.responsible;
  const notes: {icon: IconName; text: string; warn?: boolean}[] = [];
  if (card.state === 'blocked' && card.blocked_by?.length) {
    notes.push({icon: 'octagon-alert', text: `Blocked by ${card.blocked_by.map((id) => titles.get(id) ?? id).join(', ')}`, warn: true});
  }
  if (card.steps && card.steps.counted) {
    const current = Math.min(card.steps.done + 1, card.steps.counted);
    notes.push({icon: 'route', text: `Step ${current} of ${card.steps.counted}`});
  }
  if (who?.away_until && who.member) notes.push({icon: 'plane', text: `${firstName(who.member.display_name)} is away until ${shortDate(who.away_until)}`, warn: true});
  const chips: CardChip[] = [];
  // One name for a request to take work (console.md, Names): "Ana asks to take", Someone only when the asker is unknown.
  const asker = card.take_requested_by;
  if (asker || card.take_requested) chips.push({kind: 'state', group: 'requests', state: 'open', label: `${asker ? firstName(asker.display_name) : 'Someone'} asks to take`});
  for (const mark of card.marks) if (MARKS[mark.mark]) chips.push(MARKS[mark.mark]);
  const after = card.due_after_milestone && !card.overdue ? ', after its milestone' : '';
  const due = card.due_date ? {text: card.overdue ? `Overdue, due ${shortDate(card.due_date)}` : `Due ${shortDate(card.due_date)}${after}`, overdue: card.overdue || !!after} : null;
  const source = card.source;
  const description = [
    card.id,
    STATE_WORDS[card.state],
    assigneeWords(who),
    card.priority === 'high' ? 'high priority' : card.priority === 'low' ? 'low priority' : null,
    due ? `${due.text.toLowerCase()}` : null,
    card.labels.length ? `labels ${card.labels.join(', ')}${card.more_labels ? ` and ${card.more_labels} more` : ''}` : null,
  ]
    .filter(Boolean)
    .join(', ');
  return {
    id: card.id,
    title: card.title,
    column: card.state,
    lane,
    meta: source
      ? {icon: kind.icon, kind: kind.word, source: source.name, key: source.kind === 'git' || source.kind === 'dataset'}
      : {icon: kind.icon, kind: kind.word, source: card.milestone?.name ?? card.plan?.title ?? 'no source yet'},
    notes,
    chips: chips.slice(0, 2),
    responsible: !who ? null : who.kind === 'team' ? {team: who.team?.name ?? 'A team'} : {person: who.member?.display_name ?? 'A former member', agent: who.agent?.label ?? null},
    due,
    description: `${description}.`,
    moves: card.moves.map((move) => move.to),
    lockedBy: card.lock_holder ? `${firstName(card.lock_holder.display_name)}’s session` : null,
  };
}

const GROUP_ICONS: Partial<Record<Board['lanes'][number]['kind'], IconName>> = {plan: 'file-text', milestone: 'milestone', priority: 'tag', all: 'layers'};

/** The lanes in R57.3's order as the server sends them: Nobody yet, the teams, then people by name. */
export function lanesOf(board: Board, readerId: string | null): WorkLane[] {
  return board.lanes.map((lane) => {
    const person = lane.holder?.member;
    let mark: LaneMark;
    if (lane.kind === 'unassigned') mark = {kind: 'nobody'};
    else if (lane.kind === 'team') mark = {kind: 'team', name: lane.holder?.team?.name ?? lane.label};
    else if (lane.kind === 'person' || lane.kind === 'agent') mark = {kind: 'person', name: person?.display_name ?? lane.label};
    else mark = {kind: 'group', icon: GROUP_ICONS[lane.kind] ?? 'layers'};
    const away = lane.holder?.away_until;
    const note = away ? {text: `away until ${shortDate(away)}`, warn: true} : lane.kind === 'team' ? {text: 'the first to take it holds it'} : null;
    const you = person && person.id === readerId && lane.kind === 'person' ? ' (you)' : '';
    return {key: lane.key, name: `${lane.label}${you}`, mark, note};
  });
}

export function columnsOf(board: Board, hidden: ReadonlySet<string>): WorkColumn[] {
  return board.columns.filter((column) => !hidden.has(column.state)).map((column) => ({key: column.state, label: column.label, limit: column.limit, laneLimit: column.lane_limit ?? null}));
}

export function cardsOf(board: Board, hidden: ReadonlySet<string>): WorkCard[] {
  const all = board.lanes.flatMap((lane) => lane.cells.flatMap((cell) => cell.cards));
  const titles = new Map(all.map((card) => [card.id, card.title]));
  return board.lanes.flatMap((lane) => lane.cells.filter((cell) => !hidden.has(cell.state)).flatMap((cell) => cell.cards.map((card) => cardOf(card, lane.key, titles))));
}

/** Every card of the board, the hidden columns included, for counts. */
export function allCards(board: Board): BoardCard[] {
  return board.lanes.flatMap((lane) => lane.cells.flatMap((cell) => cell.cards));
}

const openItems = (count: number) => `${count} open ${count === 1 ? 'item' : 'items'}`;

/** Open work a team holds waits for someone to take it: nobody is on it yet. */
const nobodyOn = (card: BoardCard) => !card.responsible || card.responsible.kind === 'team';

function nobodyWords(count: number): string {
  return count === 1 ? '1 has nobody on it' : `${count} have nobody on them`;
}

/**
 * The work board's one line of context, counting what it lists: "11 open items and 2 done in EU fee launch; 2 have
 * nobody on them". Open is Ready to In review; Done and the backlog are counted apart. For My work, "2 open items
 * for you and your agents, and 1 done"; in the past, "At Dec 20, 17:00: 11 open items and 2 done in EU fee launch".
 */
export function workContext(board: Board, scope: string, mine: boolean, filtered: boolean, past: string | null): string {
  const cards = allCards(board);
  const open = cards.filter((card) => OPEN_STATES.has(card.state));
  const done = cards.filter((card) => card.state === 'done').length;
  const nobody = open.filter(nobodyOn).length;
  if (!cards.length) return filtered ? 'No open item matches these filters' : mine ? 'Nothing is assigned to you or your agents' : `${scope} has no work items yet`;
  const counted = `${openItems(open.length)}${done ? ` and ${done} done` : ''}`;
  if (past) return `At ${past}: ${counted} in ${scope}`;
  if (mine) return `${openItems(open.length)} for you and your agents${done ? `, and ${done} done` : ''}`;
  if (filtered) return `${counted} match the filters in ${scope}`;
  return `${counted} in ${scope}${nobody ? `; ${nobodyWords(nobody)}` : ''}`;
}

/**
 * The work list's one line of context, counting the rows it lists, the open items and the backlog: "11 open items
 * and 1 in the backlog in EU fee launch; 2 have nobody on them".
 */
export function listContext(cards: readonly BoardCard[], scope: string, filtered: boolean): string {
  const open = cards.filter((card) => OPEN_STATES.has(card.state)).length;
  const backlog = cards.filter((card) => card.state === 'backlog').length;
  const nobody = cards.filter((card) => (OPEN_STATES.has(card.state) || card.state === 'backlog') && nobodyOn(card)).length;
  if (!open && !backlog) return filtered ? 'No open item matches these filters' : `${scope} has no work items yet`;
  const counted = `${openItems(open)}${backlog ? ` and ${backlog} in the backlog` : ''}`;
  if (filtered) return `${counted} match the filters in ${scope}`;
  return `${counted} in ${scope}${nobody ? `; ${nobodyWords(nobody)}` : ''}`;
}

/** "Backlog and Canceled are hidden: 1 item in the backlog." */
export function hiddenNote(board: Board, hidden: ReadonlySet<string>): string | null {
  const hiddenStates = BOARD_STATES.filter((state) => hidden.has(state));
  if (!hiddenStates.length) return null;
  const labels = hiddenStates.map((state) => STATE_WORDS[state as BoardCard['state']] ?? state);
  const backlog = allCards(board).filter((card) => card.state === 'backlog').length;
  const words = labels.length === 1 ? `${labels[0]} is hidden` : `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)} are hidden`;
  return hidden.has('backlog') && backlog ? `${words}: ${backlog} ${backlog === 1 ? 'item' : 'items'} in the backlog.` : `${words}.`;
}
