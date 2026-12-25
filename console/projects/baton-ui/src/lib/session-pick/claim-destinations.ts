import type {Claim, Session} from '../api';
import {chatAgentName, isDirectSession} from '../attribution/agents';

// Where claims go when someone else's work is handed over without naming a session: an accepted handoff that sends
// no session, and the successor of a removed member (R35.12, D63, D65, D93, D96, D99). The server decides; the
// console computes the same answer so it can say it before the reader confirms.

const CODING_HOSTS = new Set(['claude_code', 'codex', 'sdk', 'cursor', 'cli']);

/**
 * A coding session edits files in a checkout; a chat (a connector) does not, and neither does the
 * person herself in a terminal outside any agent (host_kind direct, D726).
 */
export function isCodingSession(session: Session): boolean {
  if (isDirectSession(session)) return false;
  return session.device.kind !== 'connector' && session.device.kind !== 'web_console' && (CODING_HOSTS.has(session.host_kind) || session.device.kind === 'local' || session.device.kind === 'cloud');
}

/**
 * A session that may receive claims: any agent session, coding or chat; never a console sign-in (D99), nor the
 * person herself in a terminal, which the server gives no claims by default either (host_kind direct, D726).
 */
export function canReceive(session: Session): boolean {
  return session.device.kind !== 'web_console' && !isDirectSession(session);
}

/** A path claim in a git source, which only a coding session works on; documents, parts, datasets, named resources and folder paths are not (D90, D93). */
export function isGitPath(claim: Claim): boolean {
  return claim.resource.kind === 'path' && claim.enforcement !== 'advisory';
}

/** The claims that follow a session: work item claims always go to the member, whatever the session. */
export function sessionBound(claims: readonly Claim[]): {code: Claim[]; other: Claim[]} {
  const bound = claims.filter((claim) => claim.resource.kind !== 'item' && claim.lease_class !== 'member');
  return {code: bound.filter(isGitPath), other: bound.filter((claim) => !isGitPath(claim))};
}

/**
 * The one source that the claims a chat can work on name, or null when they name none or several. Questions name no
 * source; they go where the documents beside them go.
 */
export function claimsSource(claims: readonly Claim[]): NonNullable<Claim['source']> | null {
  const sources = claims.flatMap((claim) => (claim.source ? [claim.source] : []));
  return sources.length && sources.every((source) => source.id === sources[0].id) ? sources[0] : null;
}

/** The session is a chat working in that source: where documents of it go first (D384). */
export function worksIn(session: Session, source: NonNullable<Claim['source']> | null): boolean {
  return !!source && !isCodingSession(session) && session.place?.source?.id === source.id;
}

const ready = (session: Session) => session.state === 'active' || session.state === 'idle';
const recent = (a: Session, b: Session) => b.last_seen_at.localeCompare(a.last_seen_at) || b.started_at.localeCompare(a.started_at) || a.id.localeCompare(b.id);

/** One destination of the carried claims: a session, or null when they park for the member's next session. */
export interface ClaimDestination {
  readonly session: Session | null;
  readonly claims: readonly Claim[];
}

/**
 * Where each session-bound claim goes when no session is named: git paths to the receiver's latest active or idle
 * coding session in the claim's project, else they park; other claims to the latest chat working in
 * their one source when none of the claims is a git path (D384), else to that coding session, else to the latest
 * chat there, else they park. Sessions are the receiver's own; claims without a project use every
 * session given. Destinations come in the order: coding session, chat, parked.
 */
export function defaultDestinations(claims: readonly Claim[], sessions: readonly Session[]): ClaimDestination[] {
  const live = sessions.filter((session) => session.state !== 'ended' && canReceive(session) && ready(session)).sort(recent);
  const inProject = (claim: Claim) => live.filter((session) => !claim.project || !session.project || session.project.id === claim.project);
  const {code, other} = sessionBound(claims);
  const source = code.length ? null : claimsSource(other);
  const by = new Map<Session | null, Claim[]>();
  const send = (claim: Claim, session: Session | null) => by.set(session, [...(by.get(session) ?? []), claim]);
  for (const claim of code) send(claim, inProject(claim).find(isCodingSession) ?? null);
  for (const claim of other) {
    const here = inProject(claim);
    const working = here.find((session) => worksIn(session, source));
    send(claim, working ?? here.find(isCodingSession) ?? here.find((session) => !isCodingSession(session)) ?? null);
  }
  const rank = (session: Session | null) => (session === null ? 2 : isCodingSession(session) ? 0 : 1);
  return [...by.entries()].map(([session, held]) => ({session, claims: held})).sort((a, b) => rank(a.session) - rank(b.session));
}

/** The surfaces of the one Claude connector: claude.ai in a browser, Claude Desktop's chat and Cowork (D791). */
const CLAUDE_SURFACES = new Set(['claude.ai', 'Claude Desktop']);

/**
 * "Claude chat", "ChatGPT chat": how the console names a chat session in a sentence, by the surface the server says it
 * runs on, never by how its host was detected (D1039). claude.ai, Claude Desktop's chat and Cowork share one connector,
 * so every chat through it is a Claude chat; a session without a surface is named by its agent's product.
 */
export function chatName(session: Session): string {
  const surface = session.surface ?? '';
  if (CLAUDE_SURFACES.has(surface)) return 'Claude chat';
  if (surface) return `${surface} chat`;
  return `${agentName({...session, agent: {...session.agent, label: undefined}})} chat`;
}

/** "Claude Code", "Codex", "Claude": the agent of a session. */
function agentName(session: Session): string {
  return session.agent.label ?? (session.host_kind === 'claude_code' ? 'Claude Code' : session.host_kind === 'codex' ? 'Codex' : session.host_kind === 'claude' ? 'Claude' : session.host_kind);
}

/** "Claude Code on lea-mbp", "Claude in claude.ai" (a chat agent, by its own label else its app). */
export function sessionName(session: Session): string {
  const agent = agentName(session);
  if (session.device.kind === 'connector') return chatAgentName(session.agent);
  if (session.device.kind === 'cloud') return `${agent} on the web`;
  return `${agent} on ${session.device.name}`;
}
