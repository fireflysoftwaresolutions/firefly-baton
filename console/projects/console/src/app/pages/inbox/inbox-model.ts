import {absoluteTime, claimPattern, count, firstName, listOf, possessive, type Claim, type InboxItem, type Session} from 'baton-ui';
import {WAITING_KINDS} from '../../core/inbox-count';
import {canReceive, chatName, isCodingSession, isGitPath, sessionBound, sessionName} from '../../sessions/claim-destinations';

export {canReceive, chatName, isCodingSession, isGitPath, sessionName};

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
}

export interface InboxRowView {
  readonly item: InboxItem;
  readonly facts: RowFacts;
  readonly waiting: boolean;
}

/** Waiting items first by what expires or is due first, then For your information, newest first. */
export function sortRows(rows: readonly InboxRowView[]): {waiting: InboxRowView[]; information: InboxRowView[]} {
  const waiting = rows
    .filter((row) => row.waiting)
    .sort((a, b) => (a.facts.due ?? '￿').localeCompare(b.facts.due ?? '￿') || a.item.created_at.localeCompare(b.item.created_at) || a.item.id.localeCompare(b.item.id));
  const information = rows
    .filter((row) => !row.waiting)
    .sort((a, b) => b.item.created_at.localeCompare(a.item.created_at) || a.item.id.localeCompare(b.item.id));
  return {waiting, information};
}

export function isWaiting(item: InboxItem): boolean {
  return WAITING_KINDS.has(item.kind) && !item.done_at;
}

/**
 * The inbox's answer: "5 things wait for you. Cara Lind’s request is due first, at 12:00; the handoff from Ana Ruiz
 * expires at 02:00."
 */
export function inboxAnswer(waiting: readonly InboxRowView[], now: Date, zone: string): string {
  if (!waiting.length) return 'Nothing waits for you.';
  const head = `${count(waiting.length, 'thing')} ${waiting.length === 1 ? 'waits' : 'wait'} for you.`;
  const first = waiting.find((row) => row.facts.due);
  if (!first?.facts.due) return head;
  const time = (at: string) => absoluteTime(new Date(at), now, zone);
  const firstPart =
    first.facts.noun === 'handoff'
      ? `The handoff from ${first.facts.who ?? 'someone'} expires first, at ${time(first.facts.due)}`
      : `${first.facts.who ? possessive(first.facts.who) : 'A'} ${first.facts.noun} is due first, at ${time(first.facts.due)}`;
  const handoff = waiting.find((row) => row !== first && row.facts.noun === 'handoff' && row.facts.due);
  const handoffPart = handoff ? `; the handoff from ${handoff.facts.who ?? 'someone'} expires at ${time(handoff.facts.due!)}` : '';
  return `${head} ${firstPart}${handoffPart}.`;
}

const ready = (session: Session) => session.state === 'active' || session.state === 'idle';

/**
 * Where the carried claims can go. `session` sends them all to that session; `split` and `next` send none, so each
 * claim takes its own default (D96): git paths the latest active or idle coding session, else they park; other
 * claims the latest coding session, else the latest chat or Cowork session, else they park.
 */
export type ClaimTarget =
  | {readonly kind: 'session'; readonly session: Session}
  /** Mixed handoff with only a chat or Cowork session live: code parks for the next coding session, the rest goes to it. */
  | {readonly kind: 'split'; readonly chat: Session}
  /** Nothing live can take them: they park for the next session. */
  | {readonly kind: 'next'};

/**
 * The choices of "Give the claims to" and the preselected one, which is what the server would pick (D63, D65, D71,
 * D93, D96): the latest active coding session; with none, a mixed handoff splits and the rest goes to the latest
 * chat, and a handoff of documents and questions goes to that chat; git paths never go to a chat unless the reader
 * picks it. "Your next session" is offered only when the server can park everything, that is when no chat or Cowork
 * session would take the claims that are not git paths.
 */
export function claimTargets(sessions: readonly Session[], sendingSession: string | null, claims: readonly Claim[]): {choices: ClaimTarget[]; preselected: ClaimTarget | null} {
  const live = sessions.filter((session) => session.state !== 'ended' && session.id !== sendingSession && canReceive(session));
  const recent = (a: Session, b: Session) => b.last_seen_at.localeCompare(a.last_seen_at) || b.started_at.localeCompare(a.started_at) || a.id.localeCompare(b.id);
  const coding = live.filter(isCodingSession).sort(recent);
  const chats = live.filter((session) => !isCodingSession(session)).sort(recent);
  const sessionChoices: ClaimTarget[] = [...coding, ...chats].map((session) => ({kind: 'session', session}) as const);
  const {code, other} = sessionBound(claims);
  const readyCoding = coding.find(ready);
  if (readyCoding) return {choices: sessionChoices, preselected: sessionChoices.find((choice) => choice.kind === 'session' && choice.session === readyCoding)!};
  const readyChat = chats.find(ready);
  if (readyChat && other.length) {
    if (code.length) {
      const split: ClaimTarget = {kind: 'split', chat: readyChat};
      return {choices: [split, ...sessionChoices], preselected: split};
    }
    return {choices: sessionChoices, preselected: sessionChoices.find((choice) => choice.kind === 'session' && choice.session === readyChat)!};
  }
  const next: ClaimTarget = {kind: 'next'};
  return {choices: [next, ...sessionChoices], preselected: next};
}

