import {count, possessive, type Claim, type Device, type IconName, type Session, type WhoReport} from 'baton-ui';

export interface SessionRow {
  readonly session: Session;
  readonly step: string | null;
  readonly claims: readonly Claim[];
}

export interface PersonGroup {
  readonly key: string;
  readonly name: string;
  readonly isReader: boolean;
  readonly team: string | null;
  readonly rows: readonly SessionRow[];
  /** Claims parked for this person's next coding session (R35.13), shown when they have no live session. */
  readonly parked: readonly Claim[];
  readonly inTheWay: boolean;
  readonly tally: string;
}

/** For each waiting claim, the granted claims of other sessions it waits behind. */
export type Blockers = ReadonlyMap<string, readonly Claim[]>;

const personKey = (session: Session) => session.member?.id ?? session.on_behalf_of?.id ?? `sa:${session.service_account ?? session.id}`;
const personName = (session: Session) => session.member?.display_name ?? session.on_behalf_of?.display_name ?? session.service_account ?? 'A service account';

/** The live rows of a who report: sessions that have not ended. */
export function liveRows(report: WhoReport): SessionRow[] {
  return report.sessions.filter((row) => row.session.state !== 'ended').map((row) => ({session: row.session, step: row.step ?? null, claims: row.claims}));
}

function tally(rows: readonly SessionRow[]): string {
  const claims = rows.flatMap((row) => row.claims);
  const waiting = claims.some((claim) => claim.state === 'waiting');
  const held = claims.filter((claim) => claim.state === 'granted').length;
  const parts = [count(rows.length, 'session')];
  if (waiting) parts.push('waiting');
  if (held) parts.push(count(held, 'claim'));
  if (!waiting && !held) parts.push('no claims');
  return parts.join(' · ');
}

/**
 * People with their sessions, sorted by who is in someone's way (waiting, or holding what someone waits for), then
 * by name: never by activity or output (principle 6). A person with no live session is listed only when claims
 * are parked for them.
 */
export function groupByPerson(
  rows: readonly SessionRow[],
  readerId: string | null,
  teamOf: (memberId: string | null) => string | null,
  parked: readonly Claim[] = [],
  scope = 'this project',
  /** People in a conflict the rows cannot show, such as the reader's refused request. */
  inConflict: ReadonlySet<string> = new Set(),
): PersonGroup[] {
  const groups = new Map<string, SessionRow[]>();
  for (const row of rows) {
    const key = personKey(row.session);
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  const people: PersonGroup[] = [...groups.entries()].map(([key, personRows]) => {
    const sorted = [...personRows].sort((a, b) => a.session.started_at.localeCompare(b.session.started_at) || a.session.id.localeCompare(b.session.id));
    const claims = sorted.flatMap((row) => row.claims);
    return {
      key,
      name: personName(sorted[0].session),
      isReader: key === readerId,
      team: teamOf(sorted[0].session.member?.id ?? null),
      rows: sorted,
      parked: [],
      inTheWay: inConflict.has(key) || claims.some((claim) => claim.state === 'waiting' || (claim.state === 'granted' && claim.queue_length > 0)),
      tally: tally(sorted),
    };
  });
  const parkedBy = new Map<string, Claim[]>();
  for (const claim of parked) {
    const member = claim.holder.member;
    if (!member || groups.has(member.id)) continue;
    parkedBy.set(member.id, [...(parkedBy.get(member.id) ?? []), claim]);
  }
  for (const [memberId, claims] of parkedBy) {
    people.push({
      key: memberId,
      name: claims[0].holder.member?.display_name ?? 'Someone',
      isReader: memberId === readerId,
      team: teamOf(memberId),
      rows: [],
      parked: claims,
      inTheWay: claims.some((claim) => claim.queue_length > 0),
      tally: `No live session · ${count(claims.length, 'claim')} parked for their next session in ${scope}`,
    });
  }
  return people.sort((a, b) => Number(b.inTheWay) - Number(a.inTheWay) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key));
}

/** How many hold a shared claim on the same resource, among the claims on the board. */
export function sharedHolders(rows: readonly SessionRow[]): ReadonlyMap<string, number> {
  const byKey = new Map<string, number>();
  for (const claim of rows.flatMap((row) => row.claims)) {
    if (claim.mode === 'shared' && claim.state === 'granted') byKey.set(claim.resource_key, (byKey.get(claim.resource_key) ?? 0) + 1);
  }
  return byKey;
}

