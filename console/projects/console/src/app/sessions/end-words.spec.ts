import type {Claim, Handoff} from 'baton-ui';
import {ana, ben, claim, holder, lea} from 'baton-ui/testing';
import {carriedLine, holdsNow, receiverName, waiterGetsWhenEnded} from './end-words';

const handoff = {
  id: 'hof_1',
  sender: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T09:00:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: lea},
  state: 'proposed',
  claims: [],
  items: [],
  runs: [],
  context: {},
  evidence: [],
  expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_000},
  created_at: '2026-12-21T09:00:00Z',
  version: 1,
} as Handoff;

describe('end session words', () => {
  const waiter = claim({id: 'clm_w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});

  it('names what the first waiter asked for, never the ended claim', () => {
    expect(waiterGetsWhenEnded([waiter])).toBe('Ben Okafor, 1st waiting, gets src/api/users.py.');
    expect(waiterGetsWhenEnded([])).toBeNull();
  });

  it('says the receiver as the reader reads it', () => {
    expect(receiverName(handoff, 'mem_lea')).toBe('you');
    expect(receiverName(handoff, 'mem_ben')).toBe('Lea Park');
  });

  it('says carried claims stay in the handoff, and what happens if nobody accepts', () => {
    const claims = [claim({id: 'a'}), claim({id: 'b'})];
    expect(carriedLine(claims, handoff, 'mem_lea', '02:00', waiterGetsWhenEnded([waiter]))).toBe(
      'Its 2 claims stay in Ana’s handoff to you: they no longer depend on Ana’s session. If nobody accepts by 02:00, they are released and Ben Okafor, 1st waiting, gets src/api/users.py.',
    );
    expect(carriedLine([claim()], handoff, 'mem_ben', '02:00', null)).toBe(
      'Its claim on src/api/** stays in Ana’s handoff to Lea Park: it no longer depends on Ana’s session. If nobody accepts by 02:00, it is released.',
    );
  });

  it('names a section, then its document, in every line about the session’s end', () => {
    const resource: Claim['resource'] = {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}, branches: '**'};
    const section = claim({id: 'clm_fees', enforcement: 'advisory', resource});
    const waits = claim({id: 'clm_w_fees', state: 'waiting', queue_position: 1, holder: holder(ben), resource});
    expect(waiterGetsWhenEnded([waits])).toBe('Ben Okafor, 1st waiting, gets 3 Fees by country in EU fee report.docx.');
    expect(holdsNow([waits])).toBe('Ben Okafor holds 3 Fees by country in EU fee report.docx now.');
    expect(carriedLine([section], handoff, 'mem_ben', '02:00', null)).toBe(
      'Its claim on 3 Fees by country in EU fee report.docx stays in Ana’s handoff to Lea Park: it no longer depends on Ana’s session. If nobody accepts by 02:00, it is released.',
    );
  });
});
