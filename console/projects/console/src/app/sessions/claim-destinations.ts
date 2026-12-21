import type {Claim, Session} from 'baton-ui';

// Where claims go when someone else's work is handed over without naming a session: an accepted handoff that sends
// no session, and the successor of a removed member (R35.12, D63, D65, D93, D96, D99). The server decides; the
// console computes the same answer so it can say it before the reader confirms.

const CODING_HOSTS = new Set(['claude_code', 'codex', 'sdk', 'cursor', 'cli']);

/** A coding session edits files in a checkout; a chat or Cowork session (a connector) does not. */
export function isCodingSession(session: Session): boolean {
  return session.device.kind !== 'connector' && session.device.kind !== 'web_console' && (CODING_HOSTS.has(session.host_kind) || session.device.kind === 'local' || session.device.kind === 'cloud');
}

/** A session that may receive claims: any agent session, coding, chat or Cowork; never a console sign-in (D99). */
export function canReceive(session: Session): boolean {
  return session.device.kind !== 'web_console';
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

const ready = (session: Session) => session.state === 'active' || session.state === 'idle';
const recent = (a: Session, b: Session) => b.last_seen_at.localeCompare(a.last_seen_at) || b.started_at.localeCompare(a.started_at) || a.id.localeCompare(b.id);

/** One destination of the carried claims: a session, or null when they park for the member's next session. */
export interface ClaimDestination {
  readonly session: Session | null;
  readonly claims: readonly Claim[];
}

/**
 * Where each session-bound claim goes when no session is named: git paths to the receiver's latest active or idle
 * coding session in the claim's project, else they park; other claims to that coding session, else to the latest
 * chat or Cowork session there, else they park. Sessions are the receiver's own; claims without a project use every
 * session given. Destinations come in the order: coding session, chat, parked.
 */
export function defaultDestinations(claims: readonly Claim[], sessions: readonly Session[]): ClaimDestination[] {
  const live = sessions.filter((session) => session.state !== 'ended' && canReceive(session) && ready(session)).sort(recent);
  const inProject = (claim: Claim) => live.filter((session) => !claim.project || !session.project || session.project.id === claim.project);
  const {code, other} = sessionBound(claims);
  const by = new Map<Session | null, Claim[]>();
  const send = (claim: Claim, session: Session | null) => by.set(session, [...(by.get(session) ?? []), claim]);
  for (const claim of code) send(claim, inProject(claim).find(isCodingSession) ?? null);
  for (const claim of other) {
    const here = inProject(claim);
    send(claim, here.find(isCodingSession) ?? here.find((session) => !isCodingSession(session)) ?? null);
  }
  const rank = (session: Session | null) => (session === null ? 2 : isCodingSession(session) ? 0 : 1);
  return [...by.entries()].map(([session, held]) => ({session, claims: held})).sort((a, b) => rank(a.session) - rank(b.session));
}

/** "Claude chat", "claude.ai chat", "Cowork session": how the console names a chat or Cowork session in a sentence. */
export function chatName(session: Session): string {
  const words = `${session.agent.label ?? ''} ${session.host_detected ?? ''} ${session.host_kind}`.toLowerCase();
  if (words.includes('cowork')) return 'Cowork session';
  if (words.includes('claude.ai')) return 'claude.ai chat';
  return `${agentName(session)} chat`;
}

/** "Claude Code", "Codex", "Claude": the agent of a session. */
function agentName(session: Session): string {
  return session.agent.label ?? (session.host_kind === 'claude_code' ? 'Claude Code' : session.host_kind === 'codex' ? 'Codex' : session.host_kind === 'claude' ? 'Claude' : session.host_kind);
}

/** "Claude Code on lea-mbp", "Claude (connector)". */
export function sessionName(session: Session): string {
  const agent = agentName(session);
  if (session.device.kind === 'connector') return `${agent} (connector)`;
  if (session.device.kind === 'cloud') return `${agent} on the web (cloud)`;
  return `${agent} on ${session.device.name}`;
}