/** A claim the reader's session asked for and someone else holds. */
export interface ReaderConflict {
  /** The project the conflict is in, so a board of another project leaves it out of its answer. */
  readonly project?: string | null;
  /** "Your Claude Code session on lea-mbp" */
  readonly whose: string;
  readonly asked: string;
  readonly holder: string;
  /** The holder's pattern when it is broader than what was asked: "src/**\/*.sql". */
  readonly heldAs: string | null;
  /** "11:10" */
  readonly until: string | null;
}

/** "Your Claude Code session on lea-mbp asked for X. Ben Okafor holds it, as part of src/**\/*.sql, until 11:10." */
export function conflictRow(conflict: ReaderConflict): string {
  const held = conflict.heldAs && conflict.heldAs !== conflict.asked ? `, as part of ${conflict.heldAs},` : '';
  const until = conflict.until ? ` until ${conflict.until}` : '';
  return `${conflict.whose} asked for ${conflict.asked}. ${conflict.holder} holds it${held}${until}.`.replace(',.', '.');
}

interface ContextInput {
  readonly rows: readonly SessionRow[];
  readonly people: readonly PersonGroup[];
  /** "EU fee launch", or the organization's name for all projects. */
  readonly scope: string;
  readonly filtered: boolean;
  /** The past moment the board shows ("Dec 20, 17:00"), or null for now. */
  readonly past?: string | null;
}

/**
 * The board's one line of context (DESIGN.md, Page header): counts with what they count, never a report. "4 people
 * and 5 agent sessions in EU fee launch"; in the past, "At Dec 20, 17:00: 3 people and 3 agent sessions in …".
 */
export function boardContext({rows, people, scope, filtered, past}: ContextInput): string {
  const working = people.filter((person) => person.rows.length);
  if (filtered && !rows.length) return 'No sessions match these filters';
  if (!rows.length) return past ? `At ${past}, no one was working in ${scope}` : `No one is working in ${scope} right now`;
  const counts = `${count(working.length, 'person', 'people')} and ${count(rows.length, 'agent session')}`;
  if (filtered) return `${counts} match the filters in ${scope}`;
  return past ? `At ${past}: ${counts} in ${scope}` : `${counts} in ${scope}`;
}

export interface BoardChange {
  readonly claims: number;
  readonly stale: number;
  readonly ended: readonly string[];
}

/** What changed between two board readings, for the live region's summary. */
export function boardChange(before: readonly SessionRow[], after: readonly SessionRow[]): BoardChange {
  const claimKey = (claim: Claim) => `${claim.id}|${claim.state}|${claim.mode}|${claim.lease_end?.at ?? ''}|${claim.queue_length}`;
  const beforeClaims = new Set(before.flatMap((row) => row.claims.map(claimKey)));
  const afterClaims = new Set(after.flatMap((row) => row.claims.map(claimKey)));
  const changedIds = new Set<string>();
  for (const key of beforeClaims) if (!afterClaims.has(key)) changedIds.add(key.split('|')[0]);
  for (const key of afterClaims) if (!beforeClaims.has(key)) changedIds.add(key.split('|')[0]);
  const wasStale = new Set(before.filter((row) => row.session.state === 'stale').map((row) => row.session.id));
  const stale = after.filter((row) => row.session.state === 'stale' && !wasStale.has(row.session.id)).length;
  const afterIds = new Set(after.map((row) => row.session.id));
  const ended = before.filter((row) => !afterIds.has(row.session.id)).map((row) => `${possessive(personName(row.session))} session ended.`);
  return {claims: changedIds.size, stale, ended};
}

/** "Board updated: 2 claims changed, 1 session went stale." or null when nothing a reader would notice changed. */
export function changeSummary(change: BoardChange): string | null {
  const parts: string[] = [];
  if (change.claims) parts.push(`${count(change.claims, 'claim')} changed`);
  if (change.stale) parts.push(`${count(change.stale, 'session')} went stale`);
  if (change.ended.length) parts.push(`${count(change.ended.length, 'session')} ended`);
  return parts.length ? `Board updated: ${parts.join(', ')}.` : null;
}

