import {agentListName, agentName, chatName, isDirect, isDirectSession, claimPattern, count, defaultDestinations, firstName, isCodingSession, listOf, possessive, sessionBound, type Agent, type AgentRef, type Claim, type Member, type MemberMergePreview, type Session, type Team} from 'baton-ui';

const ROLES: Record<Member['org_role'], string> = {admin: 'Admin', auditor: 'Auditor', member: 'Member'};

/** The member's role in the organization; a placeholder and an erased member hold none. */
export function roleWord(member: Member): string {
  if (member.kind === 'placeholder') return 'Placeholder';
  if (member.status === 'erased') return 'None';
  return ROLES[member.org_role];
}

/** "Payments, lead; Ledger" from the teams that list the member, or "No team". */
/** The active teams a member is on, with whether they lead it, in the organization's team order. */
export function memberTeams(member: Member, teams: readonly Team[]): {readonly id: string; readonly name: string; readonly lead: boolean}[] {
  return teams
    .filter((team) => !team.archived)
    .map((team) => ({team, entry: team.members?.find((one) => one.member.id === member.id)}))
    .filter((one) => one.entry)
    .map(({team, entry}) => ({id: team.id, name: team.name, lead: entry!.role === 'lead'}));
}

export function teamsOf(member: Member, teams: readonly Team[]): string {
  const names = teams
    .filter((team) => !team.archived)
    .map((team) => ({team, entry: team.members?.find((one) => one.member.id === member.id)}))
    .filter((one) => one.entry)
    .map(({team, entry}) => (entry!.role === 'lead' ? `${team.name}, lead` : team.name));
  return names.length ? names.join('; ') : 'No team';
}

/** "8 people in Acme; 1 placeholder from the devkit import waits to be merged": active people, and for admins the placeholders. */
/**
 * "8 people in Acme": the people only. A placeholder from an import is a row of the list with its Merge action, never
 * the page's first line (D511): baton is general purpose and frames no screen around one import tool.
 */
export function membersContext(organization: string, members: readonly Member[]): string {
  const people = members.filter((member) => member.kind === 'person' && member.status === 'active').length;
  return `${count(people, 'person', 'people')} in ${organization}`;
}

/**
 * A member's People, her own teams' people read-only (console.md, People, Not an admin), named against the whole
 * organization so the shorter list is not mistaken for everyone: "4 of Acme’s 8 people: your team, Payments. Admins
 * see everyone."
 */
export function teamsContext(teams: readonly Pick<Team, 'name'>[], people: number, organization: string, everyone: number): string {
  if (!teams.length) return 'You are in no team yet';
  const yours = teams.length === 1 ? `your team, ${teams[0].name}` : `your teams, ${listOf(teams.map((team) => team.name))}`;
  return `${people} of ${possessive(organization)} ${count(everyone, 'person', 'people')}: ${yours}. Admins see everyone.`;
}

/** The agents that act for a person: how many, and how many of them run in the cloud. */
export interface AgentCount {
  readonly agents: number;
  readonly cloud: number;
}

/**
 * "2 devices, 2 agents", "1 cloud agent", "No device, no agent": the machines a person signed in and the agents that
 * work for them; a chat connector is not a device, and a device no agent ran on adds no agent (R46.9). `devices` is
 * null when baton could not list the devices; People leaves the cell empty for a person whose devices and agents
 * the reader may not see (D703).
 */
export function devicesAndAgents(devices: number | null, agents: AgentCount): string {
  const agentWords = agents.agents ? count(agents.agents, 'agent') : 'no agent';
  if (devices === null) return agents.agents ? agentWords : 'No agent';
  if (devices) return `${count(devices, 'device')}, ${agentWords}`;
  if (!agents.agents) return 'No device, no agent';
  return agents.agents === agents.cloud ? count(agents.agents, 'cloud agent') : agentWords;
}

/** A person's agents as People shows them: how many, their names for the tooltip, and how many work now. */
export interface MemberAgents {
  readonly count: AgentCount;
  readonly names: readonly string[];
  readonly working: number;
}

