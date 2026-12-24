import type {DeviceRef, PersonConfirmationView} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, type Person} from '../world.ts';

/** A person confirmation with the member whose device asked for it; only that member reads it (ADR 0047). */
export interface Confirmation {
  readonly member: Person;
  view: PersonConfirmationView;
}

const device = (person: 'lea' | 'ana'): DeviceRef => ({id: `dev_${person}_mbp`, name: `${person}-mbp`, kind: 'local', platform: 'macos'});

// Ids in the contract's alphabet (no i, l, o or u), told apart by their last two letters.
export const PENDING = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0da';
export const CAPACITY = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0db';
export const EXPIRED = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0dc';
export const USED = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0dd';
export const DECLINED = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0de';
export const APPROVED = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0df';
export const ANAS = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0dg';
export const VERDICT = 'pcf_01jfc4m8k2p6r0t4v8x2z6b0dh';

/**
 * What the device CLI asked its people to confirm, in baton's own words: Lea's terminal asks to apply the EU fee launch
 * plan's distribution and to set her capacity; Ana's asks to close a milestone. Others ran out, were used, declined
 * or approved. The fixture's clock stands at NOW (10:42 in Madrid); each request lives 5 minutes.
 */
export function confirmations(): Map<string, Confirmation> {
  const asked = (member: 'lea' | 'ana', id: string, minutesAgo: number, extra: Pick<PersonConfirmationView, 'operation' | 'summary'> & Partial<PersonConfirmationView>): [string, Confirmation] => [
    id,
    {
      member,
      view: {
        id,
        state: 'pending',
        device: device(member),
        created_at: at(-minutesAgo),
        expires_at: at(5 - minutesAgo),
        decided_at: null,
        ...extra,
      },
    },
  ];
  return new Map([
    asked('lea', PENDING, 1, {
      operation: 'applyDistribution',
      summary: 'Apply the distribution of EU fee launch plan to 2 steps: Ana Ruiz becomes responsible for Draft the DE fee section, and Ben Okafor for Check the fee volumes table',
    }),
    asked('lea', CAPACITY, 0.5, {operation: 'setMemberWork', summary: 'Set your capacity to 6 open items, and your skills to writing, review and research'}),
    asked('lea', EXPIRED, 12, {operation: 'transitionMilestone', summary: 'Close the milestone Pricing proposal of EU fee launch', state: 'expired'}),
    asked('lea', USED, 4, {operation: 'updateProject', summary: 'Rename the project Fee pricing study to EU fee pricing study', state: 'used', decided_at: at(-3.5)}),
    asked('lea', DECLINED, 3, {operation: 'removeAwayPeriod', summary: 'Remove your away period from Jan 2 to Jan 6', state: 'declined', decided_at: at(-2.5)}),
    asked('lea', APPROVED, 2, {operation: 'addAwayPeriod', summary: 'Add an away period for you from Jan 12 to Jan 16', state: 'approved', decided_at: at(-0.5)}),
    asked('ana', ANAS, 1, {operation: 'transitionMilestone', summary: 'Close the milestone Pricing proposal of EU fee launch'}),
    // A verdict a device asks its person for (M1824): Lea's terminal asks to reject a result as her.
    asked('lea', VERDICT, 0.5, {operation: 'rejectResult', summary: 'Reject the result DE fee table of EU fee launch, with your reason “The 2024 source is out of date”'}),
  ]);
}
