import {count, parseMarkdown, type MdBlock, type MdInline, type Plan} from 'baton-ui';

export const KIND_LABELS: Record<Plan['kind'], string> = {plan: 'Plan', spec: 'Spec', spike: 'Spike', bugfix: 'Bug fix', adr: 'ADR', doc: 'Doc'};

/** The plan's state chip: its state, or Doc for a document, which has versions and no approval. */
export function planChipState(plan: Pick<Plan, 'kind' | 'state'>): 'draft' | 'approved' | 'superseded' | 'doc' {
  return plan.kind === 'doc' || !plan.state ? 'doc' : plan.state;
}

/** What the plan's state means, in words (R26.4). */
export function approvalLine(plan: Pick<Plan, 'kind' | 'state' | 'version' | 'approved_version' | 'approved_by' | 'superseded_by'>): string {
  if (plan.kind === 'doc' || !plan.state) return 'A doc has versions and no approval.';
  const by = plan.approved_by ? ` by ${plan.approved_by.display_name}` : '';
  if (plan.state === 'superseded') return plan.superseded_by ? `Superseded by ${plan.superseded_by}.` : 'Superseded.';
  if (plan.state === 'approved') return `Approved at version ${plan.approved_version ?? plan.version}${by}.`;
  if (plan.approved_version && plan.approved_version < plan.version) {
    return `Approved at version ${plan.approved_version}${by}. Version ${plan.version} changed the body, so it is a draft again.`;
  }
  return 'A draft: no version is approved yet.';
}

/** The plans page answer: "4 plans in Payments: 1 approved, 1 draft, 1 superseded and 1 doc." */
export function plansAnswer(plans: readonly Plan[], project: string, filtered: boolean): string {
  if (!plans.length) return filtered ? 'No plans match these filters.' : `No plans in ${project} yet.`;
  const tally = new Map<string, number>();
  for (const plan of plans) {
    const state = planChipState(plan);
    tally.set(state, (tally.get(state) ?? 0) + 1);
  }
  const words: Record<string, [string, string]> = {approved: ['approved', 'approved'], draft: ['draft', 'drafts'], superseded: ['superseded', 'superseded'], doc: ['doc', 'docs']};
  const parts = ['approved', 'draft', 'superseded', 'doc'].filter((state) => tally.has(state)).map((state) => count(tally.get(state)!, words[state][0], words[state][1]));
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0];
  return `${count(plans.length, 'plan')} in ${project}${filtered ? ' match' : ''}: ${list}.`;
}

export interface OutlineEntry {
  readonly id: string;
  readonly text: string;
  readonly level: number;
}

const plain = (nodes: readonly MdInline[]): string =>
  nodes
    .map((node) => {
      switch (node.kind) {
        case 'text':
        case 'code':
          return node.text;
        case 'br':
          return ' ';
        case 'anchor':
          return '';
        default:
          return plain(node.children);
      }
    })
    .join('');

/** The outline of a plan body: its headings with the ids bt-markdown gives them. */
export function planOutline(body: string): OutlineEntry[] {
  const blocks: MdBlock[] = parseMarkdown(body, 2);
  return blocks.filter((block) => block.kind === 'heading' && block.level <= 3).map((block) => {
    const heading = block as Extract<MdBlock, {kind: 'heading'}>;
    return {id: heading.id, text: plain(heading.children), level: heading.level};
  });
}

/** The first characters of a hash, for reading: "9a7def9e…". */
export function shortSha(sha: string): string {
  return sha.length > 8 ? `${sha.slice(0, 8)}…` : sha;
}
