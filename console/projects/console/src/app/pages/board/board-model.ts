import {claimPattern, count, listOf, possessive, type Claim, type Me, type Session, type WhoReport} from 'baton-ui';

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

interface AnswerInput {
  readonly rows: readonly SessionRow[];
  readonly people: readonly PersonGroup[];
  readonly blockers: Blockers;
  readonly reader: Me | null;
  /** "Payments", or the organization's name for all projects. */
  readonly scope: string;
  /** The names of the filters that are applied; empty when none. */
  readonly filtered: boolean;
  /** The reader's own conflict, when the inbox has one: it is the fact that matters most. */
  readonly readerConflict?: ReaderConflict | null;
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

const who = (claim: Claim, readerId: string | null) => (claim.holder.member?.id === readerId ? 'you' : claim.holder.member?.display_name ?? 'someone');

/** The answer sentence of the board: who works, then the one fact that matters most (console.md, Live board). */
export function boardAnswer({rows, people, blockers, reader, scope, filtered, readerConflict}: AnswerInput): string {
  const readerId = reader?.member?.id ?? null;
  const peopleCount = people.length;
  if (filtered) {
    if (!rows.length) return 'No sessions match these filters.';
    const names = listOf(people.map((person) => person.name));
    return `${count(peopleCount, 'person', 'people')} and ${count(rows.length, 'session')} match: ${names} in ${scope}.`;
  }
  if (!rows.length) return `No one is working in ${scope} right now.`;
  const head = `${count(peopleCount, 'person', 'people')} and ${count(rows.length, 'agent session')} work in ${scope}.`;
  if (readerConflict) return `${head} ${readerConflict.whose} asked for ${readerConflict.asked}, which ${readerConflict.holder} holds.`;
  return `${head} ${mostImportant(rows, blockers, readerId)}`;
}

function mostImportant(rows: readonly SessionRow[], blockers: Blockers, readerId: string | null): string {
  const waits = rows.flatMap((row) =>
    row.claims
      .filter((claim) => claim.state === 'waiting')
      .map((claim) => ({claim, row, holders: blockers.get(claim.id) ?? []})),
  );
  const named = (wait: (typeof waits)[number]) => {
    const waiter = wait.claim.holder.member?.id === readerId ? 'Your agent' : `${possessive(wait.claim.holder.member?.display_name ?? 'Someone')} agent`;
    const holder = wait.holders[0];
    const pattern = claimPattern(wait.claim);
    if (!holder) return `${waiter} waits for ${pattern}.`;
    const holderName = who(holder, readerId);
    return `${waiter} waits for ${pattern}, which ${holderName} ${holderName === 'you' ? 'hold' : 'holds'}.`;
  };
  const involvesReader = waits.find((wait) => wait.claim.holder.member?.id === readerId || wait.holders.some((holder) => holder.holder.member?.id === readerId));
  if (involvesReader) return named(involvesReader);
  const behindStale = waits.find((wait) => wait.holders.some((holder) => holder.holder.session?.state === 'stale'));
  if (behindStale) {
    const waiter = behindStale.claim.holder.member?.display_name ?? 'Someone';
    return `${waiter} waits for ${claimPattern(behindStale.claim)} behind a stale session.`;
  }
  if (waits.length) return named(waits[0]);
  const stale = rows.find((row) => row.session.state === 'stale');
  if (stale) return `${possessive(personName(stale.session))} session on ${stale.session.device.name} went stale.`;
  return 'Nothing is in anyone’s way.';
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
  readonly kind: 'contention' | 'handoff' | 'request' | 'decision';
  readonly text: string;
  readonly action: string;
  readonly link: readonly string[];
  readonly query?: Readonly<Record<string, string>>;
  /** When it is due or expires, if the record says. */
  readonly due: string | null;
  readonly createdAt: string;
  /** For the overflow line: "Ben Okafor’s decision". */
  readonly short: string;
}

const NEEDS_ORDER: Record<NeedsInput['kind'], number> = {contention: 0, handoff: 1, request: 2, decision: 2};

/** A waiting inbox item, for the overflow line of Needs you. */
export interface WaitingItem {
  readonly id: string;
  /** "Ben Okafor’s decision" */
  readonly short: string;
}

/**
 * The Needs you strip: the reader's conflicts first, then handoffs to the reader, then the rest by what is due first;
 * at most 3 rows. Then one line counting every waiting inbox item not shown, so it agrees with the inbox count (F1):
 * "3 more wait in your inbox. The first is Ben Okafor’s decision."
 */
export function needsStrip(items: readonly NeedsInput[], waiting: readonly WaitingItem[] = []): {rows: readonly NeedsInput[]; more: string | null} {
  const sorted = [...items].sort(
    (a, b) =>
      NEEDS_ORDER[a.kind] - NEEDS_ORDER[b.kind] ||
      (a.due ?? '\uffff').localeCompare(b.due ?? '\uffff') ||
      a.createdAt.localeCompare(b.createdAt) ||
      a.id.localeCompare(b.id),
  );
  const rows = sorted.slice(0, 3);
  const shown = new Set(rows.map((row) => row.id));
  const order = new Map(sorted.map((row, index) => [row.id, index]));
  const rest = waiting
    .filter((item) => !shown.has(item.id))
    .sort((a, b) => (order.get(a.id) ?? Number.MAX_SAFE_INTEGER) - (order.get(b.id) ?? Number.MAX_SAFE_INTEGER) || a.id.localeCompare(b.id));
  if (!rest.length) return {rows, more: null};
  return {rows, more: `${count(rest.length, 'more waits', 'more wait')} in your inbox. The first is ${rest[0].short}.`};
}
