import {claimInSentence, count, firstName, ordinal, possessive, teamName, type Claim, type Handoff} from 'baton-ui';

/** "Ben Okafor, 1st waiting, gets src/api/users.py." from the first waiter's own request (C11). */
export function waiterGetsWhenEnded(queue: readonly Claim[]): string | null {
  const first = queue[0];
  if (!first) return null;
  return `${first.holder.member?.display_name ?? 'The first waiter'}, ${ordinal(first.queue_position ?? 1)} waiting, gets ${claimInSentence(first)}.`;
}

/** Who receives a handoff, as the reader reads it: "you", "Lea Park", "the Payments team". */
export function receiverName(handoff: Handoff, readerId: string | null): string {
  const receiver = handoff.receiver;
  if (receiver.member) return receiver.member.id === readerId ? 'you' : receiver.member.display_name;
  if (receiver.team) return `the ${teamName(receiver.team.name)}`;
  return 'its receiver';
}

/**
 * The line for claims that stay in a pending handoff when their session ends (R35.5): "Its 2 claims stay in Ana’s
 * handoff to you: they no longer depend on Ana’s session. If nobody accepts by 02:00, they are released and Ben
 * Okafor, 1st waiting, gets src/api/users.py."
 */
export function carriedLine(claims: readonly Claim[], handoff: Handoff, readerId: string | null, expires: string, waiter: string | null): string {
  const sender = handoff.sender.member?.display_name ?? 'the sender';
  const first = firstName(sender);
  const many = claims.length !== 1;
  const subject = claims.length === 1 ? `Its claim on ${claimInSentence(claims[0])}` : `Its ${count(claims.length, 'claim')}`;
  const after = waiter ? `${many ? 'they are' : 'it is'} released and ${waiter.replace(/\.$/, '')}.` : `${many ? 'they are' : 'it is'} released.`;
  return `${subject} ${many ? 'stay' : 'stays'} in ${possessive(first)} handoff to ${receiverName(handoff, readerId)}: ${many ? 'they no longer depend' : 'it no longer depends'} on ${possessive(first)} session. If nobody accepts by ${expires}, ${after}`;
}

/** "Ben Okafor holds src/api/users.py now." for the toast after the end, or null with nobody waiting. */
export function holdsNow(queue: readonly Claim[]): string | null {
  const first = queue[0];
  if (!first) return null;
  return `${first.holder.member?.display_name ?? 'The first waiter'} holds ${claimInSentence(first)} now.`;
}
