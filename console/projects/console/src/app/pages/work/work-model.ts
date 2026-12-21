import {
  capitalize,
  firstName,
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

/** States that are open work: everything before Done, the backlog included. */
export const OPEN_STATES: ReadonlySet<BoardCard['state']> = new Set(['backlog', 'ready', 'in_progress', 'blocked', 'in_review']);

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
  if (who.kind === 'team') return `${who.team?.name ?? 'A'} team`;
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
  if (card.take_requested) chips.push({kind: 'state', group: 'requests', state: 'open', label: 'Take requested'});
  for (const mark of card.marks) if (MARKS[mark.mark]) chips.push(MARKS[mark.mark]);
  const due = card.due_date ? {text: card.overdue ? `Overdue, due ${shortDate(card.due_date)}` : `Due ${shortDate(card.due_date)}`, overdue: card.overdue} : null;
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
  return board.columns.filter((column) => !hidden.has(column.state)).map((column) => ({key: column.state, label: column.label, limit: column.limit}));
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

/**
 * The work board's one line of context: "13 open items in EU fee launch, 2 with nobody on them"; for My work, "2
 * open items for you and your agents, and 1 done"; in the past, "At Dec 20, 17:00: 11 open items in EU fee launch".
 */
export function workContext(board: Board, scope: string, mine: boolean, filtered: boolean, past: string | null): string {
  const cards = allCards(board);
  const open = cards.filter((card) => OPEN_STATES.has(card.state));
  // A team holds work only until someone takes it: nobody is on it yet.
  const nobody = open.filter((card) => !card.responsible || card.responsible.kind === 'team').length;
  const items = (count: number) => `${count} open ${count === 1 ? 'item' : 'items'}`;
  if (!cards.length) return filtered ? 'No open item matches these filters' : mine ? 'Nothing is assigned to you or your agents' : `${scope} has no work items yet`;
  if (past) return `At ${past}: ${items(open.length)} in ${scope}`;
  if (mine) {
    const done = cards.filter((card) => card.state === 'done').length;
    return `${items(open.length)} for you and your agents${done ? `, and ${done} done` : ''}`;
  }
  if (filtered) return `${items(open.length)} match the filters in ${scope}`;
  return `${items(open.length)} in ${scope}${nobody ? `, ${nobody} with nobody on ${nobody === 1 ? 'it' : 'them'}` : ''}`;
}

/** "Backlog and Canceled are hidden: 1 item in the backlog." */
export function hiddenNote(board: Board, hidden: ReadonlySet<string>): string | null {
  const hiddenStates = [...hidden];
  if (!hiddenStates.length) return null;
  const labels = hiddenStates.map((state) => STATE_WORDS[state as BoardCard['state']] ?? state);
  const backlog = allCards(board).filter((card) => card.state === 'backlog').length;
  const words = labels.length === 1 ? `${labels[0]} is hidden` : `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)} are hidden`;
  return hidden.has('backlog') && backlog ? `${words}: ${backlog} ${backlog === 1 ? 'item' : 'items'} in the backlog.` : `${words}.`;
}
