import type {MemberRef, SessionLogLine, StandupReport, StandupTitle} from 'baton-ui';
import {
  dayLabel,
  dayName,
  dayOf,
  defaultDay,
  filteredOutLine,
  moreLabel,
  previousWeekday,
  standupCards,
  standupContext,
  standupWindow,
  startOfDay,
  type Naming,
  type StandupCard,
} from './standup-model';

const ana: MemberRef = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben: MemberRef = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const cara: MemberRef = {id: 'mbr_cara', display_name: 'Cara Lind'};
const lea: MemberRef = {id: 'mbr_lea', display_name: 'Lea Park'};

type Entry = StandupReport['entries'][number];
const entry = (member: MemberRef | null, extra: Partial<Entry> = {}): Entry => ({
  member,
  project: 'prj_eu',
  closed: [],
  started: [],
  blocked: [],
  results: [],
  handoffs: [],
  session_lines: [],
  ...extra,
});
const report = (entries: Entry[], titles: Record<string, StandupTitle> | undefined = {}): StandupReport => ({since: '2026-12-18T00:00:00+01:00', time_zone: 'Europe/Madrid', entries, titles});
const item = (title: string, type = 'research', state: StandupTitle['item_state'] = 'done'): StandupTitle => ({kind: 'item', title, item_type: type, item_state: state});
const types = new Map([
  ['research', 'Research'],
  ['document', 'Writing'],
  ['feature', 'Feature'],
]);
const naming = (extra: Partial<Naming> = {}): Naming => ({reader: lea.id, zone: 'Europe/Madrid', typeName: (key) => types.get(key) ?? null, projectName: null, history: ['/projects', 'acme', 'eu-fee-launch', 'history'], ...extra});
const line = (member: MemberRef, text: string, extra: Partial<SessionLogLine> = {}): SessionLogLine => ({
  id: `sll_${member.id}`,
  project: 'prj_eu',
  attribution: {member, agent: {id: 'agt', host_kind: 'mcp:claude-ai'}, device: {name: 'claude.ai', kind: 'connector'}, session: null, trust: 'mcp_connector', at: '2026-12-18T16:05:00Z'},
  outcome: {text, author: member},
  commits: [],
  at: '2026-12-18T16:05:00Z',
  ...extra,
});
const words = (cards: readonly StandupCard[]) => cards.map((card) => `${card.name}${card.isReader ? ' (you)' : ''}: ${card.groups.map((group) => group.word).join(', ')}`);

describe('the standup day', () => {
  it('opens on the previous weekday, so the Monday standup reads Friday', () => {
    expect(defaultDay(new Date('2026-12-21T09:42:05Z'), 'Europe/Madrid')).toBe('2026-12-18');
    expect(defaultDay(new Date('2026-12-22T09:00:00Z'), 'Europe/Madrid')).toBe('2026-12-21');
    expect(defaultDay(new Date('2026-12-19T09:00:00Z'), 'Europe/Madrid')).toBe('2026-12-18');
    expect(defaultDay(new Date('2026-12-20T09:00:00Z'), 'Europe/Madrid')).toBe('2026-12-18');
  });

  it('reads the weekday in the time zone, not in UTC', () => {
    // 23:30 UTC on Monday is already Tuesday in Madrid, so the standup opens on Monday.
    expect(dayOf(new Date('2026-12-21T23:30:00Z'), 'Europe/Madrid')).toBe('2026-12-22');
    expect(defaultDay(new Date('2026-12-21T23:30:00Z'), 'Europe/Madrid')).toBe('2026-12-21');
    expect(previousWeekday('2026-12-20')).toBe('2026-12-18');
  });

  it('starts a day at midnight in the zone, across a change of summer time', () => {
    expect(startOfDay('2026-12-18', 'Europe/Madrid').toISOString()).toBe('2026-12-17T23:00:00.000Z');
    expect(startOfDay('2026-03-29', 'Europe/Madrid').toISOString()).toBe('2026-03-28T23:00:00.000Z');
    expect(startOfDay('2026-03-30', 'Europe/Madrid').toISOString()).toBe('2026-03-29T22:00:00.000Z');
    expect(startOfDay('2026-11-02', 'America/New_York').toISOString()).toBe('2026-11-02T05:00:00.000Z');
  });

  it('reads an ended day up to the next day’s start, and today up to now', () => {
    expect(standupWindow('2026-12-18', 'Europe/Madrid', '2026-12-21')).toEqual({since: '2026-12-17T23:00:00.000Z', asOf: '2026-12-18T23:00:00.000Z'});
    expect(standupWindow('2026-12-21', 'Europe/Madrid', '2026-12-21')).toEqual({since: '2026-12-20T23:00:00.000Z', asOf: null});
  });

  it('names the day short on the button and whole for screen readers', () => {
    expect(dayLabel('2026-12-18')).toBe('Fri, Dec 18');
    expect(dayName('2026-12-18')).toBe('Friday, December 18, 2026');
  });
});

