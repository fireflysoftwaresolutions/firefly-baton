import {claimInSentence, firstName, ordinal, possessive, type Claim} from 'baton-ui';

/** "Ben Okafor, 1st waiting, gets src/api/users.py." for the first waiter, from the waiter's own request (C11). */
export function waiterGets(queue: readonly Claim[]): string | null {
  const first = queue[0];
  if (!first) return null;
  const name = first.holder.member?.display_name ?? 'The first waiter';
  return `${name}, ${ordinal(first.queue_position ?? 1)} of ${queue.length} waiting, gets ${claimInSentence(first)} right away.`;
}

/** "Ben Okafor holds src/api/users.py now." for toasts after a release or a break, or null with nobody waiting. */
export function waiterHoldsNow(queue: readonly Claim[]): string | null {
  const first = queue[0];
  if (!first) return null;
  return `${first.holder.member?.display_name ?? 'The first waiter'} holds ${claimInSentence(first)} now.`;
}

/** "Ana", or "Ana Ruiz’s" as the holder's possessive. */
export function holderFirst(claim: Claim): string {
  return firstName(claim.holder.member?.display_name ?? 'The holder');
}

export function holderPossessive(claim: Claim): string {
  return possessive(claim.holder.member?.display_name ?? 'Someone');
}

/** How a claim ended, in words: "released by Ana Ruiz", "its lease ran out". */
export function endedHow(claim: Claim): string {
  const holder = claim.holder.member?.display_name ?? 'its holder';
  switch (claim.state) {
    case 'released':
      return `released by ${holder}`;
    case 'expired':
      return 'its lease ran out';
    case 'broken':
      return 'it was broken';
    case 'transferred':
      return 'it was handed over';
    case 'denied':
      return 'it was refused';
    default:
      return claim.ended_reason ?? 'it ended';
  }
}
