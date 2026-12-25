import type {AssigneeRef, Project, WorkUnit} from 'baton-ui';
import {myWorkChange, myWorkContext, myWorkGroups, myWorkRow, teamWorkLine} from './my-work-model';

const project = (id: string, key: string, name: string): Project =>
  ({id, key, name, team: {id: 'team_payments', name: 'Payments'}, your_role: 'maintainer', status: 'active', priority: 'normal'}) as Project;
const launch = project('prj_eu_fee_launch', 'acme/eu-fee-launch', 'EU fee launch');
const payments = project('prj_payments', 'acme/payments', 'Payments');

const lea: AssigneeRef = {kind: 'person', member: {id: 'mbr_lea', display_name: 'Lea Park'}, team: null, agent: null};
const leaCowork: AssigneeRef = {kind: 'agent', member: {id: 'mbr_lea', display_name: 'Lea Park'}, team: null, agent: {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}};
const leaCode: AssigneeRef = {kind: 'agent', member: {id: 'mbr_lea', display_name: 'Lea Park'}, team: null, agent: {id: 'agt_lea_code', host_kind: 'claude-code', label: 'Claude Code'}};

function item(id: string, title: string, extra: Partial<WorkUnit> = {}): WorkUnit {
  return {
    unit: `item:${id}`,
    kind: 'item',
    id,
    title,
    number: null,
    run: null,
    item_type: {key: 'writing', name: 'Writing'},
    item: null,
    run_goal: null,
    waits_for: null,
    project: launch.id,
    plan: null,
    state: 'in_progress',
    responsible: lea,
    accountable: null,
    consulted: [],
    informed: [],
    due_date: null,
    overdue: false,
    take_requests_open: 0,
    version: 1,
    ...extra,
  };
}

function step(id: string, number: number, title: string, extra: Partial<WorkUnit> = {}): WorkUnit {
  return item(id, title, {unit: `step:${id}`, kind: 'step', number, run: 'run_benchmarks', item_type: null, item: {id: 'RS-ii8vx2k4m9pq', title: 'EU fee benchmarks'}, state: 'pending', ...extra});
}

// Lea's work at the fixture moment, in the order listAssignments answers it (due date, items before steps, run, number).
const marketSize = item('DOC-ii8w0c8hd2lm', '2 Market size', {state: 'in_review', due_date: '2027-01-07'});
const fees = item('DOC-ii8w0c3fbyxa', '3 Fees by country', {responsible: leaCowork, due_date: '2027-01-09'});
const review = step('stp_8', 8, 'Review and approve', {due_date: '2027-01-09', waits_for: {number: 7, name: 'Write the report'}});
const exportPaging = item('T-ihu6b3xpag78', 'Export paging', {project: payments.id, item_type: {key: 'task', name: 'Task'}});
const leasWork = [marketSize, fees, review, exportPaging];

describe('My work groups', () => {
  it('puts items and steps in one list per project, in the reader’s project order, keeping the read’s order in each', () => {
    const groups = myWorkGroups([exportPaging, marketSize, fees, review], [payments, launch]);
    expect(groups.map((group) => [group.project?.name ?? null, group.rows.map((row) => row.unit.unit)])).toEqual([
      ['EU fee launch', ['item:DOC-ii8w0c8hd2lm', 'item:DOC-ii8w0c3fbyxa', 'step:stp_8']],
      ['Payments', ['item:T-ihu6b3xpag78']],
    ]);
  });

  it('lists a step of a run in no project in a last card of its own, and leaves out work of a project the reader cannot see', () => {
    const loose = step('stp_churn_2', 2, 'Compare row counts with v12', {project: null, item: null, run_goal: {text: 'Check the v13 extract of sales.orders', author: {id: 'mbr_ben', display_name: 'Ben Okafor'}}, state: 'running'});
    const hidden = item('T-hidden', 'Ledger close', {project: 'prj_ledger'});
    const groups = myWorkGroups([loose, marketSize, hidden], [launch]);
    expect(groups.map((group) => [group.project?.name ?? null, group.rows.map((row) => row.unit.id)])).toEqual([
      ['EU fee launch', ['DOC-ii8w0c8hd2lm']],
      [null, ['stp_churn_2']],
    ]);
  });
});