/** "src/api/** and docs/refunds.md". */
export function claimList(claims: readonly Claim[]): string {
  return listOf(claims.map((claim) => claimPattern(claim)));
}

/** "Ben Okafor keeps waiting for src/api/users.py, now behind you." from each waiter's own request. */
export function waitersBehind(waiters: readonly Claim[], behind = 'you'): string | null {
  if (!waiters.length) return null;
  return waiters
    .map((waiter) => `${waiter.holder.member?.display_name ?? 'Someone'} keeps waiting for ${claimPattern(waiter)}, ${behind === 'you' ? 'now behind you' : `behind ${behind}`}.`)
    .join(' ');
}

export interface AcceptFacts {
  readonly claims: readonly Claim[];
  readonly firstWaiters: readonly Claim[];
  /** The titles of the items it carries: "Refunds API". */
  readonly items: readonly string[];
  readonly runs: number;
  readonly project: string;
  /** "18:42", the end of the policy's maximum hold from now, for parked claims. */
  readonly parkedUntil: string;
  readonly maxHoldHours: number;
  /** How long a chat or Cowork session keeps a claim that is not a git path after its last call (ADR 0040). */
  readonly connectorLeaseMinutes: number;
}

/** When a chosen chat's claims end unless it is used again: git paths after 10 minutes, other claims after the connector lease. */
export interface ChatEnds {
  readonly code: string | null;
  readonly other: string | null;
}

function ownership(facts: AcceptFacts, capital: boolean): string {
  const parts: string[] = [];
  if (facts.items.length) parts.push(`${capital ? 'You become' : 'you become'} the assignee of ${listOf([...facts.items])}`);
  if (facts.runs) parts.push(`${parts.length ? 'you' : capital ? 'You' : 'you'} own ${facts.runs === 1 ? 'its run' : 'its runs'}`);
  return parts.join(', and ');
}

const is = (claims: readonly unknown[]) => (claims.length === 1 ? 'is' : 'are');

/** "the section", "the documents", "the rest": what a split sends to the chat. */
export function otherNoun(claims: readonly Claim[]): string {
  const kinds = new Set(claims.map((claim) => (claim.resource.kind === 'path' ? 'folder' : claim.resource.kind)));
  const plural = claims.length > 1;
  if (kinds.size !== 1) return 'the rest';
  switch ([...kinds][0]) {
    case 'doc_part':
      return plural ? 'the sections' : 'the section';
    case 'doc':
      return plural ? 'the documents' : 'the document';
    case 'dataset':
      return plural ? 'the datasets' : 'the dataset';
    case 'folder':
      return plural ? 'the folders' : 'the folder';
    default:
      return 'the rest';
  }
}

function parkLine(facts: AcceptFacts, code: readonly Claim[], other: readonly Claim[]): string {
  const all = [...code, ...other];
  const first = facts.firstWaiters[0];
  const after = first ? `they expire and ${first.holder.member?.display_name ?? 'the first waiter'} gets ${claimPattern(first)}` : 'they expire';
  const adopts = !other.length
    ? `Your next coding session in ${facts.project} adopts them with new tokens.`
    : !code.length
      ? `Your next session in ${facts.project}, a chat or Cowork session included, adopts them with new tokens.`
      : `Your next coding session in ${facts.project} adopts ${claimList(code)}, and your next session there, a chat or Cowork session included, adopts ${claimList(other)}, with new tokens.`;
  return [
    `baton parks ${claimList(all)} for you: others see them as parked for you and wait behind them. ${adopts}`,
    `If none starts by ${facts.parkedUntil} (${possessive(facts.project)} maximum hold of ${count(facts.maxHoldHours, 'hour')}), ${after}. Your inbox warns you 10 minutes before.`,
  ].join(' ');
}

function chatLine(session: Session, facts: AcceptFacts, code: readonly Claim[], other: readonly Claim[], ends: ChatEnds): string {
  const chat = chatName(session);
  const first = facts.firstWaiters[0];
  const then = first ? `, and then ${first.holder.member?.display_name ?? 'the first waiter'} gets ${claimPattern(first)}` : '';
  const codeEnds = ends.code ? `, at ${ends.code} unless you use it again` : '';
  const minutes = facts.connectorLeaseMinutes;
  if (!other.length) {
    return `When you accept, your ${chat} holds ${claimList(code)} while you use it. They end 10 minutes after the chat’s last call to baton${codeEnds}${then}.`;
  }
  const otherEnds = ends.other ? `: at ${ends.other} unless you use it again` : '';
  if (!code.length) {
    const waiters = waitersBehind(facts.firstWaiters) ?? 'Nobody waits for them.';
    return `When you accept, your ${chat} holds ${claimList(other)} with new tokens. They last ${count(minutes, 'minute')} after its last call to baton and renew while you use it${otherEnds}. ${waiters}`;
  }
  const codeClaims = code.length === 1 ? `Its claim on ${claimList(code)} ends` : `Its claims on ${claimList(code)} end`;
  const otherLast = other.length === 1 ? 'lasts' : 'last';
  const otherRenew = other.length === 1 ? 'renews' : 'renew';
  return `When you accept, your ${chat} holds ${claimList([...code, ...other])} with new tokens. ${codeClaims} 10 minutes after its last call to baton${codeEnds}${then}; ${claimList(other)} ${otherLast} ${count(minutes, 'minute')} after that call and ${otherRenew} while you use it.`;
}

