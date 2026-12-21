import type {TraceEdge, TraceNode, TracePage} from 'baton-ui';
import {ana, lea} from 'baton-ui/testing';
import {recordsBeyond, restrictedOwner, traceAnswer, traceRef} from './trace-model';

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

describe('trace model', () => {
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
