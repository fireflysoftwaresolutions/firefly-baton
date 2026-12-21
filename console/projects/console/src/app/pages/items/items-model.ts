import {count, type WorkItem} from 'baton-ui';

export type Bucket = 'now' | 'next' | 'later' | 'done';
export const BUCKETS: readonly {readonly id: Bucket; readonly label: string; readonly icon: 'target' | 'arrow-right' | 'calendar-clock' | 'circle-check'}[] = [
  {id: 'now', label: 'Now', icon: 'target'},
  {id: 'next', label: 'Next', icon: 'arrow-right'},
  {id: 'later', label: 'Later', icon: 'calendar-clock'},
  {id: 'done', label: 'Done', icon: 'circle-check'},
];

export type SortKey = 'id' | 'title' | 'state' | 'assignee' | 'lock' | 'due';
export type SortDirection = 'ascending' | 'descending';

const STATE_ORDER: Record<WorkItem['state'], number> = {blocked: 0, in_progress: 1, in_review: 2, ready: 3, backlog: 4, done: 5, canceled: 6};

/** Whether an item is blocked: in the Blocked state, or with an open blocker. */
export const isBlocked = (item: WorkItem) => item.state === 'blocked' || (item.blocked_by_open?.length ?? 0) > 0;

/** The answer of the work items page, from the items listed (C17, C18: the counts are what is shown). */
export function itemsAnswer(items: readonly WorkItem[], bucket: Bucket, project: string, filtered: boolean, hasAny: boolean): string {
  if (filtered && !items.length) return 'No items match these filters.';
  if (!hasAny) return `No work items in ${project} yet.`;
  if (bucket === 'done') return items.length ? `${count(items.length, 'item')} closed in ${project}, newest first.` : 'Nothing marked done yet.';
  const label = BUCKETS.find((one) => one.id === bucket)?.label ?? bucket;
  if (!items.length) return `Nothing in ${label}.`;
  const blocked = items.filter(isBlocked).length;
  const review = items.filter((item) => item.state === 'in_review').length;
  const head = `${count(items.length, 'item')} in ${label}${filtered ? ' match these filters' : ''}.`;
  const parts: string[] = [];
  if (blocked) parts.push(`${blocked} ${blocked === 1 ? 'is' : 'are'} blocked`);
  if (review) parts.push(review === 1 ? '1 waits for review' : `${review} are waiting for review`);
  if (!parts.length) return `${head} Nothing is blocked.`;
  return `${head} ${parts.join('; ')}.`;
}

export interface ItemRow {
  readonly item: WorkItem;
  /** Indented under its parent, which is in the same list. */
  readonly child: boolean;
}

/** Places children right under their parent when the parent is listed; otherwise keeps the server's order. */
export function withHierarchy(items: readonly WorkItem[]): ItemRow[] {
  const listed = new Set(items.map((item) => item.id));
  const children = new Map<string, WorkItem[]>();
  for (const item of items) if (item.parent && listed.has(item.parent)) children.set(item.parent, [...(children.get(item.parent) ?? []), item]);
  const rows: ItemRow[] = [];
  const place = (item: WorkItem, child: boolean) => {
    rows.push({item, child});
    for (const kid of children.get(item.id) ?? []) place(kid, true);
  };
  for (const item of items) if (!item.parent || !listed.has(item.parent)) place(item, false);
  return rows;
}

const collator = new Intl.Collator('en-US', {numeric: true, sensitivity: 'base'});

function sortValue(item: WorkItem, key: SortKey): string | number {
  switch (key) {
    case 'id':
      return item.id;
    case 'title':
      return item.title;
    case 'state':
      return STATE_ORDER[item.state];
    case 'assignee':
      return item.assignee?.member?.display_name ?? item.assignee?.team?.name ?? '￿';
    case 'lock':
      return item.lock?.linked_branch ?? item.lock?.holder.display_name ?? '￿';
    case 'due':
      return item.due_date ?? '9999-12-31';
  }
}

/** Sorts rows by a column (a stable sort; children keep their place under their parent only when unsorted). */
export function sortItems(items: readonly WorkItem[], key: SortKey, direction: SortDirection): WorkItem[] {
  const factor = direction === 'ascending' ? 1 : -1;
  return [...items].sort((a, b) => {
    const left = sortValue(a, key);
    const right = sortValue(b, key);
    const order = typeof left === 'number' && typeof right === 'number' ? left - right : collator.compare(String(left), String(right));
    return factor * order;
  });
}

/** Closed items, newest first (the Done view lists done and canceled items, OQ-29). */
export function newestClosedFirst(items: readonly WorkItem[]): WorkItem[] {
  return [...items].sort((a, b) => (b.closed_at ?? b.updated_at).localeCompare(a.closed_at ?? a.updated_at) || a.id.localeCompare(b.id));
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** A calendar date (YYYY-MM-DD) as the console writes times: "Dec 23", with the year beyond a year from now. */
export function dateLabel(date: string, now: Date): string {
  const [year, month, day] = date.split('-').map(Number);
  const label = `${MONTHS[month - 1]} ${day}`;
  const distance = Math.abs(Date.UTC(year, month - 1, day) - now.getTime());
  return distance > 365 * 24 * 3600 * 1000 ? `${label}, ${year}` : label;
}