/** The outcome line under the choices, which follows the choice (console.md, Where accepted claims go). */
export function acceptOutcome(target: ClaimTarget | null, facts: AcceptFacts, ends: ChatEnds = {code: null, other: null}): string {
  const {code, other} = sessionBound(facts.claims);
  const all = [...code, ...other];
  const own = ownership(facts, false);
  const tail = ownership(facts, true);
  if (!target || target.kind === 'next') {
    const lines = all.length ? [parkLine(facts, code, other)] : [];
    if (own) lines.push(`When you accept, ${own}.`);
    return lines.join(' ');
  }
  if (target.kind === 'split') {
    const chat = chatName(target.chat);
    const sentence = `When you accept, your ${chat} holds ${claimList(other)} with ${other.length === 1 ? 'a new token' : 'new tokens'}, and baton parks ${claimList(code)} for your next coding session in ${facts.project} until ${facts.parkedUntil}. Others see ${code.length === 1 ? 'it' : 'them'} as parked for you.`;
    return tail ? `${sentence} ${tail}.` : sentence;
  }
  const session = target.session;
  if (!isCodingSession(session)) {
    if (!all.length) return tail ? `When you accept, ${own}.` : 'When you accept, the handoff is yours.';
    const line = chatLine(session, facts, code, other, ends);
    return tail ? `${line} ${tail}.` : line;
  }
  const waiters = waitersBehind(facts.firstWaiters);
  const parts = [all.length ? `${sessionName(session)} holds ${claimList(all)} with new tokens` : null, own || null].filter(Boolean);
  const sentence = parts.length ? `When you accept, ${parts.join(', ')}.` : 'When you accept, the handoff is yours.';
  return waiters ? `${sentence} ${waiters}` : sentence;
}


/** The toast after an accept, naming where the claims went. */
export function acceptToast(target: ClaimTarget | null, claims: readonly Claim[], project: string, parkedUntil: string | null): string {
  const {code, other} = sessionBound(claims);
  const all = [...code, ...other];
  if (!all.length) return 'Accepted. The handoff is yours.';
  const until = parkedUntil ? `, until ${parkedUntil}` : '';
  if (!target || target.kind === 'next') {
    if (!other.length) return `Accepted. ${claimList(code)} ${is(code)} parked for your next coding session in ${project}${until}.`;
    if (!code.length) return `Accepted. ${claimList(other)} ${is(other)} parked for your next session in ${project}${until}.`;
    return `Accepted. ${claimList(code)} ${is(code)} parked for your next coding session in ${project} and ${claimList(other)} for your next session there${until}.`;
  }
  if (target.kind === 'split') {
    return `Accepted. Your ${chatName(target.chat)} holds ${claimList(other)}; ${claimList(code)} ${is(code)} parked for your next coding session in ${project}${until}.`;
  }
  if (!isCodingSession(target.session)) return `Accepted. Your ${chatName(target.session)} holds ${claimList(all)} now.`;
  return `Accepted. ${sessionName(target.session)} holds ${claimList(all)} now.`;
}

/** The consequences of declining a handoff, by whether the sender's session is still live. */
export function declineLines(sender: string, senderLive: boolean, claims: readonly Claim[], firstWaiters: readonly Claim[], items: readonly string[], runs: number): string[] {
  const first = firstName(sender);
  const lines: string[] = [];
  if (claims.length) {
    if (senderLive) {
      lines.push(`${possessive(first)} session is live, so ${claimList(claims)} ${claims.length === 1 ? 'goes' : 'go'} back to it with new tokens.`);
      const behind = waitersBehind(firstWaiters, first);
      if (behind) lines.push(behind);
    } else {
      const waiter = firstWaiters[0];
      lines.push(
        waiter
          ? `${possessive(first)} session is not live, so ${claimList(claims)} ${claims.length === 1 ? 'is' : 'are'} released, and ${waiter.holder.member?.display_name ?? 'the first waiter'}, 1st waiting, gets ${claimPattern(waiter)}.`
          : `${possessive(first)} session is not live, so ${claimList(claims)} ${claims.length === 1 ? 'is' : 'are'} released.`,
      );
    }
  }
  const kept = [...items, ...(runs ? [runs === 1 ? 'its run' : 'its runs'] : [])];
  if (items.length) lines.push(`${listOf(kept)} stay with ${first}.`);
  return lines;
}
