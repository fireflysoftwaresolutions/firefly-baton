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

/** How much of a plan's work has someone on it. */
export interface Coverage {
  readonly units: number;
  readonly nobody: number;
}

/** "3 plans in EU fee launch; 1 has work with nobody on it", or the plan that is a draft again after an approval. */
export function plansContext(plans: readonly Plan[], project: string, coverage: ReadonlyMap<string, Coverage>): string {
  if (!plans.length) return `${project} has no plans yet`;
  const base = `${count(plans.length, 'plan')} in ${project}`;
  const uncovered = plans.filter((plan) => (coverage.get(plan.id)?.nobody ?? 0) > 0).length;
  if (uncovered) return `${base}; ${uncovered} ${uncovered === 1 ? 'has' : 'have'} work with nobody on it`;
  const again = plans.find((plan) => plan.state === 'draft' && !!plan.approved_version && plan.approved_version < plan.version);
  return again ? `${base}; ${again.title} is a draft again` : base;
}

/** The Who does what cell of a plan: "3 of 15 with nobody" in warning ink, "Everyone has their part", or why not. */
export function coverageWords(plan: Pick<Plan, 'kind' | 'state' | 'superseded_by'>, coverage: Coverage | undefined, successorTitle: string | null): {text: string; warn: boolean} {
  if (plan.kind === 'doc' || plan.kind === 'adr' || !plan.state) return {text: 'A document holds no work', warn: false};
  if (plan.state === 'superseded') return {text: `Moved to ${successorTitle ?? plan.superseded_by ?? 'a newer plan'}`, warn: false};
  if (!coverage) return {text: 'Not counted yet', warn: false};
  if (coverage.nobody) return {text: `${coverage.nobody} of ${coverage.units} with nobody`, warn: true};
  return {text: coverage.units ? 'Everyone has their part' : 'No work in it yet', warn: false};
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
