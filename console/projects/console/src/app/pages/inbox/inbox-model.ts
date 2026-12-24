import {absoluteTime, count, firstName, listOf, possessive, type Claim, type InboxItem, type Lesson} from 'baton-ui';
import {asksReader} from '../../core/inbox-count';

/** What the console read behind an inbox item, for its row: who it concerns and when it is due or expires. */
export interface RowFacts {
  readonly who: string | null;
  readonly due: string | null;
  /** "expires" for handoffs, "due" for the rest. */
  readonly dueWord: 'due' | 'expires';
  /** The kind as the row names it: "Handoff request", "Plan approval", "Decision for you". */
  readonly label: string;
  /** The noun the answer uses: "request", "decision", "approval", "handoff". */
  readonly noun: string;
  /** What the row says in place of who and the kind: who wrote the lessons that wait. */
  readonly line?: string | null;
}

export interface InboxRowView {
  readonly item: InboxItem;
  readonly facts: RowFacts;
  readonly waiting: boolean;
}

/**
 * Waiting for you, then For your information, each in the inbox's own order: listInbox answers who waits on the
 * reader now first, then what ends first, then the rest newest first (D196); the console sorts nothing itself.
 */
export function sortRows(rows: readonly InboxRowView[]): {waiting: InboxRowView[]; information: InboxRowView[]} {
  return {waiting: rows.filter((row) => row.waiting), information: rows.filter((row) => !row.waiting)};
}

export function isWaiting(item: InboxItem): boolean {
  return asksReader(item) && !item.done_at;
}

/**
 * The inbox's answer: "5 things wait for you. Cara Lind’s request is due first, at 12:00; the handoff from Ana Ruiz
 * expires at 02:00."
 */
export function inboxAnswer(waiting: readonly InboxRowView[], now: Date, zone: string): string {
  if (!waiting.length) return 'Nothing waits for you';
  const head = `${count(waiting.length, 'thing')} ${waiting.length === 1 ? 'waits' : 'wait'} for you`;
  // The server's order puts who waits on the reader now first (D196): "Ben has waited for 3 Fees by country since 10:31".
  const waits = waiting.find((row) => row.item.waiting_since);
  if (waits?.item.waiting_since) {
    const since = absoluteTime(new Date(waits.item.waiting_since), now, zone);
    const said = waits.item.summary.replace(/^(.+?) waits for /, '$1 has waited for ');
    return `${head}; ${said} since ${since}`;
  }
  // What ends first, wherever the list shows it.
  const first = waiting.filter((row) => row.facts.due).sort((a, b) => a.facts.due!.localeCompare(b.facts.due!))[0];
  if (!first?.facts.due) return head;
  const time = absoluteTime(new Date(first.facts.due), now, zone);
  const whose = first.facts.noun === 'handoff' ? `the handoff from ${first.facts.who ?? 'someone'}` : `${first.facts.who ? possessive(first.facts.who) : 'a'} ${first.facts.noun}`;
  return `${head}; ${whose} ends first, at ${time}`;
}

/** One name for a request to take work (console.md, Names): "Asked to take X" from Ana reads "Ana asks to take X". */
export function askedToTake(summary: string, who: string | null): string {
  const work = /^Asked to take\s+(.+)$/.exec(summary)?.[1];
  return work ? `${who ? who.split(/\s+/)[0] : 'Someone'} asks to take ${work}` : summary;
}

/**
 * Carried claims that were released before the handoff was answered, such as when the sender's device was revoked
 * (D323), in the receiver's words (D356): the work and its context still come with the handoff.
 */
export function releasedLine(claims: readonly Pick<Claim, 'state'>[]): string | null {
  const released = claims.filter((claim) => claim.state === 'released').length;
  if (!released) return null;
  const stay = 'the work and the context stay';
  if (claims.length === 1) return `Its claim was released; ${stay}`;
  if (released === claims.length) return `All ${claims.length} claims released; ${stay}`;
  return `${released} of ${claims.length} claims released; ${stay}`;
}

type LessonAuthor = Pick<Lesson, 'recorded_by' | 'author_label' | 'recorded_trust' | 'imported'>;

/**
 * Who wrote the lessons that wait, for the inbox's request to confirm them (D69), short enough for the row's meta
 * line: "From Ana’s, Ben’s and your agents", the reader's own agents last as "your"; with imported lessons, the
 * agents counted, "From 3 agents and the import"; "From the import" alone. It names no import placeholder.
 */
export function lessonsLine(written: readonly LessonAuthor[], imported: readonly LessonAuthor[], reader: string | null): string | null {
  const authors = new Map<string, string>();
  for (const lesson of written) {
    if (lesson.imported || lesson.recorded_trust === 'imported') continue;
    const id = lesson.recorded_by ?? lesson.author_label ?? '';
    if (id && !authors.has(id)) authors.set(id, lesson.author_label ?? 'someone');
  }
  const others = [...authors].filter(([id]) => id !== reader).map(([, name]) => possessive(firstName(name))).sort((a, b) => a.localeCompare(b));
  const owners = reader && authors.has(reader) ? [...others, 'your'] : others;
  const named = owners.length ? `${listOf(owners)} ${authors.size === 1 ? 'agent' : 'agents'}` : null;
  if (!imported.length) return named ? `From ${named}` : null;
  if (!named) return 'From the import';
  return authors.size === 1 ? `From ${named} and the import` : `From ${authors.size} agents and the import`;
}