describe('My work rows', () => {
  it('draws an item with its type’s icon and name, its chip and its due date', () => {
    const row = myWorkRow(marketSize);
    expect(row.tile).toEqual({icon: 'file-type', number: null});
    expect([row.caption, row.chip, row.under, row.who.words, row.due]).toEqual(['Writing', {group: 'items', state: 'inReview'}, null, 'Lea Park', {text: 'Jan 7', overdue: false, none: false}]);
    expect(row.link).toEqual({commands: ['/items', 'DOC-ii8w0c8hd2lm'], query: null});
  });

  it('draws a step with its number in the tile, its item as the caption and what it waits for, opening the run at that step', () => {
    const row = myWorkRow(review);
    expect(row.tile).toEqual({icon: null, number: 8});
    expect([row.caption, row.chip, row.under, row.due.text]).toEqual(['Step of EU fee benchmarks', {group: 'steps', state: 'pending'}, 'Waits for 7 Write the report', 'Jan 9']);
    expect(row.link).toEqual({commands: ['/runs', 'run_benchmarks'], query: {step: 8}});
  });

  it('says Ready to start under a pending step nothing holds back, and nothing under a step in any other state', () => {
    expect(myWorkRow(step('stp_3', 3, 'Review the caps')).under).toBe('Ready to start');
    expect(myWorkRow(step('stp_6', 6, 'Fact check', {state: 'running'})).under).toBeNull();
  });

  it('names a run with no item by its goal, and gives its step no date', () => {
    const row = myWorkRow(step('stp_churn_2', 2, 'Compare row counts with v12', {item: null, run_goal: {text: 'Check the v13 extract of sales.orders', author: {id: 'mbr_ben', display_name: 'Ben Okafor'}}, state: 'running', due_date: null}));
    expect([row.caption, row.due]).toEqual(['Step of the run Check the v13 extract of sales.orders', {text: 'No date', overdue: false, none: true}]);
  });

  it('says a past due date as overdue, and names the person before the agent', () => {
    const row = myWorkRow(item('RS-ii8w0a1mzk3d', 'Interview two DE acquirers', {responsible: leaCowork, due_date: '2026-12-20', overdue: true, item_type: {key: 'research', name: 'Research'}}));
    expect([row.due, row.who]).toEqual([{text: 'Overdue, due Dec 20', overdue: true, none: false}, {words: 'Lea Park · Claude Cowork', mark: 'agent', person: 'Lea Park', agent: 'Claude Cowork'}]);
  });
});

describe('My work agents', () => {
  // AC-467 (in part: layout seen only visually): Who does it names the chat agent by its app
  it('names a chat agent labelled only by its product by its app, in the row and the context line (D284)', () => {
    const anaClaude: AssigneeRef = {kind: 'agent', member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, team: null, agent: {id: 'agt_ana_claude', host_kind: 'mcp:claude-ai', label: 'Claude'}};
    const benchmarks = item('RS-ii8vx2k4m9pq', 'EU fee benchmarks', {responsible: anaClaude, item_type: {key: 'research', name: 'Research'}});
    expect(myWorkRow(benchmarks).who.words).toBe('Ana Ruiz · Claude in claude.ai');
    expect(myWorkContext(myWorkGroups([benchmarks], [launch]))).toBe('1 open item for you and Claude in claude.ai in EU fee launch');
  });
});

describe('My work context line', () => {
  it('puts the total first and the split after, naming the one agent that holds a row', () => {
    expect(myWorkContext(myWorkGroups(leasWork, [launch, payments]))).toBe('4 open for you and Claude Cowork: 3 items and 1 step in 2 projects');
  });

  it('counts the agents when two or more hold rows, and names the one project', () => {
    const groups = myWorkGroups([fees, item('DOC-x', '5 Appendix', {responsible: leaCode}), review], [launch]);
    expect(myWorkContext(groups)).toBe('3 open for you and your 2 agents: 2 items and 1 step in EU fee launch');
  });

  it('says only items, or only steps, without a split', () => {
    expect(myWorkContext(myWorkGroups([marketSize, item('DOC-y', '6 Glossary')], [launch]))).toBe('2 open items for you in EU fee launch');
    expect(myWorkContext(myWorkGroups([step('stp_9', 9, 'Publish', {project: payments.id, responsible: leaCowork})], [payments]))).toBe('1 open step for you and Claude Cowork in Payments');
    expect(myWorkContext([])).toBe('Nothing is on you or your agents');
  });

  it('says where a step of a run in no project is', () => {
    const loose = step('stp_churn_2', 2, 'Compare row counts with v12', {project: null, item: null});
    expect(myWorkContext(myWorkGroups([loose], [launch]))).toBe('1 open step for you outside any project');
    expect(myWorkContext(myWorkGroups([marketSize, loose], [launch]))).toBe('2 open for you: 1 item and 1 step in EU fee launch and outside any project');
  });
});

describe('My work team line', () => {
  it('counts the work given to the reader’s one team, or to their teams, items and steps apart', () => {
    expect(teamWorkLine({team_items: 0, team_steps: 1}, ['Research'])).toBe('1 step given to the Research team waits for one of you to take it.');
    expect(teamWorkLine({team_items: 2, team_steps: 0}, ['Payments'])).toBe('2 items given to the Payments team wait for one of you to take them.');
    expect(teamWorkLine({team_items: 2, team_steps: 1}, ['Payments', 'Ledger'])).toBe('2 items and 1 step given to your 2 teams wait for one of you to take them.');
    expect(teamWorkLine({team_items: 1, team_steps: 0}, [])).toBe('1 item given to your teams waits for one of you to take it.');
    expect(teamWorkLine({team_items: 0, team_steps: 0}, ['Payments'])).toBeNull();
  });
});

describe('My work changes', () => {
  it('says what arrived and what left, items and steps apart, or nothing when the same work is listed', () => {
    const recommendation = item('DOC-ii8w0cbx4twn', '4 Recommendation');
    expect(myWorkChange(leasWork, [...leasWork, step('stp_7', 7, 'Write the report')])).toBe('My work changed: 1 step added.');
    expect(myWorkChange(leasWork, [marketSize, fees, exportPaging])).toBe('1 step left your work.');
    expect(myWorkChange(leasWork, [marketSize, fees, exportPaging, recommendation, item('T-z', 'Webhook delivery queue')])).toBe('My work changed: 2 items added. 1 step left your work.');
    expect(myWorkChange(leasWork, [...leasWork].reverse())).toBeNull();
  });
});
