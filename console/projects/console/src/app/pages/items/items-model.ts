import type {Board, BoardCard} from 'baton-ui';
import {allCards, assigneeWords} from '../work/work-model';

export type SortKey = 'work' | 'state' | 'responsible' | 'priority' | 'due' | 'milestone';
export type SortDirection = 'ascending' | 'descending';

export const COLUMNS: readonly {readonly key: SortKey; readonly label: string}[] = [
  {key: 'work', label: 'Work'},
  {key: 'state', label: 'State'},
  {key: 'responsible', label: 'Responsible'},
  {key: 'priority', label: 'Priority'},
  {key: 'due', label: 'Due'},
  {key: 'milestone', label: 'Milestone'},
];

/** The list's order: by state, open work first and the backlog after it, then the board's order. Never Done. */
const LIST_ORDER: readonly BoardCard['state'][] = ['ready', 'in_progress', 'blocked', 'in_review', 'backlog'];
const STATE_RANK = new Map(LIST_ORDER.map((state, index) => [state, index]));
const PRIORITY_RANK: Record<BoardCard['priority'], number> = {high: 0, normal: 1, low: 2};

export const PRIORITY_WORDS: Record<BoardCard['priority'], string> = {high: 'High', normal: 'Normal', low: 'Low'};

/** The rows of the work list: the open items and the backlog, by state, each state in the board's order. */
export function listRows(board: Board): BoardCard[] {
  const cards = allCards(board).filter((card) => STATE_RANK.has(card.state));
  return LIST_ORDER.flatMap((state) => cards.filter((card) => card.state === state));
}

/** Whether a row matches the search: words of its title, or its id. */
export function matches(card: BoardCard, query: string): boolean {
  const words = query.trim().toLocaleLowerCase('en-US').split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const title = card.title.toLocaleLowerCase('en-US');
  const id = card.id.toLocaleLowerCase('en-US');
  return words.every((word) => title.includes(word) || id.includes(word));
}

const collator = new Intl.Collator('en-US', {numeric: true, sensitivity: 'base'});
const LAST = '￿';

function sortValue(card: BoardCard, key: SortKey): string | number {
  switch (key) {
    case 'work':
      return card.title;
    case 'state':
      return STATE_RANK.get(card.state) ?? LIST_ORDER.length;
    case 'responsible':
      return card.responsible ? assigneeWords(card.responsible) : LAST;
    case 'priority':
      return PRIORITY_RANK[card.priority];
    case 'due':
      return card.due_date ?? '9999-12-31';
    case 'milestone':
      return card.milestone?.name ?? LAST;
  }
}

/**
 * Sorts the rows by a column, a stable sort over the list's own order. Ascending puts High priority, the earliest
 * due date and the first state first; work with no date, no milestone or nobody on it goes last either way.
 */
export function sortRows(cards: readonly BoardCard[], key: SortKey, direction: SortDirection): BoardCard[] {
  const factor = direction === 'ascending' ? 1 : -1;
  const missing = (card: BoardCard) => (key === 'due' && !card.due_date) || (key === 'milestone' && !card.milestone) || (key === 'responsible' && !card.responsible);
  return [...cards].sort((a, b) => {
    const gone = Number(missing(a)) - Number(missing(b));
    if (gone) return gone;
    const left = sortValue(a, key);
    const right = sortValue(b, key);
    const order = typeof left === 'number' && typeof right === 'number' ? left - right : collator.compare(String(left), String(right));
    return factor * order;
  });
}

/** The cells the board answered only in part: each state with more cards than it sent, and where the rest start. */
export function partialCells(board: Board): {state: BoardCard['state']; lane: string; shown: number; count: number; cursor: string}[] {
  return board.lanes.flatMap((lane) =>
    lane.cells.filter((cell) => cell.next_cursor && STATE_RANK.has(cell.state)).map((cell) => ({state: cell.state, lane: lane.key, shown: cell.cards.length, count: cell.count, cursor: cell.next_cursor!})),
  );
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** A calendar date (YYYY-MM-DD) as the console writes times: "Dec 23", with the year beyond a year from now. */
export function dateLabel(date: string, now: Date): string {
  const [year, month, day] = date.split('-').map(Number);
  const label = `${MONTHS[month - 1]} ${day}`;
  const distance = Math.abs(Date.UTC(year, month - 1, day) - now.getTime());
  return distance > 365 * 24 * 3600 * 1000 ? `${label}, ${year}` : label;
}
