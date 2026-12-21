import type {Me, WhoReport} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import {boardAnswer, boardChange, changeSummary, conflictRow, groupByPerson, liveRows, needsStrip, sharedHolders, type NeedsInput} from './board-model';

const anaSession = session({id: 'ses_ana', member: ana});
const anaCodex = session({id: 'ses_ana2', member: ana, started_at: '2026-12-21T09:02:00Z', state: 'idle', claims_held: 0});
const benSession = session({id: 'ses_ben', member: ben, device: {id: 'dev_2', name: 'ben-xps', kind: 'local'}});
const leaSession = session({id: 'ses_lea', member: lea, state: 'stale'});
const anaHolds = claim({id: 'clm_ana', holder: holder(ana, {session: {id: 'ses_ana', host_kind: 'claude_code', started_at: '2026-12-21T08:58:00Z', state: 'active'}})});
const benWaits = claim({id: 'clm_ben', state: 'waiting', queue_position: 1, queue_length: 0, lease_end: null, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});

const report: WhoReport = {
  generated_at: '2026-12-21T09:42:05Z',
  sessions: [
    {session: benSession, step: 'Waiting for src/api/users.py', claims: [benWaits]},
    {session: anaSession, step: 'Write tests (step 3 of 5)', claims: [anaHolds]},
    {session: anaCodex, step: null, claims: []},
    {session: leaSession, step: null, claims: []},
    {session: session({id: 'ses_old', state: 'ended'}), step: null, claims: []},
  ],
};
const me = (memberId: string) => ({member: {id: memberId}}) as unknown as Me;

