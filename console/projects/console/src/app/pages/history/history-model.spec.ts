import type {Result} from 'baton-ui';
import {buildOutline, type TraceEdge, type TraceNode, type TracePage} from 'baton-ui';
import {ana, ben, lea} from 'baton-ui/testing';
import {outlineParts, recordsBeyond, restrictedOwner, traceAnswer, traceChip, traceRef, resultRows, resultsContext} from './history-model';

const node = (ref: string, type: TraceNode['type'], label: string, extra: Partial<TraceNode> = {}): TraceNode => ({ref, type, label, state: null, unattributed: false, restricted: false, ...extra});
const edge = (from: string, relation: TraceEdge['relation'], to: string, depth: number): TraceEdge => ({id: `${from}>${to}`, from, relation, to, depth, created_at: '2026-12-21T09:00:00Z'});

const commit = node('commit:c3d4e5f', 'commit', 'c3d4e5f on feat/refunds', {
  attribution: {member: ana, agent: {id: 'a', host_kind: 'claude_code'}, device: {name: 'ana-mbp', kind: 'local'}, session: null, trust: 'git_hook', at: '2026-12-21T08:31:00Z'},
});
const page: TracePage = {
  start: commit,
  nodes: [
    node('activity:a', 'activity', 'Split the refund handler'),
    node('item:T-ihu5cyodam75', 'item', 'Refunds API'),
    node('approval:x', 'approval', 'Lea Park, 10:38, against 2 checks', {attribution: {member: lea, agent: null, device: null, session: null, trust: 'console', at: '2026-12-21T09:38:00Z'}}),
    node('session:old', 'session', 'An older session', {restricted: true}),
    node('member:mbr_ana', 'member', 'Ana Ruiz'),
  ],
  edges: [
    edge('commit:c3d4e5f', 'wasGeneratedBy', 'activity:a', 1),
    edge('activity:a', 'baton:partOf', 'item:T-ihu5cyodam75', 2),
    edge('commit:c3d4e5f', 'baton:approves', 'approval:x', 1),
    edge('session:old', 'actedOnBehalfOf', 'member:mbr_ana', 2),
  ],
  next_cursor: null,
};

const maker = (member: typeof ana) => ({member, agent: null, device: null, session: null, trust: 'mcp_connector' as const, at: '2026-12-21T08:20:00Z'});
const report: TracePage = {
  start: node('item:DLV-ii8vx3n5p7rs', 'item', 'EU fee report', {state: 'in_progress', attribution: maker(lea)}),
  nodes: [
    node('finding:de', 'finding', 'DE fees, by Ana Ruiz · Claude', {state: 'source_changed', attribution: maker(ana)}),
    node('finding:fr', 'finding', 'FR fees, by Ana Ruiz · Claude', {state: 'source_missing', attribution: maker(ana)}),
    node('finding:nl', 'finding', 'NL fees, by Ana Ruiz · Claude', {state: 'passed', attribution: maker(ana)}),
    node('result:volumes', 'result', 'Analysis EU fee volumes, by Ben Okafor · Codex', {state: 'input_changed', attribution: maker(ben)}),
    node('dataset:sales.orders@12', 'dataset', 'sales.orders v12, 1,180,442 rows'),
  ],
  edges: [
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:de', 1),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:fr', 1),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'finding:nl', 1),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'result:volumes', 1),
    edge('result:volumes', 'used', 'dataset:sales.orders@12', 2),
    edge('item:DLV-ii8vx3n5p7rs', 'used', 'item:T-hidden', 1),
  ],
  next_cursor: null,
};

