import {agentOnDevice, count, type IconName, type MemberRef, type SessionLogLine, type StandupReport, type StandupTitle} from 'baton-ui';
import {typeIcon} from '../definitions/definitions-model';

/**
 * History's Standup view (console.md, History: Standup): what each person, with their agents, closed, started, got
 * stuck on, recorded and handed over on one day, and the notes their sessions left. One read names the whole day: the
 * report's titles map gives each id its title and the facts beside it, as they stood at the report's moment.
 */

export type GroupKey = 'closed' | 'started' | 'blocked' | 'results' | 'handoffs' | 'notes';

/** What a row shows beside its work: words, a state chip, or a skeleton while the item types load. */
export type Detail = {readonly kind: 'text'; readonly text: string} | {readonly kind: 'chip'; readonly group: 'items' | 'handoffs'; readonly state: string} | {readonly kind: 'loading'};

/** An item, a result or a handoff as its row reads; a null title shows the id as it is, with no link. */
export interface WorkRow {
  readonly id: string;
  readonly title: string | null;
  readonly icon: IconName;
  readonly link: readonly string[] | null;
  readonly query: Readonly<Record<string, string>> | null;
  readonly detail: Detail;
}

/** The line a session left when it ended: the authored text, its place, its commits, and the agent and time. */
export interface NoteRow {
  readonly id: string;
  readonly text: string;
  readonly place: string | null;
  readonly commits: readonly string[];
  readonly moreCommits: number;
  /** History's address, where each commit's trace opens. */
  readonly history: readonly string[];
  readonly detail: string;
  readonly imported: boolean;
}

export interface StandupGroup {
  readonly key: GroupKey;
  readonly word: string;
  readonly rows: readonly WorkRow[];
  readonly notes: readonly NoteRow[];
}

export interface StandupCard {
  readonly key: string;
  readonly memberId: string | null;
  readonly name: string;
  readonly isReader: boolean;
  readonly groups: readonly StandupGroup[];
  /** The blocked items by their titles (an unnamed one by its id), for the context line. */
  readonly blocked: readonly string[];
}

export interface Naming {
  /** The reader's member id: their card reads "(you)", and a handoff links to the Inbox for its two parties. */
  readonly reader: string | null;
  /** The zone of the day: a note's time reads in it. */
  readonly zone: string;
  /** A type's name by its key once the item types loaded; undefined while they load, null when they could not. */
  readonly typeName: ((key: string) => string | null) | null | undefined;
  /** With All projects, a project's name by its id, after the item's type; null in one project. */
  readonly projectName: ((id: string) => string | null) | null;
  /** History's address, where a result's or a commit's trace opens. */
  readonly history: readonly string[];
}

export interface ContextFacts {
  /** The project's name, or the organization's with All projects. */
  readonly scope: string;
  readonly across: boolean;
  /** The day as the button reads it, "Fri, Dec 18". */
  readonly day: string;
  readonly today: boolean;
  readonly filtered: boolean;
}

const GROUPS: readonly (readonly [GroupKey, string])[] = [
  ['closed', 'Closed'],
  ['started', 'Started'],
  ['blocked', 'Blocked'],
  ['results', 'Results'],
  ['handoffs', 'Handoffs'],
  ['notes', 'Notes'],
];

const RESULT_KINDS: Record<NonNullable<StandupTitle['result_kind']>, string> = {
  commit: 'Commit',
  pull_request: 'Pull request',
  ci_run: 'CI run',
  release_tag: 'Release',
  deployment: 'Deployment',
  document_version: 'Document version',
  file: 'File',
  test_report: 'Test report',
  dataset_version: 'Dataset version',
  analysis: 'Analysis',
  finding: 'Finding',
  decision: 'Decision',
  report: 'Report',
  deck: 'Deck',
};

const RESULT_ICONS: Partial<Record<NonNullable<StandupTitle['result_kind']>, IconName>> = {
  commit: 'git-commit-horizontal',
  pull_request: 'git-pull-request',
  release_tag: 'tag',
  document_version: 'file-type',
  dataset_version: 'database',
  finding: 'text-quote',
  deck: 'presentation',
};

