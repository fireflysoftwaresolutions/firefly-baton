import {agentOnDevice, count, listOf, refId, traceTypeWord, type TraceNode, type TracePage} from 'baton-ui';

const KNOWN = /^(initiative|plan|requirement|item|activity|step|run|session|agent|device|member|result|commit|release|deployment|document|file|path|check|approval|decision|handoff|claim|service_account):./;

/**
 * The trace start the reader typed, as a node reference: a commit SHA, a path, an item, a requirement
 * (P-…#R4.3), a session or a release tag. Null when the field is empty.
 */
export function traceRef(typed: string): string | null {
  const text = typed.trim();
  if (!text) return null;
  if (KNOWN.test(text)) return text;
  if (/^[0-9a-f]{7,40}$/i.test(text)) return `commit:${text.toLowerCase()}`;
  if (/^T-[0-9a-z]+$/i.test(text)) return `item:${text}`;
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

/**
 * The trace in one sentence, from the records: "Commit c3d4e5f on feat/refunds came from item T-ihu5cyodam75
 * “Refunds API”, made by Ana Ruiz with Claude Code on ana-mbp, and was approved by Lea Park."
 */
export function traceAnswer(page: TracePage, maxDepth: number): string {
  const start = page.start;
  const subject = `${traceTypeWord(start.type)} ${start.label}`;
  const edges = page.edges.filter((edge) => edge.depth <= maxDepth);
  const nodes = new Map(page.nodes.map((node) => [node.ref, node]));
  const reachable = new Set(edges.flatMap((edge) => [edge.from, edge.to]));
  const parts: string[] = [];
  const item = [...reachable].map((ref) => nodes.get(ref)).find((node): node is TraceNode => !!node && node.type === 'item' && node.ref !== start.ref);
  if (item) parts.push(`came from item ${refId(item.ref)} “${item.label}”`);
  const made = start.attribution;
  if (made?.member) {
    const where = made.agent || made.device ? ` with ${agentOnDevice(made.agent, made.device)}` : '';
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
