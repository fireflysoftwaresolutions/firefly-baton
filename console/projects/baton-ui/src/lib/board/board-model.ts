import type {IconName} from '../../brand/icons';
import type {StateGroup} from '../../brand/states';

/** A column of the work board: an item state in its order, with its optional work-in-progress limits. */
export interface WorkColumn {
  readonly key: string;
  readonly label: string;
  /** The most cards the whole column takes before it warns. */
  readonly limit?: number | null;
  /** The most cards each lane takes in this column before it warns, whatever lanes the board shows. */
  readonly laneLimit?: number | null;
}

/** Who a lane is for: nobody yet, a team, a person, or a grouping that is not an assignment (a plan, a milestone). */
export type LaneMark = {readonly kind: 'nobody'} | {readonly kind: 'team'; readonly name: string} | {readonly kind: 'person'; readonly name: string} | {readonly kind: 'group'; readonly icon: IconName};

export interface WorkLane {
  readonly key: string;
  readonly name: string;
  readonly mark: LaneMark;
  /** One short note after the count: "away until Jan 6" (warning, with the plane icon), "the first to take it holds it". */
  readonly note?: {readonly text: string; readonly warn?: boolean} | null;
}

export type CardChip =
  | {readonly kind: 'state'; readonly group: StateGroup; readonly state: string; readonly label?: string}
  | {readonly kind: 'raci'; readonly role: 'R' | 'A' | 'C' | 'I'; readonly name: string};

/** Who is responsible, shown in the card's footer: a person, an agent with its person, a team, or nobody yet. */
export type CardResponsible = {readonly person: string; readonly agent?: string | null} | {readonly team: string} | null;

export interface WorkCard {
  readonly id: string;
  readonly title: string;
  readonly column: string;
  readonly lane: string;
  /** The kind and the source: "Research, EU fee benchmarks" with the kind's icon; `key` draws the source in mono. */
  readonly meta: {readonly icon: IconName; readonly kind: string; readonly source: string; readonly key?: boolean};
  /** What is in the way, one line each: "Blocked by EU fee volumes", "Step 6 of 8", "Raj is away until Jan 6". */
  readonly notes?: readonly {readonly icon: IconName; readonly text: string; readonly warn?: boolean}[];
  readonly chips?: readonly CardChip[];
  readonly responsible: CardResponsible;
  readonly due?: {readonly text: string; readonly overdue: boolean} | null;
  /** For screen readers and the title's tooltip: the id, state, who, priority and due date. */
  readonly description: string;
  /** The columns its state machine allows from where it is; undefined means any. */
  readonly moves?: readonly string[];
  /** Who works on it now, so it cannot change hands by a move: "Ana’s Claude". */
  readonly lockedBy?: string | null;
}

export interface CardPlace {
  readonly column: string;
  readonly lane: string;
}

export interface WorkMove {
  readonly card: WorkCard;
  readonly from: CardPlace;
  readonly to: CardPlace;
  readonly how: 'drag' | 'keyboard' | 'menu';
  /** Moved to the top of its own column (Place › Top of …). */
  readonly top?: boolean;
}

/** Why a move is refused before it is sent, or null. The page may add its own rules on top. */
export type MoveRule = (card: WorkCard, to: CardPlace) => string | null;

/**
 * The rules every board keeps: the item's state machine, and work someone is doing now never changes hands. A move
 * the state machine refuses names the columns of this board the card can go to instead. When lanes only group (by
 * plan, milestone or priority, `laneMoves` false) a card keeps its lane, and a move that would change it is refused
 * whole, its column too (R57.7): such a move would name a plan, a milestone or a priority, which a move never does.
 */
