import {
  absoluteTime,
  agentKey,
  agentListName,
  clockWithSeconds,
  count,
  firstName,
  isDirectSession,
  ordinal,
  personKey,
  possessive,
  problemSlug,
  resourceWords,
  serviceAccountFor,
  shortSpan,
  timePhrase,
  type AuthoredText,
  type Claim,
  type Conflict,
  type Handoff,
  type InboxItem,
  type MemberRef,
  type Problem,
  type RunStepRef,
  type Request,
  type Session,
} from 'baton-ui';
import type {BoardSnapshot, LiveBoardHoldLimits, StatusResult} from './mcp-types';

// The live board's words and order (docs/design/mcp-app.md), computed from what baton answered. Pure functions:
// the board component and its store only call them.

export interface Reader {
  readonly memberId: string | null;
  readonly name: string | null;
  /** This chat's own session, from the answer that rendered the board. */
  readonly sessionId: string | null;
}

/**
 * The reader: who baton says is looking (`reader.member`), also when this chat has no session; this chat's own
 * session comes from the answer that rendered the board.
 */
export function readerOf(status: StatusResult | null, snapshot: BoardSnapshot | null): Reader {
  const member = snapshot?.reader.member ?? null;
  return {memberId: member?.id ?? null, name: member?.display_name ?? null, sessionId: status?.session?.id ?? null};
}

/** The `_meta` key of `baton_board`'s answer that holds the texts as written (contracts/mcp-app.md, Text and safety). */
export const AS_WRITTEN_META = 'io.firefly.baton/as_written';

/**
 * The snapshot as the board shows it. `baton_board`'s structured content frames every text a person or agent wrote,
 * since a host without MCP Apps may hand it to the model; the texts as written travel in the answer's `_meta`, which
 * hosts do not give the model, each by its JSON Pointer (RFC 6901) in the structured content. Each goes back only
 * where its pointer names a string of the answer; the answer itself is not changed.
 */
export function withTextsAsWritten<T>(structured: T, meta: Readonly<Record<string, unknown>> | undefined): T {
  const texts = meta?.[AS_WRITTEN_META];
  if (!texts || typeof texts !== 'object') return structured;
  const shown = structuredClone(structured);
  for (const [pointer, text] of Object.entries(texts)) if (typeof text === 'string') putText(shown, pointer, text);
  return shown;
}

function putText(root: unknown, pointer: string, text: string): void {
  if (!pointer.startsWith('/')) return;
  const tokens = pointer.slice(1).split('/').map((token) => token.replaceAll('~1', '/').replaceAll('~0', '~'));
  const last = tokens.pop() as string;
  const parent = tokens.reduce<unknown>((node, token) => childOf(node, token), root);
  if (typeof childOf(parent, last) === 'string') (parent as Record<string, unknown>)[last] = text;
}

/** The value a pointer's token names in a node: an array's index or an object's own key, else undefined. */
function childOf(node: unknown, token: string): unknown {
  if (Array.isArray(node)) return /^(0|[1-9][0-9]*)$/.test(token) ? node[Number(token)] : undefined;
  if (node !== null && typeof node === 'object' && Object.hasOwn(node, token)) return (node as Record<string, unknown>)[token];
  return undefined;
}

const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]']);

/**
 * The console's address as baton gave it, the only place the board links to: https, or http on this machine (a
 * development server); never with credentials or anything but an address.
 */
export function consoleAddress(snapshot: Pick<BoardSnapshot, 'console_url'> | null): string | null {
  const raw = snapshot?.console_url;
  if (!raw) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  const secure = url.protocol === 'https:' || (url.protocol === 'http:' && LOOPBACK.has(url.hostname));
  if (!secure || url.username || url.password || url.search || url.hash) return null;
  return `${url.origin}${url.pathname}`.replace(/\/+$/, '');
}

interface CardBase {
  /** Stable across refreshes, so focus and an open field stay with their card. */
  readonly key: string;
  readonly title: string;
  readonly meta: string;
}

