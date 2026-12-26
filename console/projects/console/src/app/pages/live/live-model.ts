import {agentKey, agentName, agentOnDevice, chatAgentName, chatName, count, isDirect, isDirectSession, firstName, personKey, possessive, resourceWords, type Agent, type Claim, type IconName, type Lane, type Project, type Session, type WhoReport} from 'baton-ui';
import type {StepFacts} from '../../sessions/sub-agents';

/** The step a session runs, as the who report names it (R16.24, D547). */
export type RunStep = NonNullable<WhoReport['sessions'][number]['run_step']>;

export interface SessionRow {
  readonly session: Session;
  /**
   * The running step this session runs, by R16.24's rule; null when it runs none, the run's owner included; absent
   * (undefined) only when the server sends no run_step at all.
   */
  readonly runStep?: RunStep | null;
  /** Deprecated words for the step, read only from a server from before run_step (no run_step key at all). */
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

const personName = (session: Session) => session.member?.display_name ?? session.on_behalf_of?.display_name ?? session.service_account ?? 'A service account';

/** The live rows of a who report: sessions that have not ended. */
export function liveRows(report: WhoReport): SessionRow[] {
  return report.sessions
    .filter((row) => row.session.state !== 'ended')
    .map((row) => ({session: row.session, runStep: 'run_step' in row ? (row.run_step ?? null) : undefined, step: row.step ?? null, claims: row.claims}));
}

/**
 * A row's who and where (console.md, Live): "Claude Code" "on ben-xps", "Codex" "on the web"; a chat agent's app is its
 * name. A direct session is the person herself, never an agent: "Lea Park" "in the console", "Lea Park" "in a terminal
 * on lea-mbp" (D726).
 */
export function rowName(session: Session): {readonly who: string; readonly where: string; readonly direct: boolean} {
  if (isDirectSession(session)) {
    const person = session.member?.display_name ?? session.on_behalf_of?.display_name ?? 'A service account';
    return {who: person, where: agentOnDevice(session.agent, session.device), direct: true};
  }
  const who = session.device.kind === 'connector' ? chatAgentName(session.agent) : agentName(session.agent);
  const where = session.device.kind === 'cloud' ? 'on the web' : session.device.kind === 'local' ? `on ${session.device.name}` : '';
  return {who, where, direct: false};
}

/** How many agents a set of sessions runs: each once (R46.9, D529); the person herself in a direct session is none (D726). */
export function agentCount(rows: readonly SessionRow[]): number {
  return new Set(rows.filter((row) => !isDirectSession(row.session)).map((row) => agentKey(row.session))).size;
}

/**
 * The order of a person's rows (console.md, Live): the chat agent first, then each computer's agents by the
 * computer's name, so the sessions of one agent sit together, each agent's in the order they started.
 */
function rowOrder(rows: readonly SessionRow[]): SessionRow[] {
  const firstStart = new Map<string, string>();
  for (const row of rows) {
    const key = agentKey(row.session);
    const start = firstStart.get(key);
    if (!start || row.session.started_at < start) firstStart.set(key, row.session.started_at);
  }
  const place = (session: Session) => (session.device.kind === 'connector' ? 0 : 1);
  return [...rows].sort((a, b) => {
    const ka = agentKey(a.session);
    const kb = agentKey(b.session);
    return (
      place(a.session) - place(b.session) ||
      (place(a.session) ? a.session.device.name.localeCompare(b.session.device.name) : 0) ||
      (ka === kb ? 0 : firstStart.get(ka)!.localeCompare(firstStart.get(kb)!) || ka.localeCompare(kb)) ||
      a.session.started_at.localeCompare(b.session.started_at) ||
      a.session.id.localeCompare(b.session.id)
    );
  });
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
 * People with their sessions: the reader's own person first (D526), then who is in someone's way (waiting, or
 * holding what someone waits for), then by name: never by activity or output (principle 6). A person with no live session is listed only when claims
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
    const sorted = rowOrder(personRows);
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
  return people.sort((a, b) => Number(b.isReader) - Number(a.isReader) || Number(b.inTheWay) - Number(a.inTheWay) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key));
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

interface ContextInput {
  readonly rows: readonly SessionRow[];
  readonly people: readonly PersonGroup[];
  /** "EU fee launch", or the organization's name for all projects. */
  readonly scope: string;
  readonly filtered: boolean;
  /** The past moment the board shows ("Dec 20, 17:00"), or null for now. */
  readonly past?: string | null;
  /** The first wait on a part the reader holds: "Ben waits for 3 Fees by country". */
  readonly wait?: string | null;
}

/**
 * Live's one line of context (console.md, Live): the people listed and their agents, each agent once whatever its
 * number of sessions (R46.9), never a report. "4 people and 6 agents in EU fee launch; Ben waits for 3 Fees by
 * country"; in the past, "At Dec 20, 17:00: 3 people and 3 agents in …".
 */
export function boardContext({rows, people, scope, filtered, past, wait}: ContextInput): string {
  const working = people.filter((person) => person.rows.length);
  if (filtered && !rows.length) return 'No sessions match these filters';
  if (!rows.length) return past ? `At ${past}, no one was working in ${scope}` : `No one is working in ${scope} right now`;
  const counts = `${count(working.length, 'person', 'people')} and ${count(agentCount(rows), 'agent')}`;
  if (filtered) return `${counts} match the filters in ${scope}`;
  if (past) return `At ${past}: ${counts} in ${scope}`;
  return wait ? `${counts} in ${scope}; ${wait}` : `${counts} in ${scope}`;
}

/** A project in Live across All projects: who works there now, and its first wait. */
export interface AcrossRow {
  readonly project: Pick<Project, 'id' | 'key' | 'name'>;
  /** "4 people and 6 agents", each agent once, or null when nobody works there now. */
  readonly working: string | null;
  /** "Ben waits for 3 Fees by country, which you hold", or null when nobody waits. */
  readonly wait: string | null;
  /** The wait without the reader's part, for the context line. */
  readonly waitShort: string | null;
}

/**
 * Live in All projects (console.md, Navigation; D261): one row per project the reader can see, with who works there
 * now and the first wait; projects where someone waits first, then those where people work, then by name.
 */
export function acrossRows(projects: readonly Pick<Project, 'id' | 'key' | 'name'>[], rows: readonly SessionRow[], readerId: string | null): AcrossRow[] {
  const shaped = projects.map((project) => {
    const here = rows.filter((row) => row.session.project?.id === project.id || row.session.project?.key === project.key);
    const people = new Set(here.map((row) => personKey(row.session)));
    const claims = here.flatMap((row) => row.claims);
    const waiting = claims.filter((claim) => claim.state === 'waiting').sort((a, b) => (a.requested_at ?? '').localeCompare(b.requested_at ?? ''))[0];
    const held = waiting ? claims.find((claim) => claim.state === 'granted' && claim.resource_key === waiting.resource_key) : undefined;
    // The claim's own source names a watched folder's root "the whole folder", never "the whole repository".
    const short = waiting ? `${firstWord(waiting.holder.member?.display_name ?? 'Someone')} waits for ${resourceWords(waiting.resource, waiting.source).label}` : null;
    return {
      project,
      working: here.length ? `${count(people.size, 'person', 'people')} and ${count(agentCount(here), 'agent')}` : null,
      wait: short && held && readerId && held.holder.member?.id === readerId ? `${short}, which you hold` : short,
      waitShort: short,
    };
  });
  const rank = (row: AcrossRow) => (row.wait ? 0 : row.working ? 1 : 2);
  return shaped.sort((a, b) => rank(a) - rank(b) || a.project.name.localeCompare(b.project.name));
}

/** "2 of 4 projects have people working now; Ben waits for 3 Fees by country". */
export function acrossContext(rows: readonly AcrossRow[], readerWait: string | null): string {
  if (!rows.length) return 'You cannot see any project yet';
  const working = rows.filter((row) => row.working).length;
  const line = working ? `${working} of ${count(rows.length, 'project')} have people working now` : `Nobody works in your ${rows.length === 1 ? 'project' : 'projects'} right now`;
  const wait = readerWait ?? rows.find((row) => row.waitShort)?.waitShort ?? null;
  return wait ? `${line}; ${wait}` : line;
}

const firstWord = (name: string) => name.split(/\s+/)[0] ?? name;

/** The first wait on a claim the reader holds, the earliest asked first: "Ben waits for 3 Fees by country". */
export function readerWait(claims: readonly Claim[], readerId: string): string | null {
  const first = claims
    .filter((claim) => claim.state === 'waiting' && claims.some((held) => held.state === 'granted' && held.resource_key === claim.resource_key && held.holder.member?.id === readerId))
    .sort((a, b) => (a.requested_at ?? '').localeCompare(b.requested_at ?? ''))[0];
  return first ? `${firstName(first.holder.member?.display_name ?? 'Someone')} waits for ${resourceWords(first.resource, first.source).label}` : null;
}

export interface BoardChange {
  readonly claims: number;
  readonly stale: number;
  readonly ended: readonly string[];
  /** Sub-agents that were live before and have ended since, of sessions still on the board. */
  readonly subAgents?: number;
}

/**
 * What the live region says when a session's row leaves the board: "Ana Ruiz’s session ended.", and a chat by what it
 * is, "Ben Okafor’s Claude chat ended." (D1039).
 */
export function endedLine(session: Session): string {
  return `${possessive(personName(session))} ${session.device.kind === 'connector' ? chatName(session) : 'session'} ended.`;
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
  const ended = before.filter((row) => !afterIds.has(row.session.id)).map((row) => endedLine(row.session));
  const liveLanes = (rows: readonly SessionRow[]) => new Set(rows.flatMap((row) => (row.session.lanes ?? []).filter((lane) => !lane.ended_at).map((lane) => `${row.session.id}|${lane.id}`)));
  const lanesAfter = liveLanes(after);
  const subAgents = [...liveLanes(before)].filter((key) => afterIds.has(key.split('|')[0]) && !lanesAfter.has(key)).length;
  return {claims: changedIds.size, stale, ended, ...(subAgents ? {subAgents} : {})};
}


/**
 * "Live updated: 2 claims changed, 1 session went stale." or null when nothing a reader would notice changed: the
 * live region names the page it sits on (the MCP App's board says "Board updated").
 */
export function changeSummary(change: BoardChange): string | null {
  const parts: string[] = [];
  if (change.claims) parts.push(`${count(change.claims, 'claim')} changed`);
  if (change.stale) parts.push(`${count(change.stale, 'session')} went stale`);
  if (change.ended.length) parts.push(`${count(change.ended.length, 'session')} ended`);
  if (change.subAgents) parts.push(`${count(change.subAgents, 'sub-agent')} finished`);
  return parts.length ? `Live updated: ${parts.join(', ')}.` : null;
}

/** What acts for the reader: their sessions on the board, and their devices and connectors. */
export interface ReaderAgents {
  readonly sessions: readonly Session[];
  /** listAgents for the reader: one agent per host and device or connector that has run for them. */
  readonly agents: readonly Agent[];
}

/**
 * True while an agent acts for the reader: a live session of theirs, or an agent that has run for them. A device or
 * connector on which no agent has run is no agent (R46.9), and neither is the reader herself in the console or a
 * terminal (host_kind direct, D726). Without one, Live offers Connect in your chats.
 */
export function readerHasAgent(readerId: string | null, agents: ReaderAgents): boolean {
  if (!readerId) return true;
  if (agents.sessions.some((session) => session.member?.id === readerId && session.state !== 'ended' && !isDirectSession(session))) return true;
  return agents.agents.some((agent) => agent.member?.id === readerId && !isDirect(agent));
}

/** Where a row's Doing opens: the step it runs in its run, else the run the session owns (docs/design/run-view.md). */
export function doingLink(row: SessionRow): {readonly path: readonly string[]; readonly query: Record<string, string> | null} | null {
  if (row.runStep) return {path: ['/runs', row.runStep.run.id], query: {step: String(row.runStep.number)}};
  return row.session.run ? {path: ['/runs', row.session.run.id], query: null} : null;
}


/** Where a session works, as its row shows it: the source's icon, then the source and its part. */
export interface SessionPlace {
  readonly icon: IconName;
  /** Each part as it reads; tip is the whole address of a source the server knows only by its address. */
  readonly parts: readonly {readonly text: string; readonly key: boolean; readonly tip?: string}[];
}

const SOURCE_ICONS: Record<string, IconName> = {
  git: 'folder-git-2',
  documents: 'library-big',
  folder: 'folder-sync',
  dataset: 'database',
  corpus: 'book-marked',
  uri: 'link',
};
/** Code type only for a repository's paths and branches; a dataset, a table and a folder read as words (D266). */
const KEY_PARTS = new Set(['path', 'branch']);

/** A source's name that is its address: the server names only folder and corpus sources (D902). */
const ADDRESS = /^[a-z][a-z0-9+.-]*:\/\//i;

/** An address's last part: "https://github.com/acme/fee-engine.git" → "fee-engine", "postgresql://warehouse/sales.orders" → "sales.orders". */
function addressName(address: string): string {
  const segments = address.replace(ADDRESS, '').replace(/[?#].*$/, '').split('/').filter(Boolean);
  const last = (segments.at(-1) ?? address).replace(/\.git$/, '');
  try {
    return decodeURIComponent(last);
  } catch {
    return last;
  }
}

/** "acme-analytics › sales.orders", "Pricing › EU fee report.docx", "acme/fee-engine › feat/eu-fee-caps". */
export function sessionPlace(session: Session, projectKey: string | null = null): SessionPlace | null {
  const place = session.place;
  if (place?.source) {
    const source = place.source;
    const key = source.kind === 'git';
    const parts: {text: string; key: boolean; tip?: string}[] = [ADDRESS.test(source.name) ? {text: addressName(source.name), key, tip: source.name} : {text: source.name, key}];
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
  // R16.24: only the step this session runs adds its number; an activity title stays as it is written.
  const step = row.runStep;
  if (step) return {text: `${activity ?? step.name}, step ${step.number} of ${step.of}${step.more ? ` and ${step.more} more` : ''}`, tone: 'plain'};
  // The deprecated words only from a server that does not send run_step: one that does fills them from the run the
  // session owns, which names a step another agent runs (D587).
  const deprecated = step === undefined ? row.step : null;
  return {text: activity ?? deprecated ?? 'Working', tone: 'plain'};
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

export type {StepFacts};

/** One live sub-agent of a session, as its line on Live reads (console.md, Sub-agents under a session). */
export interface SubAgentLine {
  readonly id: string;
  readonly label: string;
  readonly place: {readonly text: string; readonly key: boolean; readonly more: number} | null;
  readonly doing: string;
  readonly since: string;
  /** Whose sub-agent it is, for its accessible name: "a sub-agent of Ana Ruiz’s Claude Code on ana-mbp". */
  readonly of: string;
}

/** At most this many sub-agents show under a session row; the rest are "and 2 more sub-agents". */
export const SUB_AGENT_LINES = 3;

/**
 * The live sub-agents of a session as lines under its row (R1.4, AC-469, D932): the ones that run a step first, by step
 * number, then the rest, the newest first; three at most, and how many more. A line's Doing is "Step 3 of 5" for the
 * step the row already names, "Write the docs, step 4 of 5" for another step, else the session's activity when it
 * belongs to the lane, else "No step named"; its place is its scope's first pattern, null for "Same place".
 */
export function subAgentLines(row: SessionRow, steps: ReadonlyMap<string, StepFacts>, clock: (at: Date) => string): {readonly lines: readonly SubAgentLine[]; readonly more: number} {
  const session = row.session;
  const stepOf = (lane: Lane): StepFacts | null => {
    if (!lane.step) return null;
    if (row.runStep?.id === lane.step) return row.runStep;
    return steps.get(lane.step) ?? null;
  };
  const live = (session.lanes ?? []).filter((lane) => !lane.ended_at).map((lane) => ({lane, step: stepOf(lane)}));
  live.sort((a, b) => {
    if (a.step && b.step) return a.step.number - b.step.number;
    if (a.step || b.step) return a.step ? -1 : 1;
    return Date.parse(b.lane.started_at) - Date.parse(a.lane.started_at);
  });
  // A git path reads in code type; a scope in a document or a dataset reads as words (D266).
  const code = session.place?.source ? session.place.source.kind === 'git' : !!session.branch;
  const {who, where} = rowName(session);
  const owner = `${possessive(personName(session))} ${who}${where ? ` ${where}` : ''}`;
  const lines = live.slice(0, SUB_AGENT_LINES).map(({lane, step}): SubAgentLine => {
    const doing = step
      ? row.runStep?.id === lane.step
        ? `Step ${step.number} of ${step.of}`
        : `${step.name}, step ${step.number} of ${step.of}`
      : session.current_activity?.lane === lane.id
        ? session.current_activity.title
        : 'No step named';
    const patterns = lane.scope_patterns ?? [];
    return {
      id: lane.id,
      label: lane.label,
      place: patterns.length ? {text: patterns[0], key: code, more: patterns.length - 1} : null,
      doing,
      since: `since ${clock(new Date(lane.started_at))}`,
      of: `a sub-agent of ${owner}`,
    };
  });
  return {lines, more: Math.max(0, live.length - SUB_AGENT_LINES)};
}