const NOT_OPEN: Detail = {kind: 'text', text: 'Not open to you, or removed'};

// ------------------------------------------------------------------------------------------------ the day

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** The calendar day of an instant in a time zone, "2026-12-18". */
export function dayOf(at: Date, zone: string): string {
  // en-CA writes a date as year-month-day.
  return new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}).format(at);
}

/** A day as a date at noon UTC, which names the same calendar day in every zone. */
function noon(day: string): Date {
  const [, year, month, date] = DAY.exec(day) ?? [];
  return new Date(Date.UTC(Number(year), Number(month) - 1, Number(date), 12));
}

/** The day `days` after `day` (before it when negative). */
export function shiftDay(day: string, days: number): string {
  const at = noon(day);
  at.setUTCDate(at.getUTCDate() + days);
  return at.toISOString().slice(0, 10);
}

/** True for a well-formed day that exists: "2026-12-18", not "2026-02-30". */
export function isDay(value: string | null | undefined): value is string {
  return !!value && DAY.test(value) && noon(value).toISOString().slice(0, 10) === value;
}

/** The weekday before `day`: Monday's is Friday, Saturday's and Sunday's too. */
export function previousWeekday(day: string): string {
  let before = shiftDay(day, -1);
  while ([0, 6].includes(noon(before).getUTCDay())) before = shiftDay(before, -1);
  return before;
}

/** The day the view opens on: the weekday before today in the zone, so the Monday standup reads Friday. */
export function defaultDay(now: Date, zone: string): string {
  return previousWeekday(dayOf(now, zone));
}

/** How far a zone is ahead of UTC at an instant, in milliseconds. */
function offsetAt(at: Date, zone: string): number {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-US', {timeZone: zone, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric'})
      .formatToParts(at)
      .map((part) => [part.type, part.value]),
  );
  const wall = Date.UTC(Number(parts['year']), Number(parts['month']) - 1, Number(parts['day']), Number(parts['hour']), Number(parts['minute']), Number(parts['second']));
  return wall - Math.floor(at.getTime() / 1000) * 1000;
}

/** The instant a day starts in a zone: its midnight, measured with the offset that holds at that midnight. */
export function startOfDay(day: string, zone: string): Date {
  const wall = noon(day).getTime() - 12 * 3_600_000;
  const first = wall - offsetAt(new Date(wall), zone);
  return new Date(wall - offsetAt(new Date(first), zone));
}

/** The read of a day: from its start, up to the next day's start once it ended (as_of), up to now for today. */
export function standupWindow(day: string, zone: string, today: string): {readonly since: string; readonly asOf: string | null} {
  return {since: startOfDay(day, zone).toISOString(), asOf: day === today ? null : startOfDay(shiftDay(day, 1), zone).toISOString()};
}

/** "Fri, Dec 18", with the year when it is not `year`. */
export function dayLabel(day: string, year?: number): string {
  const at = noon(day);
  const withYear = year !== undefined && at.getUTCFullYear() !== year;
  return new Intl.DateTimeFormat('en-US', {timeZone: 'UTC', weekday: 'short', month: 'short', day: 'numeric', ...(withYear ? {year: 'numeric'} : {})}).format(at);
}

/** "Friday, December 18, 2026": the day button's accessible name. */
export function dayName(day: string): string {
  return new Intl.DateTimeFormat('en-US', {timeZone: 'UTC', weekday: 'long', month: 'long', day: 'numeric', year: 'numeric'}).format(noon(day));
}

