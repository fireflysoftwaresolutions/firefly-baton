import {absoluteTime, durationWords, firstName, type AccountingTime, type ChangelogEntry, type Criterion, type WorkItem} from 'baton-ui';

/** The sections of an item's description, in reading order, with their headings. */
export const DESCRIPTION_SECTIONS: readonly {readonly key: keyof NonNullable<WorkItem['description']>; readonly heading: string}[] = [
  {key: 'context', heading: 'Context'},
  {key: 'why', heading: 'Why'},
  {key: 'scope', heading: 'Scope'},
  {key: 'out_of_scope', heading: 'Out of scope'},
  {key: 'symptom', heading: 'Symptom'},
  {key: 'steps', heading: 'Steps to reproduce'},
  {key: 'expected_actual', heading: 'Expected and actual'},
  {key: 'environment', heading: 'Environment'},
  {key: 'question', heading: 'Question'},
  {key: 'timebox', heading: 'Timebox'},
];

const TYPE_WORDS: Record<string, string> = {
  task: 'Task',
  feature: 'Feature',
  bug: 'Bug',
  spike: 'Spike',
  research: 'Research',
  analysis: 'Analysis',
  document: 'Document',
  data: 'Data',
  review: 'Review',
  decision: 'Decision',
  deliverable: 'Deliverable',
};

/** The word of an item's type: the built-in ones by name, an organization's own type key as written. */
export function typeWord(type: WorkItem['type']): string {
  return TYPE_WORDS[type] ?? type.replace(/[_-]+/g, ' ').replace(/^\w/, (letter) => letter.toUpperCase());
}
export const PRIORITY_WORDS: Record<WorkItem['priority'], string> = {high: 'High priority', normal: 'Normal priority', low: 'Low priority'};

/**
 * The lock in words, short enough for the page header's context line: who holds it, on which branch, and when it
 * lapses unless its holder keeps working (it renews while a session works on it); the reader's own lock says so.
 * Null when nobody holds the item.
 */
export function lockLine(item: Pick<WorkItem, 'lock'>, readerId: string | null, now: Date, zone: string): string | null {
  const lock = item.lock;
  if (!lock) return null;
  const branch = lock.linked_branch ? ` on ${lock.linked_branch}` : '';
  const lapses = absoluteTime(new Date(lock.lease_end.at), now, zone);
  if (lock.holder.id === readerId) return `You hold the lock${branch}; it lapses at ${lapses} unless you keep working`;
  const first = firstName(lock.holder.display_name);
  return `Locked by ${lock.holder.display_name}${branch}; it lapses at ${lapses} unless ${first} keeps working`;
}

/** Minutes as "6 h", "1 h 20", "45 min". */
export function minutesShort(minutes: number): string {
  const whole = Math.round(minutes);
  if (whole < 60) return `${whole} min`;
  const hours = Math.floor(whole / 60);
  const rest = whole % 60;
  return rest ? `${hours} h ${String(rest).padStart(2, '0')}` : `${hours} h`;
}

/**
 * Time spent, under the privacy rule (R36.2, EC-42): the total only when at least 3 people worked on it,
 * otherwise "fewer than 3 people"; and the reader's own time when they worked on it.
 */
export function spentLine(total: AccountingTime | null, own: number | null): string | null {
  if (!total && !own) return null;
  const parts: string[] = [];
  if (total) {
    const suppressed = total.suppressed === 'fewer than 3 people' || (total.contributors ?? 0) < 3;
    if (suppressed) parts.push('fewer than 3 people');
    else if (total.wall_minutes != null) parts.push(minutesShort(total.wall_minutes));
  }
  if (own) parts.push(`your time: ${minutesShort(own)}`);
  if (!parts.length) return null;
  return parts.length === 2 ? `${parts[0]} (${parts[1]})` : parts[0];
}

/** "1 of 2 done." */
export function criteriaSummary(criteria: readonly Criterion[]): string {
  const met = criteria.filter((criterion) => criterion.checked).length;
  return `${met} of ${criteria.length} done.`;
}

export type CriterionPart = {readonly kind: 'text'; readonly text: string} | {readonly kind: 'requirement'; readonly plan: string; readonly anchor: string; readonly text: string};

/** A criterion's text with its requirement anchors (P-ii8hmdz02jjq#R4.3) as links to the plan. */
export function criterionParts(text: string): CriterionPart[] {
  const parts: CriterionPart[] = [];
  let last = 0;
  for (const match of text.matchAll(/\b(P-[0-9a-z]+)#([A-Z]+-?\d+(?:\.\d+)*)\b/g)) {
    const at = match.index ?? 0;
    if (at > last) parts.push({kind: 'text', text: text.slice(last, at)});
    parts.push({kind: 'requirement', plan: match[1], anchor: match[2], text: match[0]});
    last = at + match[0].length;
  }
  if (last < text.length) parts.push({kind: 'text', text: text.slice(last)});
  return parts;
}

/** "Closed Dec 20 by Lea Park." for a done or canceled item. */
export function closedLine(item: Pick<WorkItem, 'state' | 'closed_at' | 'closed_by'>, now: Date, zone: string): string | null {
  if (item.state !== 'done' && item.state !== 'canceled') return null;
  const when = item.closed_at ? ` ${absoluteTime(new Date(item.closed_at), now, zone).split(', ')[0]}` : '';
  const who = item.closed_by ? ` by ${item.closed_by.display_name}` : '';
  return `${item.state === 'done' ? 'Done' : 'Canceled'}${when}${who}.`.replace(/^(Done|Canceled)/, 'Closed');
}

const CHANGE_WORDS: Record<string, string> = {
  'item.created': 'Created',
  'item.changed': 'Changed',
  'item.transitioned': 'Moved',
  'item.assigned': 'Assigned',
  'item.labeled': 'Labels changed',
  'item.parent_set': 'Parent set',
  'item.dependency_added': 'Blocker added',
  'item.linked_initiative': 'Linked to an initiative',
  'item.reconciled': 'Reconciled with git',
  'item.delegated': 'Delegated',
};
const STATE_WORDS: Record<string, string> = {
  backlog: 'Backlog',
  ready: 'Ready',
  in_progress: 'In progress',
  blocked: 'Blocked',
  in_review: 'In review',
  done: 'Done',
  canceled: 'Canceled',
  now: 'Now',
  next: 'Next',
  later: 'Later',
};

/** A changelog entry's change in words: "Moved from In progress to In review", "Changed: title, due date". */
export function changeWords(entry: Pick<ChangelogEntry, 'type' | 'change'>): string {
  const change = entry.change as Record<string, unknown>;
  const verb = CHANGE_WORDS[entry.type] ?? entry.type.replace(/^item\./, '').replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
  const word = (value: unknown) => (typeof value === 'string' ? STATE_WORDS[value] ?? value : String(value));
  if (typeof change['from'] === 'string' && typeof change['to'] === 'string') return `${verb} from ${word(change['from'])} to ${word(change['to'])}`;
  const fields = Array.isArray(change['changed']) ? (change['changed'] as unknown[]).map((field) => String(field).replace(/_/g, ' ')) : [];
  return fields.length ? `${verb}: ${fields.join(', ')}` : verb;
}

/** An estimate in words for screen readers and the facts line: "6 h". */
export function estimateText(minutes: number | null | undefined): string | null {
  return minutes ? minutesShort(minutes) : null;
}

export const describeDuration = (minutes: number) => durationWords(minutes * 60);