/**
 * A person's agents (R46.9, AC-435): from listAgents, else from the agents that ran their sessions; each named as My
 * agents names it, and working now while it has a live session, active or idle. Sessions are never counted, and the
 * person herself in the console or a terminal (host_kind direct) is never one of her agents (D726).
 */
export function memberAgents(memberId: string, agents: readonly Agent[] | null, sessions: readonly Session[]): MemberAgents {
  const own = new Map<string, {agent: Pick<AgentRef, 'host_kind' | 'label' | 'device'>; device: Session['device'] | null}>();
  if (agents) {
    for (const agent of agents) if (agent.member?.id === memberId && !isDirect(agent)) own.set(agent.id, {agent, device: sessions.find((one) => one.agent?.id === agent.id)?.device ?? null});
  } else {
    for (const session of sessions) if (session.member?.id === memberId && session.agent && !isDirectSession(session) && !own.has(session.agent.id)) own.set(session.agent.id, {agent: session.agent, device: session.device});
  }
  const entries = [...own.entries()];
  const cloud = entries.filter(([, one]) => (one.agent.device ?? one.device)?.kind === 'cloud').length;
  const working = entries.filter(([id]) => sessions.some((session) => session.agent?.id === id && (session.state === 'active' || session.state === 'idle'))).length;
  const names = entries.map(([, one]) => agentListName(one.agent, one.device)).sort((a, b) => a.localeCompare(b));
  return {count: {agents: entries.length, cloud}, names, working};
}

/** Working now: "2 agents", or "none" (People, R46.9). */
export function workingWords(working: number): string {
  return working ? count(working, 'agent') : 'none';
}

export interface RemoveFacts {
  readonly member: Member;
  readonly successor: Member | null;
  readonly liveSessions: number;
  readonly devices: number;
  readonly tokens: number;
  readonly claims: readonly Claim[];
  readonly openItems: number;
  /** The successor's live sessions, which receive the claims by the rule of an accept that names no session. */
  readonly successorSessions: readonly Session[];
  /** "18:42": when parked claims lapse, from the policy's maximum hold. */
  readonly parkedUntil: string | null;
  readonly project: string;
  /** The titles of the work items the member holds the lock on: they go to the successor too. */
  readonly lockedItems?: readonly string[];
  /** The member has a pending handoff to the successor, which the removal accepts. */
  readonly handoffToSuccessor?: boolean;
}