export function defaultRefusal(columns: readonly WorkColumn[], laneMoves = true): MoveRule {
  return (card, to) => {
    if (to.lane !== card.lane && !laneMoves) return `${card.title} stays in its lane: lanes here only group the cards. Give to… changes who does it.`;
    if (to.lane !== card.lane && card.lockedBy) return `${card.lockedBy} is working on it: ask for a handoff instead.`;
    if (to.column !== card.column && card.moves && !card.moves.includes(to.column)) {
      const from = columns.find((one) => one.key === card.column)?.label ?? card.column;
      const into = columns.find((one) => one.key === to.column)?.label ?? to.column;
      const allowed = columns.filter((one) => one.key !== card.column && card.moves!.includes(one.key)).map((one) => one.label);
      const instead = allowed.length ? `It can go to ${new Intl.ListFormat('en-US', {type: 'disjunction'}).format(allowed)}.` : 'It has no move to a column on this board.';
      return `${card.title} cannot go from ${from} to ${into}. ${instead}`;
    }
    return null;
  };
}

/** A column's count against its limit: "4 of 3", over when the count passes the limit. A limit warns, never blocks. */
export function columnLoad(cards: readonly {readonly column: string}[], column: WorkColumn): {count: number; limit: number | null; over: boolean} {
  const count = cards.filter((card) => card.column === column.key).length;
  const limit = column.limit ?? null;
  return {count, limit, over: limit !== null && count > limit};
}

/**
 * Where an arrow key takes a card that is picked up: left and right between columns, up and down between lanes
 * (only when lanes are people or teams; a lane by plan only groups). Null when it cannot go further.
 */
export function stepFrom(
  at: CardPlace,
  key: string,
  columns: readonly WorkColumn[],
  lanes: readonly WorkLane[],
  laneMoves: boolean,
): CardPlace | null {
  const column = columns.findIndex((one) => one.key === at.column);
  const lane = lanes.findIndex((one) => one.key === at.lane);
  switch (key) {
    case 'ArrowRight':
      return column >= 0 && column < columns.length - 1 ? {column: columns[column + 1].key, lane: at.lane} : null;
    case 'ArrowLeft':
      return column > 0 ? {column: columns[column - 1].key, lane: at.lane} : null;
    case 'ArrowDown':
      return laneMoves && lane >= 0 && lane < lanes.length - 1 ? {column: at.column, lane: lanes[lane + 1].key} : null;
    case 'ArrowUp':
      return laneMoves && lane > 0 ? {column: at.column, lane: lanes[lane - 1].key} : null;
    default:
      return null;
  }
}

export interface MoveMenu {
  readonly columns: readonly WorkColumn[];
  readonly lanes: readonly WorkLane[];
  readonly top: WorkColumn | null;
}

/**
 * The "Move to…" menu of a card, the one-pointer alternative to every drag (WCAG 2.5.7): Column (the moves its
 * state machine allows), Give to (Nobody yet, the team and the people lanes, in the board's order, when lanes are
 * assignments), Place (top of its column).
 */
export function moveMenu(card: WorkCard, columns: readonly WorkColumn[], lanes: readonly WorkLane[], laneMoves: boolean): MoveMenu {
  const allowed = columns.filter((one) => one.key !== card.column && (!card.moves || card.moves.includes(one.key)));
  const others = laneMoves && !card.lockedBy ? lanes.filter((one) => one.key !== card.lane && one.mark.kind !== 'group') : [];
  return {columns: allowed, lanes: others, top: columns.find((one) => one.key === card.column) ?? null};
}

/** The words a finished move is confirmed with: "Moved “Desk research” to In review, Ana Ruiz. In review is over its limit of 3." */
export function moveMessage(move: WorkMove, columns: readonly WorkColumn[], lanes: readonly WorkLane[], cardsAfter: readonly {readonly column: string}[]): string {
  const column = columns.find((one) => one.key === move.to.column);
  if (move.top) return `Moved “${move.card.title}” to the top of ${column?.label ?? move.to.column}.`;
  const lane = move.to.lane !== move.from.lane ? lanes.find((one) => one.key === move.to.lane) : null;
  const where = `${column?.label ?? move.to.column}${lane ? `, ${lane.name}` : ''}`;
  const load = column && move.to.column !== move.from.column ? columnLoad(cardsAfter, column) : null;
  const over = load?.over ? ` ${column!.label} is over its limit of ${load.limit}.` : '';
  return `Moved “${move.card.title}” to ${where}.${over}`;
}
