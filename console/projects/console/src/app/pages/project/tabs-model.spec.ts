import type {Board, Claim, Milestone, ProjectGrant, Source, Team} from 'baton-ui';
import {archiveBlockers, atRisk, claimedNowWords, dueWords, memberRows, membersContext, milestonesContext, settingsChange, sourceKindWords, sourcesContext, zoneWord} from './tabs-model';

const now = new Date('2026-12-21T09:42:05Z');
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
const milestone = (name: string, due: string | null, extra: Partial<Milestone> = {}): Milestone =>
  ({id: `mst_${name}`, project: {id: 'prj', key: 'acme/eu'}, name, due_date: due, state: 'open', items_done: 6, items_total: 11, open_by_state: {}, overdue_items: 1, created_at: '2026-12-02T09:00:00Z', version: 1, ...extra}) as Milestone;

describe('dates in the project’s time zone', () => {
  // AC-322 (R58.7): a reader in another zone sees the due date in the project's zone, "Jan 15 (Madrid)"; the server's
  // test_due_in_project_zone.py proves the moment it falls due for every reader
  it('says how far a due date is, or names the project’s zone to a reader elsewhere', () => {
    expect(zoneWord('Europe/Madrid')).toBe('Madrid');
    expect(zoneWord('America/New_York')).toBe('New York');
    expect(dueWords('2027-01-15', now, 'Europe/Madrid', 'Europe/Madrid')).toBe('Jan 15, in 25 days');
    expect(dueWords('2026-12-22', now, 'Europe/Madrid', 'Europe/Madrid')).toBe('Dec 22, tomorrow');
    expect(dueWords('2026-12-20', now, 'Europe/Madrid', 'Europe/Madrid')).toBe('Dec 20, 1 day ago');
    expect(dueWords('2027-01-15', now, 'America/New_York', 'Europe/Madrid')).toBe('Jan 15 (Madrid)');
  });

  it('counts the open milestones and names the next one’s date', () => {
    const list = [milestone('Pricing proposal', '2027-01-15'), milestone('Public launch', '2027-02-02'), milestone('Board review', '2026-12-12', {state: 'done'})];
    expect(milestonesContext(list, now, 'Europe/Madrid', 'Europe/Madrid')).toBe('2 open milestones, the next due Jan 15 in Madrid time');
    expect(milestonesContext(list, now, 'America/New_York', 'Europe/Madrid')).toBe('2 open milestones; dates fall due in Madrid time, 6 hours ahead of you');
    expect(milestonesContext([], now, 'Europe/Madrid', 'Europe/Madrid')).toBe('No milestones yet');
  });
});

describe('sources', () => {
  const source = (kind: Source['kind'], provider: Source['provider'], display: string, extra: Partial<Source> = {}): Source => ({id: `src_${display}`, kind, provider, normalized_url: display.toLowerCase(), display_url: display, ...extra});

  it('names each kind of place in words, never assuming code', () => {
    expect(sourceKindWords(source('documents', 'sharepoint', 'Pricing'))).toBe('SharePoint library');
    expect(sourceKindWords(source('corpus', 'other', 'EU fee benchmarks', {corpus_version: 3}))).toBe('Research corpus, version 3');
    expect(sourceKindWords(source('dataset', 'bigquery', 'sales.orders'))).toBe('BigQuery dataset');
    expect(sourceKindWords(source('folder', 'local', 'Pricing share'))).toBe('Watched folder');
    expect(sourceKindWords(source('git', 'git', 'github.com/acme/fee-engine'))).toBe('GitHub repository');
  });

  it('says what of a source is claimed now, by the parts people name', () => {
    const claim = (resource: Omit<Claim['resource'], 'branches'>) => ({state: 'granted', resource: {branches: '**', ...resource}}) as Claim;
    const pricing = source('documents', 'sharepoint', 'Pricing', {id: 'src_pricing', normalized_url: 'acme.sharepoint.com/sites/pricing'});
    const doc = (heading: string) => claim({kind: 'doc_part', uri: 'https://acme.sharepoint.com/sites/pricing/EU fee report.docx', part: {scheme: 'heading', path: [heading]}});
    expect(claimedNowWords([doc('2 Market size'), doc('3 Fees by country')], pricing)).toBe('2 sections of EU fee report.docx');
    const corpus = source('corpus', 'other', 'EU fee benchmarks', {id: 'src_benchmarks'});
    expect(claimedNowWords([claim({kind: 'named', named: 'question:eu-fees-de'}), claim({kind: 'named', named: 'topic:interchange-caps'})], corpus)).toBe('1 question, 1 topic');
    const engine = source('git', 'git', 'github.com/acme/fee-engine', {id: 'src_fee_engine'});
    expect(claimedNowWords([claim({kind: 'path', source: 'src_fee_engine', patterns: ['src/fees/caps/**']})], engine)).toBe('1 path, src/fees/caps/**');
    expect(claimedNowWords([], engine)).toBe('Nothing');
  });

  it('counts the sources and the parts claimed in them', () => {
    expect(sourcesContext(5, 4)).toBe('5 sources; 4 of their parts are claimed now');
    expect(sourcesContext(1, 0)).toBe('1 source; nothing in it is claimed now');
    expect(sourcesContext(0, 0)).toBe('No source yet, so nothing can be claimed');
  });
});