describe('the standup cards', () => {
  it('lists one card per person in name order, the reader’s too, and an entry with no member last', () => {
    const cards = standupCards(
      report([entry(null, {closed: ['RES-1']}), entry(lea, {closed: ['RES-2']}), entry(cara, {blocked: ['FEA-1']}), entry(ana, {started: ['RES-3']})], {
        'RES-1': item('Imported research'),
        'RES-2': item('1 Summary', 'document'),
        'FEA-1': item('Cap EU fees in the fee engine', 'feature', 'blocked'),
        'RES-3': item('EU fee benchmarks', 'research', 'in_progress'),
      }),
      naming(),
    );
    expect(words(cards)).toEqual(['Ana Ruiz: Started', 'Cara Lind: Blocked', 'Lea Park (you): Closed', 'No person named: Closed']);
  });

  it('keeps the report’s group order and leaves out a group with nothing', () => {
    const [card] = standupCards(
      report([entry(ana, {session_lines: [line(ana, 'Done.')], handoffs: ['hof_1'], results: ['res_1'], blocked: ['FEA-1'], started: ['RES-2'], closed: ['RES-1']})], {
        'RES-1': item('Desk research'),
        'RES-2': item('EU fee benchmarks'),
        'FEA-1': item('Fee caps', 'feature', 'blocked'),
        res_1: {kind: 'result', title: 'sales.orders, version 11', result_kind: 'dataset_version'},
        hof_1: {kind: 'handoff', title: 'Fact check of DE fees', handoff_state: 'accepted', sender: ana, receiver: ben},
      }),
      naming(),
    );
    expect(card.groups.map((group) => group.word)).toEqual(['Closed', 'Started', 'Blocked', 'Results', 'Handoffs', 'Notes']);
  });

  it('gathers a person’s entries of several projects into one card, the project after the type', () => {
    const cards = standupCards(
      report([entry(ana, {project: 'prj_eu', closed: ['RES-1']}), entry(ana, {project: 'prj_fee', closed: ['RES-2']})], {'RES-1': item('Desk research'), 'RES-2': item('Fee survey')}),
      naming({projectName: (id) => (id === 'prj_eu' ? 'EU fee launch' : 'Fee pricing study')}),
    );
    expect(cards).toHaveLength(1);
    expect(cards[0].groups[0].rows.map((row) => [row.title, row.detail])).toEqual([
      ['Desk research', {kind: 'text', text: 'Research · EU fee launch'}],
      ['Fee survey', {kind: 'text', text: 'Research · Fee pricing study'}],
    ]);
  });

  it('names an item by its title and type and links it; a blocked one shows the Blocked chip', () => {
    const [card] = standupCards(report([entry(cara, {started: ['FEA-2'], blocked: ['FEA-1']})], {'FEA-2': item('Fee caps API docs', 'feature', 'in_progress'), 'FEA-1': item('Cap EU fees', 'feature', 'blocked')}), naming());
    const [started, blocked] = card.groups;
    expect(started.rows[0]).toMatchObject({id: 'FEA-2', title: 'Fee caps API docs', icon: 'rocket', link: ['/items', 'FEA-2'], detail: {kind: 'text', text: 'Feature'}});
    expect(blocked.rows[0].detail).toEqual({kind: 'chip', group: 'items', state: 'blocked'});
  });

  it('shows an id the titles map does not name as it is, with no link', () => {
    const [card] = standupCards(report([entry(ana, {closed: ['DOC-ii8w0bz1ksqe']})], {}), naming());
    expect(card.groups[0].rows[0]).toMatchObject({id: 'DOC-ii8w0bz1ksqe', title: null, link: null, detail: {kind: 'text', text: 'Not open to you, or removed'}});
  });

  it('waits for the type names, and shows the type’s key when they cannot load', () => {
    const titles = {'RES-1': item('Desk research')};
    expect(standupCards(report([entry(ana, {closed: ['RES-1']})], titles), naming({typeName: undefined}))[0].groups[0].rows[0].detail).toEqual({kind: 'loading'});
    expect(standupCards(report([entry(ana, {closed: ['RES-1']})], titles), naming({typeName: null}))[0].groups[0].rows[0].detail).toEqual({kind: 'text', text: 'research'});
  });

  it('names a result by its title, links its trace, and gives its kind', () => {
    const [card] = standupCards(
      report([entry(ben, {results: ['res_1', 'res_2']})], {
        res_1: {kind: 'result', title: 'sales.orders, version 11', result_kind: 'dataset_version'},
        res_2: {kind: 'result', title: null, result_kind: 'finding'},
      }),
      naming(),
    );
    expect(card.groups[0].rows.map((row) => [row.title, row.link, row.query, row.detail])).toEqual([
      ['sales.orders, version 11', ['/projects', 'acme', 'eu-fee-launch', 'history'], {from: 'result:res_1'}, {kind: 'text', text: 'Dataset version'}],
      ['Finding', ['/projects', 'acme', 'eu-fee-launch', 'history'], {from: 'result:res_2'}, {kind: 'text', text: 'Finding'}],
    ]);
  });

  it('names a handoff by its item and the other party, a link only for its two parties', () => {
    const sent: StandupTitle = {kind: 'handoff', title: 'Fact check of DE fees', handoff_state: 'proposed', sender: ana, receiver: ben};
    const anas = standupCards(report([entry(ana, {handoffs: ['hof_1']})], {hof_1: sent}), naming({reader: ana.id}))[0].groups[0].rows[0];
    expect(anas).toMatchObject({title: 'Fact check of DE fees, to Ben Okafor', link: ['/inbox', 'hof_1'], detail: {kind: 'chip', group: 'handoffs', state: 'proposed'}});
    const bens = standupCards(report([entry(ben, {handoffs: ['hof_1']})], {hof_1: sent}), naming())[0].groups[0].rows[0];
    expect(bens).toMatchObject({title: 'Fact check of DE fees, from Ana Ruiz', link: null});
    const unnamed = standupCards(report([entry(ana, {handoffs: ['hof_1']})], {hof_1: {...sent, title: null}}), naming())[0].groups[0].rows[0];
    expect(unnamed.title).toBe('Handoff from Ana Ruiz to Ben Okafor');
  });

  it('quotes a session’s note with its place, three commits at most, and the agent and time', () => {
    const note = line(cara, 'Blocked until the docs are reviewed.', {
      place: {source: {id: 'src', kind: 'git', name: 'fee-engine'}, part: {kind: 'branch', label: 'feat/eu-caps'}},
      commits: ['4b1c2d9aa', '5c2d3e0bb', '6d3e4f1cc', '7e4f5a2dd', '8f5a6b3ee'],
      attribution: {member: cara, agent: {id: 'agt', host_kind: 'claude-code'}, device: {name: 'web', kind: 'cloud'}, session: null, trust: 'cloud_reported', at: '2026-12-18T17:10:00Z'},
      at: '2026-12-18T17:10:00Z',
      imported: true,
    });
    const [card] = standupCards(report([entry(cara, {session_lines: [note]})]), naming());
    expect(card.groups[0].notes[0]).toEqual({
      id: note.id,
      text: 'Blocked until the docs are reviewed.',
      place: 'fee-engine › feat/eu-caps',
      commits: ['4b1c2d9', '5c2d3e0', '6d3e4f1'],
      moreCommits: 2,
      history: ['/projects', 'acme', 'eu-fee-launch', 'history'],
      detail: 'Claude Code on the web · 18:10',
      imported: true,
    });
  });
});

