import type {Device, WhoReport} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import {
  boardChange,
  boardContext,
  changeSummary,
  claimOrder,
  groupByPerson,
  lastSeen,
  liveRows,
  needsStrip,
  personMeta,
  readerHasAgent,
  sessionDoing,
  sessionPlace,
  sharedHolders,
  type NeedsInput,
} from './board-model';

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

describe('board model', () => {
  const rows = liveRows(report);
  const people = groupByPerson(rows, 'mem_lea', () => 'Payments');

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

  it('says what the board counts in one line, now, filtered, empty and in the past', () => {
    expect(boardContext({rows, people, scope: 'EU fee launch', filtered: false})).toBe('3 people and 4 agent sessions in EU fee launch');
    expect(boardContext({rows, people, scope: 'EU fee launch', filtered: false, past: 'Dec 20, 17:00'})).toBe('At Dec 20, 17:00: 3 people and 4 agent sessions in EU fee launch');
    const anaRows = rows.filter((row) => row.session.member?.id === 'mem_ana');
    expect(boardContext({rows: anaRows, people: groupByPerson(anaRows, null, () => null), scope: 'Payments', filtered: true})).toBe('1 person and 2 agent sessions match the filters in Payments');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: true})).toBe('No sessions match these filters');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: false})).toBe('No one is working in Payments right now');
    expect(boardContext({rows: [], people: [], scope: 'Payments', filtered: false, past: 'Dec 20, 17:00'})).toBe('At Dec 20, 17:00, no one was working in Payments');
  });

  it('lists a person with no live session when claims are parked for them', () => {
    const parked = claim({id: 'clm_p', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null}), queue_length: 0});
    const withParked = groupByPerson(rows, null, () => 'Payments', [parked, claim({id: 'clm_p2', lease_class: 'parked', holder: holder({id: 'mem_ida', display_name: 'Ida Novak'}, {session: null})})], 'Payments');
    const ida = withParked.find((person) => person.name === 'Ida Novak')!;
    expect(ida.rows).toEqual([]);
    expect(ida.parked.map((one) => one.id)).toEqual(['clm_p', 'clm_p2']);
    expect(ida.tally).toBe('No live session · 2 claims parked for their next session in Payments');
  });

  it('orders Needs you as the inbox lists its asks: the board’s project first, then the reader’s conflict, three cards and a count of the rest', () => {
    const item = (id: string, kind: NeedsInput['kind'], due: string | null, project = 'prj_payments'): NeedsInput => ({
      id,
      kind,
      title: id,
      meta: '',
      icon: 'hourglass',
      action: 'Open',
      link: ['/inbox', id],
      due,
      createdAt: '2026-12-21T09:00:00Z',
      short: id,
      project,
    });
    // The inbox's order, newest first: the console keeps it and sorts nothing by kind or due time (D217).
    const items = [item('decision', 'decision', null), item('take', 'take', '2026-12-22T10:12:00Z'), item('request', 'request', '2026-12-21T11:00:00Z'), item('handoff', 'handoff', '2026-12-22T01:00:00Z'), item('conflict', 'contention', null)];
    const waiting = ['decision', 'take', 'request', 'handoff', 'question'].map((id) => ({id, short: id}));
    const strip = needsStrip(items, waiting);
    expect(strip.rows.map((row) => row.id)).toEqual(['conflict', 'decision', 'take']);
    // Every waiting item not shown is counted, so it agrees with the inbox count; the conflict is a card, not an inbox ask.
    expect(strip.more).toBe('3 more in your inbox');
    const scoped = needsStrip([...items, item('fees', 'question', null, 'prj_eu_fee_launch')], waiting, 'prj_eu_fee_launch');
    expect(scoped.rows.map((row) => row.id)).toEqual(['fees', 'conflict', 'decision']);
    expect(needsStrip([item('a', 'handoff', null)], [{id: 'a', short: 'x'}]).more).toBeNull();
  });

  it('says the reader has an agent while a session of theirs is live, or a device or connector of theirs is active', () => {
    const device = (overrides: Partial<Device>) => ({id: 'dev_1', kind: 'connector', status: 'active', member: lea, ...overrides}) as Device;
    const mine = session({id: 'ses_mine', member: lea});
    expect(readerHasAgent('mem_lea', {sessions: [], devices: []})).toBe(false);
    expect(readerHasAgent('mem_lea', {sessions: [mine], devices: []})).toBe(true);
    // Someone else's session or device, an ended session and a revoked or lost device act for nobody here.
    expect(readerHasAgent('mem_lea', {sessions: [session({id: 'ses_ben', member: ben}), session({id: 'ses_old', member: lea, state: 'ended'})], devices: [device({status: 'revoked'}), device({status: 'lost'}), device({member: ben})]})).toBe(false);
    expect(readerHasAgent('mem_lea', {sessions: [], devices: [device({kind: 'local'})]})).toBe(true);
    expect(readerHasAgent('mem_lea', {sessions: [], devices: [device({})]})).toBe(true);
  });

  it('names where a session works by its source and part, and a coding session by its repository and branch', () => {
    const inOrders = session({id: 'ses_o', place: {source: {id: 'src_o', kind: 'dataset', name: 'acme-analytics'}, part: {kind: 'dataset', label: 'sales.orders'}}});
    expect(sessionPlace(inOrders)).toEqual({icon: 'database', parts: [{text: 'acme-analytics', key: true}, {text: 'sales.orders', key: true}]});
    const inReport = session({id: 'ses_r', place: {source: {id: 'src_p', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}}});
    expect(sessionPlace(inReport)?.parts).toEqual([{text: 'Pricing', key: false}, {text: 'EU fee report.docx', key: false}]);
    expect(sessionPlace(session({id: 'ses_c', branch: 'feat/refunds', project: {id: 'prj', key: 'acme/payments'}}))).toEqual({
      icon: 'folder-git-2',
      parts: [{text: 'acme/payments', key: true}, {text: 'feat/refunds', key: true}],
    });
    expect(sessionPlace(session({id: 'ses_n', branch: null, place: null}))).toBeNull();
  });

  it('says what a session does: its activity, how long it is idle, when a stale one lapses, and the past without countdowns', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    const active = {session: session({id: 'a', state: 'active', current_activity: {id: 'act', session: 'a', item: 'T-1', title: 'Recompute EU volumes on v13', state: 'running', started_at: '2026-12-21T09:00:00Z'}}), step: null, claims: []};
    expect(sessionDoing(active, now, clock)).toEqual({text: 'Recompute EU volumes on v13', tone: 'plain'});
    const idle = {session: session({id: 'i', state: 'idle', last_seen_at: '2026-12-21T09:24:05Z'}), step: null, claims: []};
    expect(sessionDoing(idle, now, clock)).toEqual({text: 'No activity for 18 min, holds nothing', tone: 'quiet'});
    const staleHold = claim({id: 'c', lease_end: {at: '2026-12-21T09:43:05Z', seconds_remaining: 60}});
    const stale = {session: session({id: 's', state: 'stale', last_seen_at: '2026-12-21T09:33:05Z'}), step: null, claims: [staleHold]};
    expect(sessionDoing(stale, now, clock)).toEqual({text: 'No heartbeat for 9 min; its claim lapses at 09:43', tone: 'warn'});
    expect(sessionDoing(stale, now, clock, 'Dec 20, 17:00')).toEqual({text: 'Stale at Dec 20, 17:00', tone: 'warn'});
  });

  it('shows when a session was last seen: relative while active, the time once it went quiet', () => {
    const now = new Date('2026-12-21T09:42:05Z');
    const clock = (at: Date) => at.toISOString().slice(11, 16);
    expect(lastSeen(session({id: 'a', state: 'active', last_seen_at: '2026-12-21T09:42:01Z'}), now, clock)).toBe('now');
    expect(lastSeen(session({id: 'b', state: 'active', last_seen_at: '2026-12-21T09:41:00Z'}), now, clock)).toBe('1 min');
    expect(lastSeen(session({id: 'c', state: 'idle', last_seen_at: '2026-12-21T09:24:05Z'}), now, clock)).toBe('09:24');
  });

  it('writes a person’s card meta from their team and what they do, and orders a row’s claims', () => {
    expect(personMeta({name: 'Payments', lead: false}, ['data', 'software'])).toBe('Payments team, data analysis');
    expect(personMeta({name: 'Payments', lead: true}, ['writing'])).toBe('Payments lead, writing');
    expect(personMeta(null, [])).toBeNull();
    const waiting = claim({id: 'w', state: 'waiting'});
    const intent = claim({id: 'i', mode: 'intent'});
    const held = claim({id: 'h'});
    expect(claimOrder([waiting, intent, held]).map((one) => one.id)).toEqual(['h', 'i', 'w']);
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
