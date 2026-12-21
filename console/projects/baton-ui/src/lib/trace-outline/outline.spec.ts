import type {TraceEdge, TraceNode, TracePage} from '../api';
import {buildOutline, linksBeyond, nodeAnchor, type OutlineEntry} from './outline';

const node = (ref: string, type: TraceNode['type'], label: string): TraceNode => ({ref, type, label, state: null, unattributed: false, restricted: false});
const edge = (id: string, from: string, relation: TraceEdge['relation'], to: string, depth: number): TraceEdge => ({id, from, relation, to, depth, created_at: `2026-12-21T09:0${depth}:00Z`});

function shape(entry: OutlineEntry): unknown {
  if (entry.kind === 'hidden') return `hidden:${entry.count}`;
  if (entry.kind === 'repeat') return `repeat:${entry.node.ref}`;
  return entry.children.length ? {[entry.node.ref]: entry.children.map(shape)} : entry.node.ref;
}

describe('buildOutline', () => {
  const start = node('commit:c', 'commit', 'c');
  const page: TracePage = {
    start,
    nodes: [node('activity:a', 'activity', 'a'), node('session:s', 'session', 's'), node('plan:p1', 'plan', 'p1'), node('plan:p2', 'plan', 'p2')],
    edges: [
      // The activity is reached first at depth 1, the session both at depth 1 (from the commit) and depth 2.
      edge('e1', 'commit:c', 'wasGeneratedBy', 'activity:a', 1),
      edge('e2', 'activity:a', 'wasAssociatedWith', 'session:s', 2),
      edge('e3', 'commit:c', 'wasAssociatedWith', 'session:s', 1),
      // A replaces cycle between two plans ends at the second visit.
      edge('e4', 'activity:a', 'used', 'plan:p1', 2),
      edge('e5', 'plan:p1', 'wasDerivedFrom', 'plan:p2', 3),
      edge('e6', 'plan:p2', 'wasDerivedFrom', 'plan:p1', 4),
    ],
    next_cursor: null,
  };

  it('shows each record at the shallowest place it is reached, breadth first, and ends replaces cycles', () => {
    expect(shape(buildOutline(page, 'up'))).toEqual({
      'commit:c': [{'activity:a': ['repeat:session:s', {'plan:p1': [{'plan:p2': ['repeat:plan:p1']}]}]}, 'session:s'],
    });
  });

  it('leaves out links beyond the ones followed, and counts them', () => {
    expect(shape(buildOutline(page, 'up', 2))).toEqual({'commit:c': [{'activity:a': ['repeat:session:s', 'plan:p1']}, 'session:s']});
    expect(linksBeyond(page, 2)).toBe(2);
    expect(linksBeyond(page, 4)).toBe(0);
  });

  it('gives each node an anchor id safe for a link', () => {
    expect(nodeAnchor('plan:P-ii8hmdz02jjq#R4.3')).toBe('node-plan-P-ii8hmdz02jjq-R4-3');
  });
});