describe('the standup context line', () => {
  const cards = standupCards(
    report([entry(ana, {closed: ['RES-1']}), entry(cara, {blocked: ['FEA-1']}), entry(lea, {closed: ['DOC-1']})], {
      'RES-1': item('Desk research'),
      'FEA-1': item('Cap EU fees in the fee engine', 'feature', 'blocked'),
      'DOC-1': item('1 Summary', 'document'),
    }),
    naming(),
  );
  const facts = {scope: 'EU fee launch', across: false, day: 'Fri, Dec 18', today: false, filtered: false};

  it('counts the people and names the first blocked item', () => {
    expect(standupContext(cards, facts)).toBe('3 people worked in EU fee launch on Fri, Dec 18; Cap EU fees in the fee engine is blocked');
  });

  it('counts the blocked items when there are two or more, and says nothing of them when none', () => {
    const two = standupCards(report([entry(ana, {blocked: ['FEA-1']}), entry(cara, {blocked: ['FEA-2']})], {'FEA-1': item('A', 'feature'), 'FEA-2': item('B', 'feature')}), naming());
    expect(standupContext(two, facts)).toBe('2 people worked in EU fee launch on Fri, Dec 18; 2 items are blocked');
    expect(standupContext(cards.slice(0, 1), facts)).toBe('1 person worked in EU fee launch on Fri, Dec 18');
  });

  it('speaks of today so far, and across the organization with All projects', () => {
    expect(standupContext(cards.slice(0, 1), {...facts, today: true})).toBe('1 person worked in EU fee launch today, so far');
    expect(standupContext(cards.slice(0, 1), {...facts, scope: 'Acme', across: true})).toBe('1 person worked across Acme on Fri, Dec 18');
  });

  it('names work that no person recorded as such, never as 0 people', () => {
    const nobody = standupCards(report([entry(null, {closed: ['RES-1'], blocked: ['FEA-1']})], {'RES-1': item('Desk research'), 'FEA-1': item('Cap EU fees in the fee engine', 'feature', 'blocked')}), naming());
    expect(standupContext(nobody, facts)).toBe('Work with no person named in EU fee launch on Fri, Dec 18; Cap EU fees in the fee engine is blocked');
    expect(standupContext(nobody, {...facts, today: true})).toBe('Work with no person named in EU fee launch today, so far; Cap EU fees in the fee engine is blocked');
  });

  it('says when nothing was recorded, and when the filters match nobody', () => {
    expect(standupContext([], {...facts, day: 'Sun, Dec 20'})).toBe('Nothing was recorded in EU fee launch on Sun, Dec 20');
    expect(standupContext([], {...facts, today: true})).toBe('Nothing recorded in EU fee launch today, so far');
    expect(standupContext([], {...facts, filtered: true})).toBe('Nobody matches these filters on Fri, Dec 18');
  });

  it('names the one person the filters match', () => {
    expect(standupContext(cards.slice(1, 2), {...facts, filtered: true})).toBe('1 person matches: Cara Lind in EU fee launch on Fri, Dec 18');
    expect(standupContext(cards.slice(0, 2), {...facts, filtered: true})).toBe('2 people match in EU fee launch on Fri, Dec 18');
  });

  it('says who recorded nothing when the filters match nobody', () => {
    expect(filteredOutLine('Tom Nguyen', null, 'EU fee launch')).toBe('Tom Nguyen recorded nothing in EU fee launch that day.');
    expect(filteredOutLine(null, 'Ledger', 'EU fee launch')).toBe('Nobody in Ledger recorded anything in EU fee launch that day.');
    expect(filteredOutLine(null, null, 'EU fee launch')).toBe('Nobody in the chosen teams recorded anything in EU fee launch that day.');
  });

  it('names the rest of a long group by its word', () => {
    expect(moreLabel('Closed', 14)).toBe('Show 14 more closed');
  });
});