/** The reader's agent asked for something another person holds (`my_conflicts`). */
export interface ConflictCard extends CardBase {
  readonly kind: 'conflict';
  readonly conflict: Conflict;
  /** The holder's claim, as the board lists it, for its pill. */
  readonly held: Claim | null;
  /** "Ben Okafor · Codex holds it until 11:10"; the holder's reason, quoted, follows it. */
  readonly holds: string;
  /** "You are first in line." */
  readonly place: string;
  /** The message field's first words. */
  readonly askText: string;
  readonly holderFirst: string;
  /** A claim already in a handoff cannot be asked for. */
  readonly inHandoff: boolean;
  /** The reader chose Wait: the card is one line while it is the same conflict. */
  readonly folded: boolean;
}

/** Someone waits for a claim the reader holds: first in line, by a handoff request, or both (`waiting_for_me`). */
export interface WaiterCard extends CardBase {
  readonly kind: 'waiter';
  readonly mine: Claim;
  /** The waiting claim first in line, or null when only a request waits. */
  readonly waiter: Claim | null;
  /** Who gets the claim when the reader hands it over: the first waiter's member, else the requester. */
  readonly receiver: MemberRef | null;
  /** The newest handoff request about the claim, open or answered. */
  readonly request: Request | null;
  /** Their words: the request's note, else the waiting claim's reason. */
  readonly note: AuthoredText | null;
  /** What Hand it over does, said before the member presses (the host's prompt is the confirmation). */
  readonly before: string;
  /** The Not yet field's first words, the reader's own to change. */
  readonly notYetText: string;
  /** The request is answered: the one line the card folds to, naming the answer. */
  readonly answered: string | null;
}

export interface HandoffCard extends CardBase {
  readonly kind: 'handoff';
  readonly handoff: Handoff;
  /** The work items it carries, by title, or by id where baton gave no title (an item the reader may not read). */
  readonly items: readonly string[];
  /** The project's hold limits, which the accept's outcome line says. */
  readonly limits: LiveBoardHoldLimits;
}

/** The chips of a step's result marks (R44.4), once per kind, in their contract's order. */
export type MarkChip = 'sourceChanged' | 'sourceMissing' | 'inputChanged';
const MARK_CHIP: Record<NonNullable<InboxItem['marks']>[number]['mark'], MarkChip> = {source_changed: 'sourceChanged', source_missing: 'sourceMissing', input_changed: 'inputChanged'};

/** A step approval addressed to the reader (D115, D117): it needs its evidence, so it links to the console. */
export interface ApprovalCard extends CardBase {
  readonly kind: 'approval';
  readonly item: InboxItem;
  readonly marks: readonly MarkChip[];
}

export type NeedCard = ConflictCard | WaiterCard | HandoffCard | ApprovalCard;

const personName = (session: Pick<Session, 'member' | 'on_behalf_of' | 'service_account'> | null | undefined) =>
  session?.member?.display_name ?? session?.on_behalf_of?.display_name ?? session?.service_account ?? 'Someone';

/**
 * "Codex on ben-xps", "Claude Cowork", "Claude in claude.ai", "Claude Code on the web": an agent by its own label and
 * where it runs, the same name the console gives it (R46.9, AC-434).
 */
function agentShort(agent: Session['agent'] | null | undefined, device: Session['device'] | null | undefined): string {
  return agent ? agentListName(agent, device ?? null) : 'an agent';
}



/** "a file", "a section", "a dataset": what a claim's resource is, in the conflict's title. */
function thing(claim: Pick<Claim, 'resource'> | null): string {
  switch (claim?.resource.kind) {
    case 'doc_part':
      return 'a section';
    case 'doc':
      return 'a document';
    case 'dataset':
      return 'a dataset';
    case 'named':
      return claim.resource.named?.startsWith('question:') ? 'a question' : 'a part of the work';
    case 'path':
      return 'a file';
    default:
      return 'a part of the work';
  }
}

const endsAt = (card: NeedCard): string => (card.kind === 'handoff' ? card.handoff.expires_at.at : card.kind === 'approval' ? (card.item.ends_at ?? '9999') : '9999');
const PLACES = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth'];
/** "first", "second", … "tenth", then "11th": a place in line in words, as Inbox and Live say it. */
export const placeWord = (position: number): string => PLACES[position - 1] ?? ordinal(position);
const inLine = (claim: Claim) => (claim.queue_position ? `${placeWord(claim.queue_position)} in line` : 'in line');
const ANSWER_SHOWN = 80;

