import type {TraceEdge, TraceNode, TracePage} from '../api';

export type TraceDirection = 'up' | 'down' | 'both';

/** A link in plain words, as it reads walking back to the cause and forward to the results (console.md). */
export const RELATION_WORDS: Record<TraceEdge['relation'], {readonly up: string; readonly down: string}> = {
  wasGeneratedBy: {up: 'produced by', down: 'produced'},
  used: {up: 'used', down: 'used by'},
  wasAssociatedWith: {up: 'made in', down: 'made'},
  actedOnBehalfOf: {up: 'on behalf of', down: 'acted for'},
  wasAttributedTo: {up: 'by', down: 'made'},
  wasDerivedFrom: {up: 'replaces', down: 'replaced by'},
  wasInformedBy: {up: 'followed', down: 'led to'},
  'baton:implements': {up: 'implements', down: 'implemented by'},
  'baton:partOf': {up: 'part of', down: 'contains'},
  'baton:checks': {up: 'checked by', down: 'checks'},
  'baton:approves': {up: 'approved by', down: 'approves'},
  'baton:decides': {up: 'decided by', down: 'decides'},
  'baton:carries': {up: 'carried by handoff', down: 'carries'},
  'baton:ranOn': {up: 'ran on', down: 'ran'},
  'baton:retracts': {up: 'withdrawn by', down: 'withdraws'},
  wasQuotedFrom: {up: 'quoted from', down: 'quoted in'},
  hadPrimarySource: {up: 'primary source', down: 'primary source of'},
  'baton:cites': {up: 'cites', down: 'cited by'},
};

export type OutlineEntry =
  | {readonly kind: 'node'; readonly key: string; readonly relation: string | null; readonly node: TraceNode; readonly children: readonly OutlineEntry[]}
  | {readonly kind: 'repeat'; readonly key: string; readonly relation: string; readonly node: TraceNode; readonly firstKey: string}
  | {readonly kind: 'hidden'; readonly key: string; readonly relation: string; readonly count: number};

type MutableEntry =
  | {kind: 'node'; key: string; relation: string | null; node: TraceNode; children: MutableEntry[]}
  | {kind: 'repeat'; key: string; relation: string; node: TraceNode; firstKey: string}
  | {kind: 'hidden'; key: string; relation: string; count: number};

/** The DOM id of a node's first occurrence in the outline, for "shown above" links: `node-commit-c3d4e5f`. */
export function nodeAnchor(ref: string): string {
  return `node-${ref.replace(/[^A-Za-z0-9_-]+/g, '-')}`;
}

/**
 * Turns a trace page into an outline from its start node, breadth first, so each record shows once at the
 * shallowest place it is reached; a later occurrence is one line, "shown above" (review C21), and cycles on
 * `replaces` end. Each branch keeps walking the way it started (back to the cause, or forward to the results).
 * Links to records the reader cannot see are counted, never named. `maxDepth` drops links beyond it.
 */
export function buildOutline(page: TracePage, direction: TraceDirection, maxDepth = 5): OutlineEntry {
  const nodes = new Map(page.nodes.map((node) => [node.ref, node]));
  nodes.set(page.start.ref, page.start);
  const edges = [...page.edges]
    .filter((edge) => edge.depth <= maxDepth)
    .sort((a, b) => a.depth - b.depth || a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
  const firstKey = new Map<string, string>();
  let counter = 0;
  const keyOf = () => `t${counter++}`;
  const links = (ref: string, way: 'up' | 'down') =>
    edges
      .filter((edge) => (way === 'up' ? edge.from === ref : edge.to === ref))
      .map((edge) => ({other: way === 'up' ? edge.to : edge.from, words: RELATION_WORDS[edge.relation][way]}));

  const root: MutableEntry & {kind: 'node'} = {kind: 'node', key: keyOf(), relation: null, node: page.start, children: []};
  firstKey.set(page.start.ref, root.key);
  const queue: {ref: string; ways: ('up' | 'down')[]; children: MutableEntry[]}[] = [
    {ref: page.start.ref, ways: direction === 'both' ? ['up', 'down'] : [direction], children: root.children},
  ];
  while (queue.length) {
    const {ref, ways, children} = queue.shift()!;
    const hidden = new Map<string, number>();
    for (const way of ways) {
      for (const {other, words} of links(ref, way)) {
        const node = nodes.get(other);
        if (!node) {
          hidden.set(words, (hidden.get(words) ?? 0) + 1);
          continue;
        }
        const seen = firstKey.get(other);
        if (seen) {
          children.push({kind: 'repeat', key: keyOf(), relation: words, node, firstKey: seen});
          continue;
        }
        const entry: MutableEntry & {kind: 'node'} = {kind: 'node', key: keyOf(), relation: words, node, children: []};
        firstKey.set(other, entry.key);
        children.push(entry);
        queue.push({ref: other, ways: [way], children: entry.children});
      }
    }
    for (const [words, amount] of hidden) children.push({kind: 'hidden', key: keyOf(), relation: words, count: amount});
  }
  return root;
}

/** How many links of the page lie beyond `followed`, from a walk that looked one link further. */
export function linksBeyond(page: TracePage, followed: number): number {
  return page.edges.filter((edge) => edge.depth > followed).length;
}

const TYPE_WORDS: Record<TraceNode['type'], string> = {
  initiative: 'Initiative',
  plan: 'Plan',
  requirement: 'Requirement',
  item: 'Work item',
  activity: 'Activity',
  step: 'Step',
  run: 'Run',
  session: 'Session',
  agent: 'Agent',
  device: 'Device',
  member: 'Person',
  result: 'Result',
  commit: 'Commit',
  release: 'Release',
  deployment: 'Deployment',
  document: 'Document',
  file: 'File',
  check: 'Check',
  approval: 'Approval',
  decision: 'Decision',
  handoff: 'Handoff',
  claim: 'Claim',
  service_account: 'Service account',
  project: 'Project',
  finding: 'Finding',
  citation: 'Citation',
  dataset: 'Dataset',
  source: 'Source',
  uri: 'Link',
  playbook: 'Playbook',
};

/** "Commit", "Work item", "Requirement". */
export function traceTypeWord(type: TraceNode['type']): string {
  return TYPE_WORDS[type];
}

/** The id part of a node reference: "commit:c3d4e5f" → "c3d4e5f". */
export function refId(ref: string): string {
  const colon = ref.indexOf(':');
  return colon < 0 ? ref : ref.slice(colon + 1);
}