/** "Nov 21, 2025": a day with its year, for the oldest day baton keeps. */
export function dayWithYear(day: string): string {
  return new Intl.DateTimeFormat('en-US', {timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric'}).format(noon(day));
}

/** "17:05": a clock time in the zone. */
function clockTime(at: string, zone: string): string {
  return new Intl.DateTimeFormat('en-GB', {timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}).format(new Date(at));
}

// ------------------------------------------------------------------------------------------------ the cards

interface Gathered {
  member: MemberRef | null;
  closed: [string, string | null][];
  started: [string, string | null][];
  blocked: [string, string | null][];
  results: string[];
  handoffs: string[];
  notes: SessionLogLine[];
}

function itemRow(id: string, project: string | null, titles: Readonly<Record<string, StandupTitle>>, naming: Naming, blocked: boolean): WorkRow {
  const named = titles[id];
  if (!named || named.kind !== 'item') return {id, title: null, icon: 'list-checks', link: null, query: null, detail: NOT_OPEN};
  const key = named.item_type ?? '';
  let detail: Detail;
  if (blocked) detail = {kind: 'chip', group: 'items', state: 'blocked'};
  else if (naming.typeName === undefined) detail = {kind: 'loading'};
  else {
    const type = (naming.typeName && naming.typeName(key)) || key;
    const where = project && naming.projectName ? naming.projectName(project) : null;
    detail = {kind: 'text', text: where ? `${type} · ${where}` : type};
  }
  return {id, title: named.title ?? id, icon: typeIcon({key}), link: ['/items', id], query: null, detail};
}

function resultRow(id: string, titles: Readonly<Record<string, StandupTitle>>, naming: Naming): WorkRow {
  const named = titles[id];
  if (!named || named.kind !== 'result') return {id, title: null, icon: 'chart-column', link: null, query: null, detail: NOT_OPEN};
  const kind = (named.result_kind && RESULT_KINDS[named.result_kind]) ?? 'Result';
  return {
    id,
    title: named.title ?? kind,
    icon: (named.result_kind && RESULT_ICONS[named.result_kind]) || 'chart-column',
    link: [...naming.history],
    query: {from: `result:${id}`},
    detail: {kind: 'text', text: kind},
  };
}

function handoffRow(id: string, holder: MemberRef | null, titles: Readonly<Record<string, StandupTitle>>, naming: Naming): WorkRow {
  const named = titles[id];
  if (!named || named.kind !== 'handoff') return {id, title: null, icon: 'handshake', link: null, query: null, detail: NOT_OPEN};
  const sender = named.sender?.display_name ?? 'an integration';
  const receiver = named.receiver?.display_name ?? (named.receiver_team ? `the ${named.receiver_team.name} team` : 'a team');
  const sent = !!holder && named.sender?.id === holder.id;
  const title = named.title ? `${named.title}, ${sent ? `to ${receiver}` : `from ${sender}`}` : `Handoff from ${sender} to ${receiver}`;
  const party = !!naming.reader && (named.sender?.id === naming.reader || named.receiver?.id === naming.reader);
  return {
    id,
    title,
    icon: 'handshake',
    link: party ? ['/inbox', id] : null,
    query: null,
    detail: named.handoff_state ? {kind: 'chip', group: 'handoffs', state: named.handoff_state} : {kind: 'text', text: 'Handoff'},
  };
}

function noteRow(line: SessionLogLine, naming: Naming): NoteRow {
  const place = [line.place?.source?.name, line.place?.part?.label].filter(Boolean).join(' › ') || null;
  const who = line.attribution.agent || line.attribution.device ? agentOnDevice(line.attribution.agent, line.attribution.device) : null;
  const time = clockTime(line.at, naming.zone);
  return {
    id: line.id,
    text: line.outcome.text,
    place,
    commits: line.commits.slice(0, 3).map((sha) => sha.slice(0, 7)),
    moreCommits: Math.max(0, line.commits.length - 3),
    history: [...naming.history],
    detail: who ? `${who} · ${time}` : time,
    imported: !!line.imported,
  };
}

/**
 * One card per person who has an entry that day, in name order (the reader's too: a standup goes round the team, and
 * the order never depends on what anyone did); entries that name no member go last, in one card. A person's entries
 * of several projects (All projects) make one card. Inside, the groups come in the report's order and a group with
 * nothing is left out, so the card lists what `baton standup` and its Markdown list, in the same order.
 */
export function standupCards(report: StandupReport, naming: Naming): StandupCard[] {
  const titles = report.titles ?? {};
  const people = new Map<string, Gathered>();
  for (const entry of report.entries) {
    const key = entry.member?.id ?? '';
    const gathered = people.get(key) ?? {member: entry.member ?? null, closed: [], started: [], blocked: [], results: [], handoffs: [], notes: []};
    const project = entry.project ?? null;
    gathered.closed.push(...entry.closed.map((id): [string, string | null] => [id, project]));
    gathered.started.push(...entry.started.map((id): [string, string | null] => [id, project]));
    gathered.blocked.push(...entry.blocked.map((id): [string, string | null] => [id, project]));
    gathered.results.push(...entry.results);
    gathered.handoffs.push(...entry.handoffs);
    gathered.notes.push(...entry.session_lines);
    people.set(key, gathered);
  }
  const cards = [...people.entries()].map(([key, person]): StandupCard => {
    const rows: Record<GroupKey, WorkRow[]> = {
      closed: person.closed.map(([id, project]) => itemRow(id, project, titles, naming, false)),
      started: person.started.map(([id, project]) => itemRow(id, project, titles, naming, false)),
      blocked: person.blocked.map(([id, project]) => itemRow(id, project, titles, naming, true)),
      results: person.results.map((id) => resultRow(id, titles, naming)),
      handoffs: person.handoffs.map((id) => handoffRow(id, person.member, titles, naming)),
      notes: [],
    };
    const notes = person.notes.map((line) => noteRow(line, naming));
    const groups = GROUPS.map(([group, word]): StandupGroup => ({key: group, word, rows: rows[group], notes: group === 'notes' ? notes : []})).filter(
      (group) => group.rows.length || group.notes.length,
    );
    return {
      key: key || 'nobody',
      memberId: person.member?.id ?? null,
      name: person.member?.display_name ?? 'No person named',
      isReader: !!person.member && person.member.id === naming.reader,
      groups,
      blocked: rows.blocked.map((row) => row.title ?? row.id),
    };
  });
  return cards.sort((a, b) => (a.memberId === null ? 1 : 0) - (b.memberId === null ? 1 : 0) || a.name.localeCompare(b.name, 'en-US') || a.key.localeCompare(b.key));
}

// ------------------------------------------------------------------------------------------------ the words

/**
 * The context line: the people listed and the first blocked item, as Live names the first wait. It never totals
 * what people closed.
 */
export function standupContext(cards: readonly StandupCard[], facts: ContextFacts): string {
  const people = cards.filter((card) => card.memberId !== null);
  const when = facts.today ? 'today, so far' : `on ${facts.day}`;
  const where = facts.across ? `across ${facts.scope}` : `in ${facts.scope}`;
  if (!cards.length) {
    if (facts.filtered) return `Nobody matches these filters ${facts.today ? 'today' : `on ${facts.day}`}`;
    return facts.today ? `Nothing recorded ${where} today, so far` : `Nothing was recorded ${where} ${when}`;
  }
  if (facts.filtered) {
    return people.length === 1 ? `1 person matches: ${people[0].name} ${where} ${when}` : `${count(people.length, 'person', 'people')} match ${where} ${when}`;
  }
  const blocked = cards.flatMap((card) => card.blocked);
  const stuck = blocked.length === 1 ? `; ${blocked[0]} is blocked` : blocked.length > 1 ? `; ${blocked.length} items are blocked` : '';
  // Only the No person named card: an import or a service account recorded the day, which no count of people says.
  if (!people.length) return `Work with no person named ${where} ${when}${stuck}`;
  return `${count(people.length, 'person', 'people')} worked ${where} ${when}${stuck}`;
}

/** Under "Nobody matches these filters": who recorded nothing. */
export function filteredOutLine(person: string | null, team: string | null, scope: string): string {
  if (person) return `${person} recorded nothing in ${scope} that day.`;
  return `Nobody in ${team ?? 'the chosen teams'} recorded anything in ${scope} that day.`;
}

/** "Show 14 more closed": the button under a group longer than eight entries. */
export function moreLabel(word: string, hidden: number): string {
  return `Show ${hidden} more ${word.toLowerCase()}`;
}