/** "Refunds API", "Refunds API and T-ih0ledger0001", "Refunds API and 2 more items". */
function itemsPhrase(items: readonly string[]): string {
  if (items.length <= 2) return items.join(' and ');
  return `${items[0]} and ${items.length - 1} more items`;
}

/**
 * Needs you, in the inbox's order (console.md, Inbox): the reader's own conflicts first, then who waits on the
 * reader now (the earliest first), then what ends first: handoffs by their expiry, approvals by their due time.
 * `folded` holds the conflicts the reader chose to wait on: they stay, as one line.
 */
export function needsYou(snapshot: BoardSnapshot, reader: Reader, approvals: readonly InboxItem[], folded: ReadonlySet<string>, now: Date, zone: string): NeedCard[] {
  const byId = new Map(snapshot.claims.map((claim) => [claim.id, claim]));
  const inHandoff = new Set(snapshot.my_pending_handoffs.flatMap((handoff) => handoff.claims.map((claim) => claim.id)));
  const at = (iso: string) => absoluteTime(new Date(iso), now, zone);

  const conflicts: ConflictCard[] = snapshot.my_conflicts.map((conflict) => {
    const held = byId.get(conflict.claim) ?? null;
    const holder = conflict.holder.member?.display_name ?? 'Someone';
    const pattern = conflict.patterns.join(', ');
    // The reader's waiting claim that this one blocks, as baton paired them: the earliest in line first.
    const asked =
      snapshot.my_waits
        .filter((wait) => wait.blocked_by.includes(conflict.claim))
        .map((wait) => byId.get(wait.claim))
        .filter((claim): claim is Claim => !!claim)
        .sort((a, b) => (a.queue_position ?? 99) - (b.queue_position ?? 99) || (a.requested_at ?? '').localeCompare(b.requested_at ?? ''))[0] ?? null;
    const askedBy = asked ? `Your ${agentShort(asked.holder.agent, asked.holder.device)}` : 'Your agent';
    const askedAt = asked?.requested_at ? ` asked at ${at(asked.requested_at)}` : ' asked for it';
    const line = asked?.queue_position ? `You are ${placeWord(asked.queue_position)} in line.` : conflict.queue_length ? `${count(conflict.queue_length, 'person', 'people')} would wait before you.` : 'You would be first in line.';
    const key = `conflict:${conflict.claim}`;
    return {
      kind: 'conflict',
      key,
      title: `${firstName(holder)} holds ${thing(held)} your agent asked for`,
      meta: `${askedBy}${askedAt}`,
      conflict,
      held,
      holds: `${holder} · ${agentShort(conflict.holder.agent, conflict.holder.device)} holds it until ${at(conflict.lease_end.at)}`,
      place: line,
      askText: `Could you hand ${pattern} to me when you reach a stopping point?`,
      holderFirst: firstName(holder),
      inHandoff: inHandoff.has(conflict.claim) || !!held?.carried_by,
      folded: folded.has(key),
    };
  });

  const waiters: WaiterCard[] = [];
  for (const entry of snapshot.waiting_for_me) {
    const mine = byId.get(entry.claim);
    // A claim the reader handed over waits for the receiver to accept: nothing more to do here.
    if (!mine || mine.carried_by) continue;
    const waiter = entry.first_waiter ? (byId.get(entry.first_waiter) ?? null) : null;
    const request = entry.request;
    const from = waiter?.holder ?? request?.from ?? null;
    const receiver = waiter?.holder.member ?? request?.from.member ?? null;
    const who = receiver?.display_name ?? 'Someone';
    const label = resourceWords(mine.resource, mine.source).label;
    const agent = from ? agentShort(from.agent, from.device) : null;
    const when = waiter ? `${inLine(waiter)} since ${at(entry.since)}` : `asked at ${at(entry.since)}`;
    const keeper = mine.holder.session?.id && mine.holder.session.id === reader.sessionId ? 'This chat' : `Your ${agentShort(mine.holder.agent, mine.holder.device)}`;
    const answer = request?.state === 'answered' ? request.answer?.text.trim() : null;
    const shown = answer && answer.length > ANSWER_SHOWN ? `${answer.slice(0, ANSWER_SHOWN - 1).trimEnd()}…` : answer;
    waiters.push({
      kind: 'waiter',
      key: `waiter:${mine.id}`,
      title: `${firstName(who)} waits for ${label}`,
      meta: agent ? `${who} · ${agent}, ${when}` : `${who}, ${when}`,
      mine,
      waiter,
      receiver,
      request,
      note: request?.text ?? waiter?.reason ?? null,
      before: `${firstName(who)} gets ${label} after accepting the handoff. ${keeper} keeps it until then.`,
      notYetText: `Not yet: I still need ${label}. I will hand it over when I reach a stopping point.`,
      answered: request?.state === 'answered' ? `You answered${request.answered_at ? ` at ${at(request.answered_at)}` : ''}${shown ? `: “${shown}”` : '.'}` : null,
    });
  }
  waiters.sort((a, b) => entrySince(snapshot, a).localeCompare(entrySince(snapshot, b)));

  const titles = new Map(snapshot.handoff_items.map((item) => [item.id, item.title]));
  const handoffs: HandoffCard[] = snapshot.my_pending_handoffs
    .filter((handoff) => handoff.state === 'proposed' || handoff.state === 'acknowledged')
    .map((handoff) => {
      const sender = handoff.sender.member?.display_name ?? 'Someone';
      const items = handoff.items.map((id) => titles.get(id) ?? id);
      return {
        kind: 'handoff',
        key: `handoff:${handoff.id}`,
        title: items.length ? `Handoff from ${sender}: ${itemsPhrase(items)}` : `Handoff from ${sender}`,
        meta: `${sender} · ${agentShort(handoff.sender.agent, handoff.sender.device)}, ends ${timePhrase(new Date(handoff.expires_at.at), now, zone).replace(/^today /, '')}`,
        handoff,
        items,
        limits: snapshot.limits,
      };
    });

  const project = snapshot.project?.id;
  const asks: ApprovalCard[] = approvals
    .filter((item) => item.kind === 'approval' && !item.done_at && item.actions.includes('approve') && (!project || !item.project || item.project.id === project))
    .map((item) => ({
      kind: 'approval',
      key: `approval:${item.id}`,
      title: item.summary,
      meta: item.ends_at ? `Due ${timePhrase(new Date(item.ends_at), now, zone)}` : 'Waits for your approval',
      item,
      marks: [...new Set((item.marks ?? []).map((mark) => MARK_CHIP[mark.mark]))],
    }));

  const ending = [...handoffs, ...asks].sort((a, b) => endsAt(a).localeCompare(endsAt(b)) || a.key.localeCompare(b.key));
  return [...conflicts, ...waiters, ...ending];
}