describe('trace model', () => {
  it('takes a work item of any kind, a finding, a result or a dataset version as a start', () => {
    expect(traceRef('DLV-ii8vx3n5p7rs')).toBe('item:DLV-ii8vx3n5p7rs');
    expect(traceRef('RS-ii8vx2k4m9pq')).toBe('item:RS-ii8vx2k4m9pq');
    expect(traceRef('res_01jfb0q4z6x8n2m4k6h8g0f2d4')).toBe('result:res_01jfb0q4z6x8n2m4k6h8g0f2d4');
    expect(traceRef('finding:fnd_eu_fees_de')).toBe('finding:fnd_eu_fees_de');
    expect(traceRef('dataset:sales.orders@12')).toBe('dataset:sales.orders@12');
  });

  it('says what a result is built on, by kind and by whom, before any commit', () => {
    expect(traceAnswer(report, 3)).toBe('Work item EU fee report is built on 3 findings by Ana Ruiz and 1 result by Ben Okafor.');
  });

  it('marks what needs a look: a changed or missing source, an input that changed', () => {
    expect(traceChip(report.nodes[0])).toEqual({group: 'marks', state: 'sourceChanged'});
    expect(traceChip(report.nodes[1])).toEqual({group: 'marks', state: 'sourceMissing'});
    expect(traceChip(report.nodes[2])).toEqual({group: 'results', state: 'passed'});
    expect(traceChip(report.nodes[3])).toEqual({group: 'marks', state: 'inputChanged'});
    expect(traceChip(report.start)).toEqual({group: 'items', state: 'inProgress'});
    expect(traceChip(report.nodes[4])).toBeNull();
  });

  it('turns the walk into parts: the start with its kind, each link before what it reaches, and what the reader cannot see', () => {
    const parts = outlineParts(buildOutline(report, 'up', 3));
    expect(parts).toHaveLength(1);
    expect(parts[0]).toMatchObject({name: 'EU fee report', type: 'Work item', icon: 'list-checks', hasChildren: true});
    const children = parts[0].children!;
    expect(children.map((part) => [part.lead, part.name])).toEqual([
      ['used', 'DE fees, by Ana Ruiz · Claude'],
      ['used', 'FR fees, by Ana Ruiz · Claude'],
      ['used', 'NL fees, by Ana Ruiz · Claude'],
      ['used', 'Analysis EU fee volumes, by Ben Okafor · Codex'],
      ['used', '1 linked record in a project you cannot see'],
    ]);
    expect(children[0]).toMatchObject({plain: true, icon: 'text-quote', description: 'used, Finding, Source changed, Self-reported'});
    expect(children[4]).toMatchObject({quiet: true, hasChildren: false});
    expect(children[3].children?.map((part) => [part.lead, part.name])).toEqual([['used', 'sales.orders v12, 1,180,442 rows']]);
  });

  it('shows a record reached twice once, and says where it is the second time', () => {
    const twice = outlineParts(buildOutline({...page, edges: [...page.edges, edge('approval:x', 'used', 'activity:a', 2)]}, 'up', 3))[0];
    const approval = twice.children!.find((part) => part.name.startsWith('Lea Park'))!;
    expect(approval.children?.map((part) => [part.name, part.tag])).toEqual([['Split the refund handler', 'shown above']]);
  });

  it('turns what the reader typed into a node reference', () => {
    expect(traceRef('c3d4e5f')).toBe('commit:c3d4e5f');
    expect(traceRef('src/api/users.py')).toBe('path:src/api/users.py');
    expect(traceRef('T-ihu5cyodam75')).toBe('item:T-ihu5cyodam75');
    expect(traceRef('P-ii8hmdz02jjq#R4.3')).toBe('plan:P-ii8hmdz02jjq#R4.3');
    expect(traceRef('ses_01jfb0q4z6x8n2m4k6h8g0f2d4')).toBe('session:ses_01jfb0q4z6x8n2m4k6h8g0f2d4');
    expect(traceRef('v26.12.0')).toBe('release:v26.12.0');
    expect(traceRef('member:mbr_ana')).toBe('member:mbr_ana');
    expect(traceRef('   ')).toBeNull();
  });

  it('names the chain in one sentence: the item, who made it with what, and who approved it', () => {
    expect(traceAnswer(page, 3)).toBe(
      'Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 “Refunds API”, made by Ana Ruiz with Claude Code on ana-mbp, and was approved by Lea Park.',
    );
  });

  it('names the person herself as the maker in the console or a terminal, never “with” an agent (host_kind direct, D726)', () => {
    const made = (agent: {id: string; host_kind: string; label?: string} | null, device: {name: string; kind: 'local' | 'web_console'}) => ({...page, start: {...commit, attribution: {...commit.attribution!, agent, device}}});
    expect(traceAnswer(made({id: 'agt_ana_direct', host_kind: 'direct', label: ''}, {name: 'web console', kind: 'web_console'}), 3)).toContain('made by Ana Ruiz in the console,');
    expect(traceAnswer(made({id: 'agt_ana_direct', host_kind: 'direct', label: ''}, {name: 'ana-mbp', kind: 'local'}), 3)).toContain('made by Ana Ruiz in a terminal on ana-mbp,');
  });

  it('counts the linked records when nothing names the chain, and says when there are none', () => {
    const bare: TracePage = {start: node('path:docs/a.md', 'file', 'docs/a.md'), nodes: [node('commit:1', 'commit', '1')], edges: [edge('path:docs/a.md', 'used', 'commit:1', 1)], next_cursor: null};
    expect(traceAnswer(bare, 3)).toBe('File docs/a.md has 1 linked record within 3 links.');
    expect(traceAnswer({...bare, edges: []}, 1)).toBe('File docs/a.md has no linked records within 1 link.');
  });

  it('says a commit was made outside baton', () => {
    expect(traceAnswer({...page, start: node('commit:9e8d7c6', 'commit', '9e8d7c6 on main', {unattributed: true}), edges: []}, 3)).toBe(
      'Commit 9e8d7c6 on main was made outside baton: no session made it.',
    );
  });

  it('finds whom a restricted session acted for', () => {
    expect(restrictedOwner(page, 'session:old')).toBe('Ana Ruiz');
    expect(restrictedOwner(page, 'activity:a')).toBeNull();
  });

  it('counts the records that lie further than the links followed', () => {
    expect(recordsBeyond(page, 1)).toBe(3);
    expect(recordsBeyond(page, 2)).toBe(0);
  });
});

