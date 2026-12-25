import {count, parseMarkdown, type MdBlock, type MdInline, type Plan, type PlanRevision} from 'baton-ui';

/** What a revision says of an approval: the version that reset one, and the version that approval covered. */
type ResetMark = Pick<PlanRevision, 'version' | 'approval_reset_from'>;

/** The plan's state chip: its state, or Doc for a document, which has versions and no approval. */
export function planChipState(plan: Pick<Plan, 'kind' | 'state'>): 'draft' | 'approved' | 'superseded' | 'doc' {
  return plan.kind === 'doc' || !plan.state ? 'doc' : plan.state;
}

/** What the plan's state means, in words (R26.4). */
export function approvalLine(plan: Pick<Plan, 'kind' | 'state' | 'version' | 'approved_version' | 'approved_by' | 'superseded_by'>, revisions: readonly ResetMark[] = []): string {
  if (plan.kind === 'doc' || !plan.state) return 'A doc has versions and no approval.';
  const by = plan.approved_by ? ` by ${plan.approved_by.display_name}` : '';
  if (plan.state === 'superseded') return plan.superseded_by ? `Superseded by ${plan.superseded_by}.` : 'Superseded.';
  if (plan.state === 'approved') return `Approved at version ${plan.approved_version ?? plan.version}${by}.`;
  const reset = approvalReset(plan, revisions);
  if (reset) return `A draft again: version ${reset.version} changed the text approved at version ${reset.approval_reset_from}, so it needs a new approval.`;
  return 'A draft: no version is approved yet.';
}

/**
 * The revision that made a draft of an approved plan: the newest one up to the version shown that reset an approval.
 * The server clears the approved version on that reset, and an approval after it would make the plan approved, so a
 * draft's newest reset is the one that holds (AC-101).
 */
export function approvalReset(plan: Pick<Plan, 'kind' | 'state' | 'version'>, revisions: readonly ResetMark[]): ResetMark | null {
  if (plan.kind === 'doc' || plan.state !== 'draft') return null;
  const resets = revisions.filter((revision) => revision.version <= plan.version && revision.approval_reset_from != null);
  return resets.reduce<ResetMark | null>((newest, revision) => (!newest || revision.version > newest.version ? revision : newest), null);
}

/** How much of a plan's work has someone on it. */
export interface Coverage {
  readonly units: number;
  readonly nobody: number;
}

/**
 * "3 plans in EU fee launch; 1 has work with nobody on it", or the plan that is a draft again after an approval: one
 * of ``reset``, the plans whose newest reset revision holds (approvalReset).
 */
export function plansContext(plans: readonly Plan[], project: string, coverage: ReadonlyMap<string, Coverage>, reset: ReadonlySet<string> = new Set()): string {
  if (!plans.length) return `${project} has no plans yet`;
  const base = `${count(plans.length, 'plan')} in ${project}`;
  const uncovered = plans.filter((plan) => (coverage.get(plan.id)?.nobody ?? 0) > 0).length;
  if (uncovered) return `${base}; ${uncovered} ${uncovered === 1 ? 'has' : 'have'} work with nobody on it`;
  const again = plans.find((plan) => plan.state === 'draft' && reset.has(plan.id));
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

/**
 * What a live change names that can tell which plan's work it changed (contracts/events.md). The stream names its
 * subject "plan:pln_…", "run:run_…", "step:stp_…" or "item:itm_…", and puts the payload under data, its ids as
 * TypeIDs. A plan's change or a distribution names the plan, and a move of work the plans the work left; a run started
 * in a plan names that plan; a step names itself, and its run when it is new; an item names only itself, and
 * its human id when the change created it.
 */
export interface LiveMention {
  /** Plans by their pln_ id. */
  readonly plans: readonly string[];
  /** Units as a plan's work names them: "step:stp_…". */
  readonly units: readonly string[];
  readonly runs: readonly string[];
  readonly item: {readonly id: string; readonly humanId: string | null; readonly created: boolean} | null;
}

export function liveMention(type: string, subject: string | undefined, data: unknown): LiveMention {
  const at = subject?.indexOf(':') ?? -1;
  const kind = subject && at > 0 ? subject.slice(0, at) : '';
  const id = subject && at > 0 ? subject.slice(at + 1) : '';
  const payload: Record<string, unknown> = (data as {payload?: Record<string, unknown>} | null)?.payload ?? {};
  const ids = (...values: unknown[]) => values.filter((value): value is string => typeof value === 'string' && value.length > 0);
  const none = {plans: [], units: [], runs: [], item: null};
  if (!id) return none;
  if (kind === 'plan') {
    const movedFrom = Array.isArray(payload['moved_from']) ? (payload['moved_from'] as {plan?: unknown}[]) : [];
    return {...none, plans: [id, ...ids(...movedFrom.map((move) => move?.plan))]};
  }
  if (kind === 'run') return {...none, plans: ids(payload['plan'])};
  if (kind === 'step') return {...none, units: [`step:${id}`], runs: ids(payload['run'])};
  if (kind === 'item') {
    const created = type === 'item.created';
    return {...none, item: {id, humanId: created ? (ids(payload['human_id'])[0] ?? null) : null, created}};
  }
  return none;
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