/** The consequences of removing a member, for the dialog (UC-22, AC-64, F5, D93). Names only, never a pronoun. */
export function removeLines(facts: RemoveFacts): string[] {
  const name = firstName(facts.member.display_name);
  const successor = facts.successor?.display_name ?? 'the successor';
  const lines: string[] = [];
  const devices = `${possessive(name)} ${count(facts.devices, 'device')} and ${count(facts.tokens, 'token')} stop working within 5 seconds`;
  lines.push(facts.liveSessions ? `${count(facts.liveSessions, 'live session')} ${facts.liveSessions === 1 ? 'ends' : 'end'} now, and ${devices}.` : `No session of ${name} runs now; ${devices}.`);
  const held = facts.claims.filter((claim) => claim.state === 'granted');
  const destinations = defaultDestinations(held, facts.successorSessions);
  const locks = facts.lockedItems ?? [];
  const handoff = facts.handoffToSuccessor ? ` ${possessive(name)} pending handoff to ${successor} is accepted with them.` : '';
  if (!destinations.length) lines.push(locks.length ? `The lock on ${listOf(locks)} moves to ${successor}.${handoff}` : `${name} holds no claims.`);
  const until = facts.parkedUntil ? `, until ${facts.parkedUntil}` : '';
  const firstLine = lines.length;
  for (const {session, claims} of destinations) {
    const one = claims.length === 1;
    const what = one ? `${possessive(name)} claim on ${claimPattern(claims[0])}` : destinations.length === 1 ? `${possessive(name)} ${count(claims.length, 'claim')}` : `${possessive(name)} claims on ${listOf(claims.map(claimPattern))}`;
    if (session && isCodingSession(session)) {
      lines.push(`${what} ${one ? 'moves' : 'move'} to ${possessive(successor)} ${agentName(session.agent)} session on ${session.device.name} with ${one ? 'a new token' : 'new tokens'}.`);
    } else if (session) {
      lines.push(`${what} ${one ? 'moves' : 'move'} to ${possessive(successor)} ${chatName(session)} with ${one ? 'a new token' : 'new tokens'}.`);
    } else {
      const {code, other} = sessionBound(claims);
      if (!other.length) lines.push(`${what} ${one ? 'is' : 'are'} parked for ${possessive(successor)} next Claude Code or Codex session in ${facts.project}${until}.`);
      else if (!code.length) lines.push(`${what} ${one ? 'is' : 'are'} parked for ${possessive(successor)} next session in ${facts.project}, a chat or Cowork session included${until}.`);
      else {
        lines.push(
          `${listOf(code.map(claimPattern))} ${code.length === 1 ? 'is' : 'are'} parked for ${possessive(successor)} next Claude Code or Codex session in ${facts.project}, and ${listOf(other.map(claimPattern))} for the next session there, a chat or Cowork session included${until}.`,
        );
      }
    }
  }
  if (destinations.length && (locks.length || handoff)) {
    // The design's line: "… with new tokens, and so does the lock on Refunds API. Her pending handoff … is accepted with them."
    const line = lines[firstLine];
    lines[firstLine] = `${line.slice(0, -1)}${locks.length ? `, and so does the lock on ${listOf(locks)}` : ''}.${handoff}`;
  }
  if (facts.openItems) lines.push(`${count(facts.openItems, 'open item')} assigned to ${name} ${facts.openItems === 1 ? 'is' : 'are'} assigned to ${successor}.`);
  lines.push(`${possessive(name)} waiting requests and team assignments are removed.`);
  lines.push(`${possessive(name)} records stay, under the same name. Erasing the personal data is a separate data request.`);
  return lines;
}

/** The merge dialog's lines from the preview (R16.12, R32.3). */
export function mergeLines(preview: MemberMergePreview): string[] {
  const counts = preview.counts;
  const into = preview.into.display_name;
  const parts = [
    counts.imported_records ? count(counts.imported_records, 'imported record') : null,
    counts.items ? count(counts.items, 'item') : null,
    counts.plans ? count(counts.plans, 'plan') : null,
    counts.lessons ? count(counts.lessons, 'lesson') : null,
    counts.comments ? count(counts.comments, 'comment') : null,
  ].filter((part): part is string => !!part);
  const lines = [parts.length ? `${listOf(parts)} are attributed to ${into} from now on.` : `Nothing is attributed to ${preview.placeholder.display_name} yet; the merge only removes the placeholder.`];
  // Only the lessons no person confirmed before the merge wait in Lessons to confirm (AC-198).
  const waiting = counts.lessons_unconfirmed ?? 0;
  if (waiting) lines.push(`${count(waiting, 'lesson')} still ${waiting === 1 ? 'waits' : 'wait'} for confirmation in Lessons to confirm; merging confirms none of them.`);
  lines.push(`${preview.placeholder.display_name} leaves this list. The journal keeps the import as it was and adds the merge, with you and your reason.`);
  lines.push('This cannot be undone.');
  return lines;
}

/** The merge toast: "Merged. Ana Ruiz is now named on 1,204 imported records, 312 items and 2,400 lessons." */
export function mergeToast(preview: MemberMergePreview): string {
  const counts = preview.counts;
  const parts = [
    counts.imported_records ? count(counts.imported_records, 'imported record') : null,
    counts.items ? count(counts.items, 'item') : null,
    counts.lessons ? count(counts.lessons, 'lesson') : null,
  ].filter((part): part is string => !!part);
  return parts.length ? `Merged. ${preview.into.display_name} is now named on ${listOf(parts)}.` : `Merged into ${preview.into.display_name}.`;
}

/** "From the devkit import, Dec 21": the day of the import, even when it is today. */
export function placeholderLine(member: Member, zone: string): string {
  if (!member.created_at) return 'From the devkit import';
  const day = new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: zone}).format(new Date(member.created_at));
  return `From the devkit import, ${day}`;
}