describe('history results', () => {
  const result = (id: string, kind: Result['kind'], key: string, at: string, project = 'prj_eu'): Result =>
    ({id, kind, natural_key: key, recorded_at: at, project, source: 'reported', state: 'recorded', details: {}, unattributed: false, version: 1}) as unknown as Result;
  const now = new Date('2026-12-21T09:42:05Z');

  it('lists the results newest first with their kind in words, and counts what it lists', () => {
    const rows = resultRows([result('res_1', 'dataset_version', 'sales.orders@13', '2026-12-21T09:40:00Z'), result('res_2', 'finding', 'DE fees', '2026-12-20T15:00:00Z'), result('res_3', 'commit', '7e8f9a0', '2026-11-02T10:00:00Z')], now);
    expect(rows.map((row) => [row.result.id, row.kind])).toEqual([
      ['res_1', 'Dataset version'],
      ['res_2', 'Finding'],
    ]);
    expect(resultsContext(rows, 'EU fee launch', false)).toBe('2 results in EU fee launch in the last 14 days');
    expect(resultsContext(rows, 'Acme', true)).toBe('2 results across Acme in the last 14 days');
    expect(resultsContext([], 'EU fee launch', false)).toBe('No results in EU fee launch yet');
  });

  it('names a run step’s finding by its topic and kind, as the Run view does, never by its item id and path', () => {
    const finding = {...result('res_nl', 'finding', 'RS-ii8vx2k4m9pq/nl-fees', '2026-12-21T08:40:00Z'), details: {topic: 'topic:NL fees'}} as unknown as Result;
    const report = {...result('res_rep', 'report', 'RS-ii8vx2k4m9pq/eu-fee-report', '2026-12-21T09:00:00Z'), details: {uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx'}} as unknown as Result;
    const plain = result('res_v4', 'document_version', 'EU fee report.docx v4', '2026-12-21T09:10:00Z');
    expect(resultRows([finding, report, plain], now).map((row) => row.name)).toEqual(['EU fee report.docx v4', 'EU fee report.docx, report', 'NL fees, finding']);
  });
});