const entrySince = (snapshot: BoardSnapshot, card: WaiterCard) => snapshot.waiting_for_me.find((entry) => entry.claim === card.mine.id)?.since ?? '';

export interface SessionRow {
  readonly session: Session;
  /** The step this session runs, from the snapshot's run_steps (R16.24); null when it runs none or baton does not say. */
  readonly runStep?: RunStepRef | null;
  /** "Service account for Lea Park" on a service account's session filed under the person it acts for; else null. */
  readonly actingFor: string | null;
  readonly claims: readonly Claim[];
}

export interface PersonGroup {
  readonly key: string;
  readonly name: string;
  readonly isReader: boolean;
  /** Waits for something, or holds what someone waits for. */
  readonly inTheWay: boolean;
  readonly rows: readonly SessionRow[];
}

const STATE_RANK: Record<Session['state'], number> = {active: 0, idle: 1, stale: 2, ended: 3};
const claimRank = (claim: Claim) => (claim.state === 'granted' ? (claim.mode === 'intent' ? 1 : 0) : claim.state === 'waiting' ? 2 : 3);

/**
 * Who works here: the project's agent sessions grouped by their person, a console sign-in left out (it is a person
 * reading, not an agent working). The reader's own person first (D526), then people in someone's way, then by name
 * (never by activity or output); in a person, this chat first, then the chat agents, then live before quiet, then the
 * oldest. Each session lists its claims, held ones first.
 */
