import {absoluteTime, agentName, claimPattern, count, firstName, listOf, possessive, type Claim, type Member, type MemberMergePreview, type Session, type Team} from 'baton-ui';
import {chatName, defaultDestinations, isCodingSession, sessionBound} from '../../sessions/claim-destinations';

const ROLES: Record<Member['org_role'], string> = {admin: 'Admin', auditor: 'Auditor', member: 'Member'};

export function roleWord(member: Member): string {
  return ROLES[member.org_role];
}

/** "Payments (lead), Ledger" from the teams that list the member. */
export function teamsOf(member: Member, teams: readonly Team[]): string {
  const names = teams
    .filter((team) => !team.archived)
    .map((team) => ({team, entry: team.members?.find((one) => one.member.id === member.id)}))
    .filter((one) => one.entry)
    .map(({team, entry}) => (entry!.role === 'lead' ? `${team.name} (lead)` : team.name));
  return names.length ? names.join(', ') : 'no team';
}

/** The member's state in words; an erased member shows the pseudonym the server sends. */
export function stateWord(member: Member): string {
  if (member.kind === 'placeholder') return 'Placeholder from an import';
  switch (member.status) {
    case 'active':
      return 'Active';
    case 'deactivated':
      return 'Deactivated';
    case 'erased':
      return 'Erased';
    default:
      return 'Invited';
  }
}

/** "Acme has 6 members in 2 teams. 1 placeholder from the devkit import waits to be merged." */
export function membersAnswer(organization: string, members: readonly Member[], teams: readonly Team[]): string {
  const active = members.filter((member) => member.kind === 'person' && member.status === 'active').length;
  const placeholders = members.filter((member) => member.kind === 'placeholder' && member.status === 'active').length;
  const head = `${organization} has ${count(active, 'member')} in ${count(teams.filter((team) => !team.archived).length, 'team')}.`;
  if (!placeholders) return head;
  return `${head} ${count(placeholders, 'placeholder')} from the devkit import ${placeholders === 1 ? 'waits' : 'wait'} to be merged.`;
}

/** For a reader who is not an admin: "The Payments team has 3 members." */
export function teamAnswer(team: Team | undefined): string {
  if (!team) return 'You are in no team yet, so no members are listed.';
  return `The ${team.name} team has ${count(team.members?.length ?? 0, 'member')}.`;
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
      if (!other.length) lines.push(`${what} ${one ? 'is' : 'are'} parked for ${possessive(successor)} next coding session in ${facts.project}${until}.`);
      else if (!code.length) lines.push(`${what} ${one ? 'is' : 'are'} parked for ${possessive(successor)} next session in ${facts.project}, a chat or Cowork session included${until}.`);
      else {
        lines.push(
          `${listOf(code.map(claimPattern))} ${code.length === 1 ? 'is' : 'are'} parked for ${possessive(successor)} next coding session in ${facts.project}, and ${listOf(other.map(claimPattern))} for the next session there, a chat or Cowork session included${until}.`,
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
  if (counts.lessons) lines.push(`The ${count(counts.lessons, 'lesson')} keep waiting in Lessons to confirm; merging confirms none of them.`);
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

/** "from the devkit import, Dec 21" */
export function placeholderLine(member: Member, now: Date, zone: string): string {
  return member.created_at ? `from the devkit import, ${absoluteTime(new Date(member.created_at), now, zone)}` : 'from the devkit import';
}