export interface NeedsInput {
  readonly id: string;
  readonly kind: 'contention' | 'handoff' | 'request' | 'take' | 'question' | 'decision' | 'approval';
  /** The ask, as the card's title: "Ben waits for 3 Fees by country", "Include NL in the summary?". */
  readonly title: string;
  /** Who asks and when: "Ben Okafor, 1st in line since 10:31". */
  readonly meta: string;
  /** Their words, two lines at most. */
  readonly quote?: string | null;
  /** The claims it is about, as pills. */
  readonly claims?: readonly Claim[];
  readonly icon: IconName;
  readonly action: string;
  readonly link: readonly string[];
  readonly query?: Readonly<Record<string, string>>;
  /** When it is due or expires, if the record says. */
  readonly due: string | null;
  readonly createdAt: string;
  /** For the overflow line: "Ben Okafor’s decision". */
  readonly short: string;
  /** The project it belongs to: the board's own project comes first. */
  readonly project?: string | null;
}

/** What acts for the reader: their sessions on the board, and their devices and connectors. */
export interface ReaderAgents {
  readonly sessions: readonly Session[];
  /** listDevices with member=me: a device token and a connector each belong to one of these. */
  readonly devices: readonly Device[];
}

/**
 * True while something acts for the reader: a live session of theirs, or an active device or connector of theirs.
 * Without one, the board offers Connect Claude where Needs you would say that nothing waits.
 */
export function readerHasAgent(readerId: string | null, agents: ReaderAgents): boolean {
  if (!readerId) return true;
  if (agents.sessions.some((session) => session.member?.id === readerId && session.state !== 'ended')) return true;
  return agents.devices.some((device) => device.member?.id === readerId && device.status === 'active');
}

/** A waiting inbox item, for the overflow line of Needs you. */
export interface WaitingItem {
  readonly id: string;
  /** "Ben Okafor’s decision" */
  readonly short: string;
}

/**
 * Needs you: at most three action cards, the first asks of the reader's inbox in the inbox's own order (D217: the
 * server's, newest first, until the inbox carries when each ask waits since and ends), the board's own project
 * first and the reader's own conflict before the rest. Then the count of every waiting inbox item not shown, so it
 * agrees with the inbox count (F1): "5 more in your inbox".
 */
export function needsStrip(
  items: readonly NeedsInput[],
  waiting: readonly WaitingItem[] = [],
  scopeProject: string | null = null,
): {rows: readonly NeedsInput[]; more: string | null} {
  const inScope = (item: NeedsInput) => (scopeProject && item.project !== scopeProject ? 1 : 0);
  const conflict = (item: NeedsInput) => (item.kind === 'contention' ? 0 : 1);
  // A stable sort: within the same project and kind of ask, the items keep the order the inbox gave them.
  const sorted = [...items].sort((a, b) => inScope(a) - inScope(b) || conflict(a) - conflict(b));
  const rows = sorted.slice(0, 3);
  const shown = new Set(rows.map((row) => row.id));
  const order = new Map(sorted.map((row, index) => [row.id, index]));
  const rest = waiting
    .filter((item) => !shown.has(item.id))
    .sort((a, b) => (order.get(a.id) ?? Number.MAX_SAFE_INTEGER) - (order.get(b.id) ?? Number.MAX_SAFE_INTEGER) || a.id.localeCompare(b.id));
  if (!rest.length) return {rows, more: null};
  return {rows, more: `${rest.length} more in your inbox`};
}

/** Where a session works, as its row shows it: the source's icon, then the source and its part. */
export interface SessionPlace {
  readonly icon: IconName;
  readonly parts: readonly {readonly text: string; readonly key: boolean}[];
}

const SOURCE_ICONS: Record<string, IconName> = {
  git: 'folder-git-2',
  documents: 'library-big',
  folder: 'folder-sync',
  dataset: 'database',
  corpus: 'book-marked',
  uri: 'link',
};
const KEY_PARTS = new Set(['dataset', 'partition', 'path', 'branch', 'folder']);