describe('board model', () => {
  const rows = liveRows(report);
  const people = groupByPerson(rows, 'mem_lea', () => 'Payments');
  const blockers = new Map([['clm_ben', [anaHolds]]]);

  it('lists live sessions only, one group per person', () => {
    expect(rows.map((row) => row.session.id)).toEqual(['ses_ben', 'ses_ana', 'ses_ana2', 'ses_lea']);
    expect(people.map((person) => [person.name, person.rows.map((row) => row.session.id)])).toEqual([
      ['Ana Ruiz', ['ses_ana', 'ses_ana2']],
      ['Ben Okafor', ['ses_ben']],
      ['Lea Park', ['ses_lea']],
    ]);
  });

  it('puts people in someone’s way first, then sorts by name, never by activity', () => {
    expect(people.map((person) => person.inTheWay)).toEqual([true, true, false]);
  });

  it('tallies sessions and claims, and says waiting', () => {
    expect(people.map((person) => person.tally)).toEqual(['2 sessions · 1 claim', '1 session · waiting', '1 session · no claims']);
    expect(people[2].isReader).toBe(true);
  });

  it('answers with the counts listed, then the conflict that involves the reader', () => {
    const answer = boardAnswer({rows, people, blockers, reader: me('mem_ben'), scope: 'Payments', filtered: false});
    expect(answer).toBe('3 people and 4 agent sessions work in Payments. Your agent waits for src/api/users.py, which Ana Ruiz holds.');
  });

  it('names a waiter behind a stale holder before any other waiter', () => {
    const staleHolder = claim({id: 'clm_stale', holder: holder(ana, {session: {id: 'ses_x', host_kind: 'codex', started_at: '2026-12-21T08:00:00Z', state: 'stale'}})});
    const answer = boardAnswer({rows, people, blockers: new Map([['clm_ben', [staleHolder]]]), reader: me('mem_lea'), scope: 'Payments', filtered: false});
    expect(answer).toBe('3 people and 4 agent sessions work in Payments. Ben Okafor waits for src/api/users.py behind a stale session.');
  });

  it('names any waiter, then a stale session, then says nothing is in the way', () => {
    expect(boardAnswer({rows, people, blockers, reader: me('mem_lea'), scope: 'Payments', filtered: false})).toBe(
      '3 people and 4 agent sessions work in Payments. Ben Okafor’s agent waits for src/api/users.py, which Ana Ruiz holds.',
    );
    const calm = rows.filter((row) => row.session.id !== 'ses_ben');
    const calmPeople = groupByPerson(calm, null, () => null);
    expect(boardAnswer({rows: calm, people: calmPeople, blockers, reader: null, scope: 'Payments', filtered: false})).toBe(
      '2 people and 3 agent sessions work in Payments. Lea Park’s session on ana-mbp went stale.',
    );
    const quiet = calm.filter((row) => row.session.state !== 'stale');
    expect(boardAnswer({rows: quiet, people: groupByPerson(quiet, null, () => null), blockers, reader: null, scope: 'Payments', filtered: false})).toBe(
      '1 person and 2 agent sessions work in Payments. Nothing is in anyone’s way.',
    );
  });

  it('speaks of the filtered set, and of an empty board', () => {
    const ana = rows.filter((row) => row.session.member?.id === 'mem_ana');
    expect(boardAnswer({rows: ana, people: groupByPerson(ana, null, () => null), blockers, reader: null, scope: 'Payments', filtered: true})).toBe(
      '1 person and 2 sessions match: Ana Ruiz in Payments.',
    );
    expect(boardAnswer({rows: [], people: [], blockers, reader: null, scope: 'Payments', filtered: true})).toBe('No sessions match these filters.');
    expect(boardAnswer({rows: [], people: [], blockers, reader: null, scope: 'Payments', filtered: false})).toBe('No one is working in Payments right now.');
  });

  it('lists a person with no live session when claims are parked for them', () => {
    const parked = claim({id: 'clm_p', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null}), queue_length: 0});
    const withParked = groupByPerson(rows, null, () => 'Payments', [parked, claim({id: 'clm_p2', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null})})], 'Payments');
    const ida = withParked.find((person) => person.name === 'Ida Novak')!;
    expect(ida.rows).toEqual([]);
    expect(ida.parked.map((one) => one.id)).toEqual(['clm_p', 'clm_p2']);
    expect(ida.tally).toBe('No live session · 2 claims parked for their next session in Payments');
  });

  it('puts the reader’s own conflict first in the answer and in Needs you', () => {
    const conflict = {whose: 'Your Claude Code session on lea-mbp', asked: 'src/ledger/0043_export_cursor.sql', holder: 'Ben Okafor', heldAs: 'src/**/*.sql', until: '11:10'};
    expect(boardAnswer({rows, people, blockers, reader: me('mem_lea'), scope: 'Payments', filtered: false, readerConflict: conflict})).toBe(
      '3 people and 4 agent sessions work in Payments. Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql, which Ben Okafor holds.',
    );
    expect(conflictRow(conflict)).toBe('Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor holds it, as part of src/**/*.sql, until 11:10.');
    expect(conflictRow({...conflict, heldAs: conflict.asked, until: null})).toBe('Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor holds it.');
  });

  it('orders Needs you: conflicts, handoffs, then what is due first, three rows and a line for the rest', () => {
    const item = (id: string, kind: NeedsInput['kind'], due: string | null, short = id): NeedsInput => ({id, kind, text: id, action: 'Open', link: ['/inbox', id], due, createdAt: '2026-12-21T09:00:00Z', short});
    const strip = needsStrip(
      [item('decision', 'decision', null, 'Ben Okafor’s decision'), item('request', 'request', '2026-12-21T11:00:00Z'), item('handoff', 'handoff', '2026-12-22T01:00:00Z'), item('conflict', 'contention', null)],
      [{id: 'approval', short: 'an approval'}, {id: 'decision', short: 'Ben Okafor’s decision'}, {id: 'handoff', short: 'Ana Ruiz’s handoff'}, {id: 'request', short: 'Cara Lind’s request'}],
    );
    expect(strip.rows.map((row) => row.id)).toEqual(['conflict', 'handoff', 'request']);
    // Every waiting item not shown is counted, the strip's own order first, so it agrees with the inbox count.
    expect(strip.more).toBe('2 more wait in your inbox. The first is Ben Okafor’s decision.');
    expect(needsStrip([item('a', 'handoff', null)], [{id: 'a', short: 'x'}]).more).toBeNull();
  });

  it('counts the holders of a shared claim', () => {
    const shared = (id: string) => claim({id, mode: 'shared', resource_key: 'path:docs/architecture.md'});
    const counts = sharedHolders([{session: anaSession, step: null, claims: [shared('a'), shared('b')]}, {session: benSession, step: null, claims: [shared('c')]}]);
    expect(counts.get('path:docs/architecture.md')).toBe(3);
  });

  it('summarizes what changed for the live region', () => {
    const after = rows
      .filter((row) => row.session.id !== 'ses_ana2')
      .map((row) => (row.session.id === 'ses_ben' ? {...row, session: {...row.session, state: 'stale' as const}, claims: []} : row));
    const change = boardChange(rows, after);
    expect(change).toEqual({claims: 1, stale: 1, ended: ['Ana Ruiz’s session ended.']});
    expect(changeSummary(change)).toBe('Board updated: 1 claim changed, 1 session went stale, 1 session ended.');
    expect(changeSummary(boardChange(rows, rows))).toBeNull();
  });
});