describe('members', () => {
  const team = {id: 'team_payments', name: 'Payments', members: [{member: lea, role: 'lead'}, {member: ana, role: 'member'}]} as Team;
  const grants = [{member: cara, role: 'contributor', granted_by: lea, granted_at: '2026-12-03T09:00:00Z', reason: {text: 'Caps the fees in the fee engine.', author: lea}}] as ProjectGrant[];

  it('lists each person in name order with their role and where it comes from', () => {
    expect(memberRows(team, grants).map((row) => [row.member.display_name, row.role, row.from, row.grant])).toEqual([
      ['Ana Ruiz', 'Contributor', 'Member of the Payments team', false],
      ['Cara Lind', 'Contributor', 'Grant by Lea Park: “Caps the fees in the fee engine.”', true],
      ['Lea Park', 'Maintainer', 'Lead of the Payments team', false],
    ]);
    expect(membersContext(memberRows(team, grants), 'Payments')).toBe('3 people may work here: 2 from the Payments team, 1 by a grant');
  });
});

describe('at risk', () => {
  it('says in one sentence each what is blocked, what is overdue and which column is over its limit', () => {
    const card = (title: string, extra: object) => ({id: title, title, state: 'ready', overdue: false, blocked_by: [], due_date: null, ...extra});
    const board = {
      columns: [{state: 'in_progress', label: 'In progress', count: 4, limit: 3, over_limit: true}],
      lanes: [
        {
          key: 'mbr_cara',
          cells: [
            {state: 'blocked', cards: [card('Cap EU fees in the fee engine', {state: 'blocked', blocked_by: ['DAT-vol'], due_date: '2027-01-08'})]},
            {state: 'in_progress', cards: [card('EU fee volumes', {id: 'DAT-vol', state: 'in_progress'})]},
            {state: 'ready', cards: [card('Interview two DE acquirers', {overdue: true, due_date: '2026-12-20'})]},
          ],
        },
      ],
    } as unknown as Board;
    expect(atRisk(board)).toEqual([
      {item: 'Cap EU fees in the fee engine', rest: ' is blocked by EU fee volumes, due Jan 8.'},
      {item: 'Interview two DE acquirers', rest: ' was due Dec 20.'},
      {item: null, rest: 'In progress holds 4, over its limit of 3.'},
    ]);
  });
});

describe('settings', () => {
  it('says what changed in the save bar, with the old and the new value', () => {
    expect(settingsChange({in_progress: '3'}, {in_progress: '4'}, {in_progress: 'the In progress limit'})).toBe('You changed the In progress limit from 3 to 4.');
    expect(settingsChange({name: 'EU fee launch', priority: 'normal'}, {name: 'EU fees', priority: 'high'}, {name: 'the name', priority: 'the priority'})).toBe('You changed the name and the priority.');
    expect(settingsChange({ready: ''}, {ready: '5'}, {ready: 'the Ready limit'})).toBe('You changed the Ready limit from none to 5.');
    expect(settingsChange({a: '1'}, {a: '1'}, {a: 'x'})).toBeNull();
  });

  it('names each claim, lock and run that keeps a project from archiving, the parts of one document under it', () => {
    const lines = archiveBlockers(
      {claims: ['clm_1', 'clm_2', 'clm_3', 'clm_gone'], locks: ['RS-bench'], runs: ['run_bench']},
      [
        {id: 'clm_1', holder: {member: lea}, resource: {kind: 'doc_part', uri: 'x/EU fee report.docx', part: {scheme: 'heading', path: ['2 Market size']}}},
        {id: 'clm_2', holder: {member: lea}, resource: {kind: 'doc_part', uri: 'x/EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}}},
        {id: 'clm_3', holder: {member: {id: 'mbr_ben', display_name: 'Ben Okafor'}}, resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders'}}},
      ] as unknown as Claim[],
      new Map([['RS-bench', {title: 'EU fee benchmarks', holder: 'Ana Ruiz'}]]),
      new Map([['run_bench', {title: 'EU fee benchmarks', step: 'step 6 of 8'}]]),
    );
    expect(lines).toEqual([
      'Lea Park’s claims on 2 Market size and 3 Fees by country in EU fee report.docx',
      'Ben Okafor’s claim on Dataset: sales.orders',
      'Someone’s claim on clm_gone',
      'The lock on EU fee benchmarks, held by Ana Ruiz',
      'The run of EU fee benchmarks, at step 6 of 8',
    ]);
  });
});