export function peopleOf(snapshot: BoardSnapshot, reader: Reader): PersonGroup[] {
  const sessions = snapshot.sessions.filter((session) => session.state !== 'ended' && session.device.kind !== 'web_console');
  const groups = new Map<string, Session[]>();
  for (const session of sessions) {
    const key = personKey(session);
    groups.set(key, [...(groups.get(key) ?? []), session]);
  }
  const claimsOf = (session: Session) => snapshot.claims.filter((claim) => claim.holder.session?.id === session.id).sort((a, b) => claimRank(a) - claimRank(b) || a.id.localeCompare(b.id));
  const people = [...groups.entries()].map(([key, list]): PersonGroup => {
    const rows = [...list]
      .sort(
        (a, b) =>
          Number(b.id === reader.sessionId) - Number(a.id === reader.sessionId) ||
          Number(b.device.kind === 'connector') - Number(a.device.kind === 'connector') ||
          STATE_RANK[a.state] - STATE_RANK[b.state] ||
          a.started_at.localeCompare(b.started_at) ||
          a.id.localeCompare(b.id),
      )
      .map((session) => ({session, runStep: snapshot.run_steps?.[session.id] ?? null, actingFor: serviceAccountFor(session), claims: claimsOf(session)}));
    const claims = rows.flatMap((row) => row.claims);
    return {
      key,
      name: personName(list[0]),
      isReader: !!reader.memberId && key === reader.memberId,
      inTheWay: claims.some((claim) => claim.state === 'waiting' || (claim.state === 'granted' && claim.queue_length > 0)),
      rows,
    };
  });
  return people.sort((a, b) => Number(b.isReader) - Number(a.isReader) || Number(b.inTheWay) - Number(a.inTheWay) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key));
}

/**
 * "2 things wait for you; 4 people and 6 agents work here", "1 thing waits for you: a handoff from Lea Park", "Nothing
 * waits for you; …", "No one works in EU fee launch right now". Each agent counts once, whatever its number of
 * sessions, as the console's Live counts them (R46.9).
 */
export function contextLine(cards: readonly NeedCard[], people: readonly PersonGroup[], project: string): string {
  // One agent per host, person and device, the console's own key (R46.9); the person herself in a terminal is none (D726).
  const agents = new Set(people.flatMap((person) => person.rows.filter((row) => !isDirectSession(row.session)).map((row) => agentKey(row.session)))).size;
  const working = agents ? `${count(people.length, 'person', 'people')} and ${count(agents, 'agent')} work here` : null;
  if (cards.length === 1) return `1 thing waits for you: ${oneThing(cards[0])}`;
  if (cards.length > 1) return working ? `${cards.length} things wait for you; ${working}` : `${cards.length} things wait for you`;
  return working ? `Nothing waits for you; ${working}` : `No one works in ${project} right now`;
}

function oneThing(card: NeedCard): string {
  switch (card.kind) {
    case 'handoff':
      return `a handoff from ${card.handoff.sender.member?.display_name ?? 'someone'}`;
    case 'waiter':
      return `${card.receiver?.display_name ?? 'someone'} waits for ${resourceWords(card.mine.resource, card.mine.source).label}`;
    case 'conflict':
      return `${card.conflict.holder.member?.display_name ?? 'someone'} holds what your agent asked for`;
    case 'approval':
      return `an approval, ${card.item.summary.replace(/^Approve /, '')}`;
  }
}

/** The member's first board after connecting (`reader.first_time`): who they are connected as, and what to ask. */
export function firstTimeLine(snapshot: BoardSnapshot): string | null {
  const reader = snapshot.reader;
  if (!reader.first_time || !reader.member) return null;
  return `Connected as ${reader.member.display_name} to ${possessive(reader.organization.name)} baton. Try “who works on what here?” or “claim a section of a document for me”.`;
}

/**
 * What baton gave the reader from the queue while this chat was quiet: the `granted_from_queue` notices of the
 * answer that rendered the board, once per claim, at the notice's time (R38.7).
 */
export function quietGrants(status: StatusResult | null, snapshot: BoardSnapshot, now: Date, zone: string): string[] {
  const claims = new Map([...(status?.claims ?? []), ...snapshot.claims].map((claim) => [claim.id, claim]));
  const said = new Set<string>();
  const lines: string[] = [];
  for (const notice of status?.notices ?? []) {
    const claim = notice.kind === 'granted_from_queue' && notice.ref ? claims.get(notice.ref) : undefined;
    if (!claim || said.has(claim.id)) continue;
    said.add(claim.id);
    lines.push(`You got ${resourceWords(claim.resource, claim.source).label} at ${absoluteTime(new Date(notice.created_at), now, zone)} while this chat was quiet.`);
  }
  return lines;
}