/** "acme-analytics › sales.orders", "Pricing › EU fee report.docx", "acme/fee-engine › feat/eu-fee-caps". */
export function sessionPlace(session: Session, projectKey: string | null = null): SessionPlace | null {
  const place = session.place;
  if (place?.source) {
    const source = place.source;
    const parts = [{text: source.name, key: source.kind === 'git' || source.kind === 'dataset'}];
    if (place.part) parts.push({text: place.part.label, key: KEY_PARTS.has(place.part.kind)});
    return {icon: SOURCE_ICONS[source.kind] ?? 'link', parts};
  }
  // A coding session from before sources: its project's repository and branch.
  if (session.branch) {
    const repository = session.project?.key ?? projectKey;
    return {icon: 'folder-git-2', parts: [...(repository ? [{text: repository, key: true}] : []), {text: session.branch, key: true}]};
  }
  return null;
}

/** What a session does now, in one line, and how it reads: plain, quiet (idle), or a warning (stale). */
export interface SessionDoing {
  readonly text: string;
  readonly tone: 'plain' | 'quiet' | 'warn';
}

/**
 * "Recompute EU volumes on v13"; idle: "No activity for 18 min, holds nothing"; stale: "No heartbeat for 9 min; its
 * claim lapses at 10:43". At a past moment the row speaks of that moment, with no countdown or heartbeat.
 */
export function sessionDoing(row: SessionRow, now: Date, clock: (at: Date) => string, past: string | null = null): SessionDoing {
  const session = row.session;
  const held = row.claims.filter((claim) => claim.state === 'granted');
  const minutes = Math.max(1, Math.round((now.getTime() - Date.parse(session.last_seen_at)) / 60_000));
  if (past) {
    if (session.state === 'stale') return {text: `Stale at ${past}`, tone: 'warn'};
    if (session.state === 'idle') return {text: `Idle at ${past}${held.length ? '' : ', held nothing'}`, tone: 'quiet'};
    return {text: session.current_activity?.title ?? `Active at ${past}`, tone: 'plain'};
  }
  if (session.state === 'stale') {
    const ends = held.map((claim) => claim.lease_end?.at).filter((at): at is string => !!at).sort()[0];
    const lapse = ends ? `; ${held.length === 1 ? 'its claim lapses' : 'its claims lapse'} at ${clock(new Date(ends))}` : '';
    return {text: `No heartbeat for ${minutes} min${lapse}`, tone: 'warn'};
  }
  if (session.state === 'idle') return {text: `No activity for ${minutes} min${held.length ? '' : ', holds nothing'}`, tone: 'quiet'};
  const activity = session.current_activity?.title;
  const step = row.step && row.step !== activity && !activity?.includes(row.step) ? ` (${row.step})` : '';
  return {text: activity ? `${activity}${/\bstep\b/.test(activity) ? '' : step}` : (row.step ?? 'Working'), tone: 'plain'};
}

/** A row's claims in the order a reader scans them: what the session holds, then what it waits for, then the rest. */
export function claimOrder(claims: readonly Claim[]): Claim[] {
  const rank = (claim: Claim) => (claim.state === 'granted' ? (claim.mode === 'intent' ? 1 : 0) : claim.state === 'waiting' ? 2 : 3);
  return [...claims].sort((a, b) => rank(a) - rank(b));
}

/** When a session was last seen: "now" or "1 min" while active, the clock time once it went quiet. */
export function lastSeen(session: Session, now: Date, clock: (at: Date) => string): string {
  const at = new Date(session.last_seen_at);
  const seconds = Math.round((now.getTime() - at.getTime()) / 1000);
  if (session.state === 'active') {
    if (seconds < 60) return 'now';
    if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  }
  return clock(at);
}

/** "Payments team, data analysis", "Payments lead, writing": the person's team and the first thing they do. */
export function personMeta(team: {readonly name: string; readonly lead: boolean} | null, capabilities: readonly string[] | undefined): string | null {
  const WORK: Record<string, string> = {data: 'data analysis', research: 'research', writing: 'writing', review: 'review', software: 'software', code: 'software', design: 'design'};
  const first = capabilities?.[0];
  const work = first ? (WORK[first] ?? first) : null;
  const where = team ? `${team.name} ${team.lead ? 'lead' : 'team'}` : null;
  return [where, work].filter(Boolean).join(', ') || null;
}
