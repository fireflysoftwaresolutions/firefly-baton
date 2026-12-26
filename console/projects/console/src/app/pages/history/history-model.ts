import {
  STATES,
  actingWords,
  chipFor,
  count,
  listOf,
  refId,
  resultTitle,
  traceTypeWord,
  trustChip,
  type ChipState,
  type IconName,
  type OutlineEntry,
  type PartNode,
  type Result,
  type TraceNode,
  type TracePage,
} from 'baton-ui';

const KNOWN =
  /^(initiative|plan|requirement|item|activity|step|run|session|agent|device|member|result|finding|citation|dataset|source|uri|playbook|commit|release|deployment|document|file|path|check|approval|decision|handoff|claim|service_account):./;

/**
 * The trace start the reader typed, as a node reference: a work item of any kind (DLV-…, RS-…, T-…), a result, a
 * finding or a dataset version by its reference, a requirement (P-…#R4.3), a session, a release tag, a commit SHA or
 * a path. Null when the field is empty.
 */
export function traceRef(typed: string): string | null {
  const text = typed.trim();
  if (!text) return null;
  if (KNOWN.test(text)) return text;
  if (/^res_[0-9a-z]+$/i.test(text)) return `result:${text}`;
  if (/^(?!P-)[A-Z]{1,3}-[0-9a-z]{6,13}$/.test(text)) return `item:${text}`;
  if (/^[0-9a-f]{7,40}$/i.test(text)) return `commit:${text.toLowerCase()}`;
  if (/^P-[0-9a-z]+(#.+)?$/i.test(text)) return `plan:${text}`;
  if (/^ses_[0-9a-z]+$/i.test(text)) return `session:${text}`;
  if (/^v?\d+\.\d+(\.\d+)?([-+][\w.]+)?$/.test(text)) return `release:${text}`;
  return `path:${text.replace(/^\.?\//, '')}`;
}

/** What the reader typed for a reference, for "Tracing c3d4e5f…": the id without its kind. */
export function typedOf(ref: string): string {
  return refId(ref);
}

/** The person a restricted session acted for, from its on-behalf-of link, or null. */
export function restrictedOwner(page: TracePage, ref: string): string | null {
  const nodes = new Map([page.start, ...page.nodes].map((node) => [node.ref, node]));
  const link = page.edges.find((edge) => edge.from === ref && edge.relation === 'actedOnBehalfOf');
  const owner = link ? nodes.get(link.to) : null;
  return owner && owner.type === 'member' ? owner.label : null;
}

/** Kinds of record a result is built on, for "is built on 3 findings by Ana Ruiz and 1 result by Ben Okafor". */
const BUILT_ON = new Set<TraceNode['type']>(['finding', 'result', 'document', 'dataset', 'citation', 'source', 'uri', 'file']);
const PLURALS: Partial<Record<TraceNode['type'], string>> = {finding: 'findings', result: 'results', document: 'documents', dataset: 'dataset versions', citation: 'citations', source: 'sources', uri: 'pages', file: 'files'};

/** "3 findings by Ana Ruiz and 1 result by Ben Okafor": what the start uses, by kind and by whom; null when nothing. */
function builtOn(page: TracePage, nodes: ReadonlyMap<string, TraceNode>): string | null {
  const groups = new Map<TraceNode['type'], {count: number; by: Set<string>}>();
  for (const edge of page.edges) {
    if (edge.depth !== 1 || edge.from !== page.start.ref || (edge.relation !== 'used' && edge.relation !== 'baton:cites')) continue;
    const node = nodes.get(edge.to);
    if (!node || !BUILT_ON.has(node.type)) continue;
    const group = groups.get(node.type) ?? {count: 0, by: new Set<string>()};
    group.count++;
    if (node.attribution?.member) group.by.add(node.attribution.member.display_name);
    groups.set(node.type, group);
  }
  if (!groups.size) return null;
  const words = [...groups].map(([type, group]) => `${count(group.count, traceTypeWord(type).toLowerCase(), PLURALS[type])}${group.by.size ? ` by ${listOf([...group.by])}` : ''}`);
  return listOf(words);
}

/**
 * The trace in one sentence, from the records. A result, a document or a deliverable says what it is built on: "Work
 * item EU fee report is built on 3 findings by Ana Ruiz and 1 result by Ben Okafor." A commit says where it came from:
 * "Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75 “Refunds API”, made by Ana Ruiz with Claude Code on
 * ana-mbp, and was approved by Lea Park."
 */
export function traceAnswer(page: TracePage, maxDepth: number): string {
  const start = page.start;
  const subject = `${traceTypeWord(start.type)} ${start.label}`;
  const edges = page.edges.filter((edge) => edge.depth <= maxDepth);
  const nodes = new Map(page.nodes.map((node) => [node.ref, node]));
  const uses = builtOn(page, nodes);
  if (uses && start.type !== 'commit') return `${subject} is built on ${uses}.`;
  const reachable = new Set(edges.flatMap((edge) => [edge.from, edge.to]));
  const parts: string[] = [];
  const item = [...reachable].map((ref) => nodes.get(ref)).find((node): node is TraceNode => !!node && node.type === 'item' && node.ref !== start.ref);
  if (item) parts.push(`came from item ${refId(item.ref)} “${item.label}”`);
  const made = start.attribution;
  if (made?.member) {
    const where = made.agent || made.device ? ` ${actingWords(made.agent, made.device)}` : '';
    parts.push(`made by ${made.member.display_name}${where}`);
  }
  const approvals = edges
    .filter((edge) => edge.from === start.ref && edge.relation === 'baton:approves')
    .map((edge) => nodes.get(edge.to))
    .filter((node): node is TraceNode => !!node)
    .map((node) => node.attribution?.member?.display_name ?? node.label.split(',')[0]);
  if (approvals.length) parts.push(`was approved by ${listOf(approvals)}`);
  if (start.unattributed) return `${subject} was made outside baton: no session made it.${parts.length ? ` It ${parts.join(', ')}.` : ''}`;
  if (!parts.length) {
    const linked = new Set(edges.flatMap((edge) => [edge.from, edge.to]));
    linked.delete(start.ref);
    return linked.size ? `${subject} has ${count(linked.size, 'linked record')} within ${count(maxDepth, 'link')}.` : `${subject} has no linked records within ${count(maxDepth, 'link')}.`;
  }
  // "made by …" reads as a participle after the first clause; a closing "was approved by …" takes ", and".
  const last = parts[parts.length - 1];
  const sentence = parts.length > 1 && last.startsWith('was ') ? `${parts.slice(0, -1).join(', ')}, and ${last}` : parts.join(', ');
  return `${subject} ${sentence}.`;
}

/** Records the walk reached further than `followed` links from the start, which the outline leaves out. */
export function recordsBeyond(page: TracePage, followed: number): number {
  const near = new Set<string>([page.start.ref]);
  for (const edge of page.edges) if (edge.depth <= followed) near.add(edge.from).add(edge.to);
  const far = new Set<string>();
  for (const edge of page.edges) {
    if (edge.depth <= followed) continue;
    for (const ref of [edge.from, edge.to]) if (!near.has(ref)) far.add(ref);
  }
  return far.size;
}

/** The marks a result carries in its state: a changed or missing source, an input that changed since it ran. */
const MARKS: Record<string, ChipState> = {
  source_changed: {group: 'marks', state: 'sourceChanged'},
  source_missing: {group: 'marks', state: 'sourceMissing'},
  input_changed: {group: 'marks', state: 'inputChanged'},
};

/** The chip of a record on the trace: its mark when it carries one, otherwise the state of its kind. */
export function traceChip(node: TraceNode): ChipState | null {
  if (!node.state) return null;
  if (MARKS[node.state]) return MARKS[node.state];
  if (node.type === 'finding' || node.type === 'dataset' || node.type === 'citation') return chipFor('result', node.state);
  return chipFor(node.type, node.state);
}

/** The label of a chip, as the chip itself shows it. */
function chipLabel(chip: ChipState): string {
  if (chip.label) return chip.label;
  const group = STATES[chip.group as keyof typeof STATES] as Record<string, {label: string}> | undefined;
  return group?.[chip.state]?.label ?? chip.state;
}

const TYPE_ICONS: Partial<Record<TraceNode['type'], IconName>> = {
  item: 'list-checks',
  finding: 'text-quote',
  result: 'chart-column',
  dataset: 'database',
  document: 'file-type',
  uri: 'link',
  source: 'link',
  citation: 'quote',
  commit: 'git-commit-horizontal',
  session: 'bot',
  agent: 'bot',
  member: 'user',
  device: 'laptop',
  check: 'check',
  approval: 'badge-check',
  plan: 'file-text',
  requirement: 'file-text',
  activity: 'route',
  run: 'route',
  step: 'route',
  release: 'tag',
  handoff: 'handshake',
  claim: 'lock',
};

/** What the reader hears after a record's name: "used, Finding, Source changed, Self-reported". */
function described(entry: {relation: string | null; node: TraceNode}): string {
  const node = entry.node;
  const words = [entry.relation, traceTypeWord(node.type)];
  if (!node.restricted) {
    const chip = traceChip(node);
    if (chip) words.push(chipLabel(chip));
    if (node.unattributed) words.push('Unattributed');
    else {
      const trust = trustChip(node.attribution?.trust);
      if (trust) words.push(chipLabel(trust));
    }
  }
  return words.filter((word): word is string => !!word).join(', ');
}

/**
 * The walk as tree parts (the trace's card): the start with its kind before its name, each record after the link that
 * reaches it ("used", "cites", "made in"), a record reached twice once and then "shown above", and the records the
 * reader may not see counted, never named. Each part's id is its outline key.
 */
export function outlineParts(root: OutlineEntry): PartNode[] {
  const make = (entry: OutlineEntry, start: boolean): PartNode => {
    switch (entry.kind) {
      case 'hidden':
        return {id: entry.key, name: `${count(entry.count, 'linked record')} in a project you cannot see`, lead: entry.relation, quiet: true, hasChildren: false, description: entry.relation};
      case 'repeat':
        return {id: entry.key, name: entry.node.label, lead: entry.relation, icon: TYPE_ICONS[entry.node.type] ?? null, plain: true, tag: 'shown above', hasChildren: false, description: `${described(entry)}, shown above`};
      case 'node': {
        const children = entry.children.map((child) => make(child, false));
        return {
          id: entry.key,
          name: entry.node.label,
          lead: start ? null : entry.relation,
          type: start ? traceTypeWord(entry.node.type) : null,
          icon: TYPE_ICONS[entry.node.type] ?? null,
          plain: !start,
          hasChildren: children.length > 0,
          children,
          description: described(start ? {relation: null, node: entry.node} : entry),
        };
      }
    }
  };
  return [make(root, true)];
}

const RESULT_KINDS: Record<Result['kind'], string> = {
  commit: 'Commit',
  pull_request: 'Pull request',
  ci_run: 'CI run',
  release_tag: 'Release',
  deployment: 'Deployment',
  document_version: 'Document version',
  file: 'File',
  test_report: 'Test report',
  dataset_version: 'Dataset version',
  analysis: 'Analysis',
  finding: 'Finding',
  decision: 'Decision',
  report: 'Report',
  deck: 'Deck',
};

const RECENT_DAYS = 14;

/** A row of History's home: the result, its kind in words, and who made it. */
export interface ResultRow {
  readonly result: Result;
  /** "NL fees, finding": the result as people name it, then its kind; its natural key when its details name nothing. */
  readonly name: string;
  readonly kind: string;
  readonly by: string | null;
}

/** History's home (console.md, History): the results of the last 14 days, newest first. */
export function resultRows(results: readonly Result[], now: Date): ResultRow[] {
  const since = now.getTime() - RECENT_DAYS * 86_400_000;
  return results
    .filter((result) => Date.parse(result.recorded_at) >= since)
    .sort((a, b) => b.recorded_at.localeCompare(a.recorded_at) || a.id.localeCompare(b.id))
    .map((result) => {
      const who = result.attribution;
      const person = who?.member?.display_name ?? null;
      const agent = who?.agent ? (who.agent.label ?? null) : null;
      const kind = RESULT_KINDS[result.kind] ?? 'Result';
      // The Run view's rule (resultTitle): a finding by its topic, a report by its file; never an item id and path.
      const title = resultTitle(result);
      const name = title === result.natural_key ? title : `${title}, ${kind.toLowerCase()}`;
      return {result, name, kind, by: person ? (agent ? `${person} · ${agent}` : person) : null};
    });
}

/** "5 results in EU fee launch in the last 14 days"; across projects, "7 results across Acme in the last 14 days". */
export function resultsContext(rows: readonly ResultRow[], scope: string, across: boolean): string {
  if (!rows.length) return across ? `No results across ${scope} in the last 14 days` : `No results in ${scope} yet`;
  const n = rows.length;
  return `${n} ${n === 1 ? 'result' : 'results'} ${across ? 'across' : 'in'} ${scope} in the last 14 days`;
}