/** "Ben Okafor · Codex on ben-xps", "You · Claude Cowork, this chat", "You · Claude Code on lea-mbp". */
export function sessionTitle(session: Session, reader: Reader): {who: string; agent: string} {
  const mine = !!reader.memberId && session.member?.id === reader.memberId;
  const agent = agentShort(session.agent, session.device);
  if (session.id === reader.sessionId) return {who: 'You', agent: `${agent}, this chat`};
  return {who: mine ? 'You' : personName(session), agent};
}

/** Where a session works, for the line under its row: the part, else the source, else its branch. */
export function sessionWhere(session: Session): string | null {
  return session.place?.part?.label ?? session.place?.source?.name ?? session.branch ?? null;
}

/** What a session does now: "Recompute EU volumes on v13", "Fact check, step 6 of 8"; idle and stale say so. */
export function sessionDoes(row: SessionRow, now: Date, zone: string): {text: string; tone: 'plain' | 'quiet' | 'warn'} {
  const session = row.session;
  if (session.state === 'stale') {
    const ends = row.claims
      .filter((claim) => claim.state === 'granted')
      .map((claim) => claim.lease_end?.at)
      .filter((at): at is string => !!at)
      .sort()[0];
    if (ends) return {text: `${row.claims.filter((claim) => claim.state === 'granted').length === 1 ? 'Its claim lapses' : 'Its claims lapse'} at ${absoluteTime(new Date(ends), now, zone)}`, tone: 'warn'};
    return {text: `No call or heartbeat since ${absoluteTime(new Date(session.last_seen_at), now, zone)}`, tone: 'warn'};
  }
  if (session.state === 'idle') {
    const seconds = Math.max(60, Math.round((now.getTime() - Date.parse(session.last_seen_at)) / 1000));
    return {text: `No activity for ${shortSpan(seconds)}`, tone: 'quiet'};
  }
  const activity = session.current_activity?.title ?? null;
  // R16.24: only the step this session runs adds its number; a title that mentions a step stays as it is written.
  const step = row.runStep;
  if (step) return {text: `${activity ?? step.name}, step ${step.number} of ${step.of}${step.more ? ` and ${step.more} more` : ''}`, tone: 'plain'};
  if (activity) return {text: activity, tone: 'plain'};
  return {text: row.claims.length ? '' : 'Nothing claimed yet', tone: 'quiet'};
}

/** Under a claim of this chat with less than 10 minutes left: "lapses in 6 min unless you use this chat" (ADR 0040). */
export function leaseWarning(claim: Claim, reader: Reader, now: Date): string | null {
  if (claim.state !== 'granted' || !claim.lease_end || !reader.sessionId || claim.holder.session?.id !== reader.sessionId) return null;
  const seconds = Math.round((Date.parse(claim.lease_end.at) - now.getTime()) / 1000);
  if (seconds >= 600 || seconds < 0) return null;
  return `lapses in ${Math.min(9, Math.max(1, Math.round(seconds / 60)))} min unless you use this chat`;
}

export interface Freshness {
  /** paused: the host hides the frame, so the board calls nothing until it is shown again (D29). */
  readonly phase: 'loading' | 'live' | 'updating' | 'paused' | 'resuming' | 'stale';
  /** generated_at of baton's last answer: baton's time, never the reader's clock (D29). */
  readonly at: string | null;
  readonly pausedAt: string | null;
}

export function freshness(state: Freshness, zone: string): {text: string; tone: 'live' | 'quiet' | 'paused' | 'warn'} {
  const at = state.at ? clockWithSeconds(new Date(state.at), zone) : null;
  switch (state.phase) {
    case 'loading':
      return {text: 'Loading…', tone: 'quiet'};
    case 'updating':
      return {text: 'Updating…', tone: 'quiet'};
    case 'paused': {
      const paused = state.pausedAt ? clockWithSeconds(new Date(state.pausedAt), zone).slice(0, 5) : null;
      return {text: paused ? `Paused at ${paused}` : 'Paused', tone: 'paused'};
    }
    case 'resuming': {
      const paused = state.pausedAt ? clockWithSeconds(new Date(state.pausedAt), zone).slice(0, 5) : null;
      return {text: paused ? `Paused at ${paused}, updating…` : 'Updating…', tone: 'paused'};
    }
    case 'stale':
      return {text: at ? `Not updated since ${at}` : 'Not updated', tone: 'warn'};
    default:
      return {text: at ? `Updated ${at}` : 'Updated', tone: 'live'};
  }
}

export interface BoardRefusal {
  readonly icon: 'log-in' | 'key-round' | 'plug' | 'lock';
  readonly tone: 'info' | 'warning';
  readonly title: string;
  readonly body: string;
}

/**
 * A refusal of the whole board (docs/design/mcp-app.md, States), in the host's name ("Claude", "ChatGPT"), or null
 * when the board keeps what it shows and retries (rate limits, an outage).
 */
export function boardProblem(problem: Problem, context: {host: string; project: string | null}): BoardRefusal | null {
  const slug = problemSlug(problem);
  const tokenEnded = slug === 'token-expired' || /connector token/i.test(problem.detail ?? '');
  if (problem.status === 401 || slug === 'unauthorized' || slug === 'token-expired') {
    if (tokenEnded) {
      return {
        icon: 'key-round',
        tone: 'warning',
        title: 'Your baton connector token ended',
        body: `Make a new one in baton under My agents, Connect in your chats, and paste it into ${context.host}’s connector settings. Your Claude Code and Codex sessions keep working.`,
      };
    }
    return {icon: 'log-in', tone: 'info', title: 'Your baton sign-in ended', body: 'Open baton in your chat app’s connector settings and connect again. Your records in baton are kept.'};
  }
  if (slug === 'surface-disabled') {
    const chatgpt = context.host === 'ChatGPT';
    const off = surfaceOff(problem, context.host);
    if (off) {
      const ask = off.ask ? `${off.ask} to turn ${chatgpt ? 'it on' : 'on Claude connectors'}.` : off.whom;
      return {icon: 'plug', tone: 'info', title: off.title, body: `${ask} Your Claude Code and Codex sessions keep working.`};
    }
    return {
      icon: 'plug',
      tone: 'info',
      title: chatgpt ? 'ChatGPT is turned off for your organization' : 'Claude connectors are off for your organization',
      body: `Ask your organization’s admins to turn ${chatgpt ? 'it' : 'Claude connectors'} on in baton. Your Claude Code and Codex sessions keep working.`,
    };
  }
  if (slug === 'forbidden' || slug === 'insufficient-scope' || slug === 'not-found') {
    const project = context.project ?? 'this project';
    return {icon: 'lock', tone: 'info', title: `You cannot see ${project}`, body: `Ask a maintainer of ${project} for access.`};
  }
  return null;
}

/** "Omar Haddad", "Omar Haddad or Lea Park", "Omar Haddad, Lea Park or Tom Nguyen". */
function orList(names: readonly string[]): string {
  return names.length <= 1 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}`;
}

/**
 * A surface-disabled problem that names the organization (to an active member only) and whom to ask, as the
 * organization's setting says (D521): its admins ("Ask Omar Haddad or Lea Park, Acme’s admins,", followed by what to
 * ask), its own text ("Acme says whom to ask: …"), or nobody ("Ask an admin of Acme; the console lists them"), which
 * is also what a server from before the setting gets, since it names the organization alone. Null when baton named no
 * organization (a service token, or a failed read).
 */
function surfaceOff(problem: Problem, host: string): {title: string; ask: string | null; whom: string} | null {
  const organization = problem.organization?.name;
  if (!organization) return null;
  const title = host === 'ChatGPT' ? `ChatGPT is turned off for ${organization}` : `Claude connectors are off for ${organization}`;
  const contact = problem.contact;
  const admins = contact?.setting === 'admins' ? contact.admins.slice(0, 3).map((admin) => admin.display_name) : [];
  if (admins.length) return {title, ask: `Ask ${orList(admins)}, ${possessive(organization)} ${admins.length === 1 ? 'admin' : 'admins'},`, whom: ''};
  if (contact?.setting === 'text' && contact.text) return {title, ask: null, whom: `${organization} says whom to ask: ${contact.text}.`};
  return {title, ask: null, whom: `Ask an admin of ${organization}; the console lists them.`};
}

/** Why an action did not go through: the member canceled the host's prompt, the host blocks writes, or baton refused. */
export type ActionFailure = {readonly canceled: true} | {readonly blocked: true} | {readonly problem: Problem};

/** The line shown in place, above the card's buttons; null when there is nothing to say (a canceled prompt is a choice). */
export function actionProblem(failure: ActionFailure, context: {host: string}): string | null {
  if ('canceled' in failure) return null;
  if ('blocked' in failure) {
    return `${context.host} did not allow this action. Your plan or settings may allow only reading; you can still use the board, or answer in the baton console.`;
  }
  const problem = failure.problem;
  const holder = problem.holder?.member?.display_name;
  switch (problemSlug(problem)) {
    case 'already-accepted':
      return holder ? `${holder} accepted it already.` : 'Someone accepted it already. The handoff leaves at the next refresh.';
    case 'transition-not-allowed':
      return 'This handoff ended meanwhile: it expired or was withdrawn. Nothing changed.';
    case 'claim-no-longer-held':
      return holder ? `This claim already ended: ${firstName(holder)} released it. Nothing changed.` : 'This claim already ended. Nothing changed.';
    case 'reason-required':
      return 'Write at least 10 characters, so they know why.';
    case 'carried-elsewhere':
      return 'This claim is already in another handoff, so it cannot be asked for.';
    case 'unauthorized':
    case 'token-expired':
      return 'Your baton sign-in ended. Open baton in your chat app’s connector settings and connect again. Your records in baton are kept.';
    case 'surface-disabled': {
      const off = surfaceOff(problem, context.host);
      if (off) return `${off.title}. ${off.ask ? `${off.ask} to turn ${context.host === 'ChatGPT' ? 'it' : 'them'} on.` : off.whom}`;
      return `${context.host === 'ChatGPT' ? 'ChatGPT is' : 'Claude connectors are'} off for your organization. Ask your organization’s admins to turn ${context.host === 'ChatGPT' ? 'it' : 'them'} on.`;
    }
    case 'forbidden':
    case 'person-required':
    case 'insufficient-scope':
      return 'baton does not allow this from a chat. Nothing changed; you can do it in the baton console.';
    case 'rate-limited':
    case 'unavailable':
    default:
      return 'baton did not answer. Nothing changed; try again in a moment.';
  }
}

/** What the live region says after a refresh: events a reader must hear, and the summary a newer one replaces. */
export interface ChangeSummary {
  /** "A handoff from Lea Park arrived.": kept, once each, when a newer summary replaces this one. */
  readonly events: readonly string[];
  /** "Board updated: 3 claims changed, 1 session ended."; null when nothing a reader would notice changed. */
  readonly summary: string | null;
}

/**
 * The live region's words for a refresh (at most every 10 seconds, the announcer throttles): handoffs that arrived,
 * then "Board updated: 3 claims changed, 1 session ended."
 */
export function changeSummary(before: BoardSnapshot, after: BoardSnapshot, reader: Reader): ChangeSummary {
  const key = (claim: Claim) => `${claim.id}|${claim.state}|${claim.mode}|${claim.lease_end?.at ?? ''}|${claim.queue_length}|${claim.queue_position ?? ''}`;
  const was = new Set(before.claims.map(key));
  const is = new Set(after.claims.map(key));
  const changed = new Set<string>();
  for (const one of was) if (!is.has(one)) changed.add(one.split('|')[0]);
  for (const one of is) if (!was.has(one)) changed.add(one.split('|')[0]);
  const live = new Set(after.sessions.map((session) => session.id));
  const ended = before.sessions.filter((session) => !live.has(session.id)).length;
  const known = new Set(before.my_pending_handoffs.map((handoff) => handoff.id));
  const arrived = after.my_pending_handoffs.filter((handoff) => !known.has(handoff.id) && (!reader.memberId || handoff.receiver.member?.id === reader.memberId || handoff.receiver.kind !== 'member'));
  const parts: string[] = [];
  if (changed.size) parts.push(`${count(changed.size, 'claim')} changed`);
  if (ended) parts.push(`${count(ended, 'session')} ended`);
  return {
    events: arrived.map((handoff) => `A handoff from ${handoff.sender.member?.display_name ?? 'someone'} arrived.`),
    summary: parts.length ? `Board updated: ${parts.join(', ')}.` : null,
  };
}
