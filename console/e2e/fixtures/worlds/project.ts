// Payments' handoff note, sources and latest status at the fixture moment. Test data only.
import type {AuthoredText, Milestone, NoteSection, ProjectGrant, SourceBinding, StatusBlock} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

const attribution = (person: Person, when: string) => ({
  member: ref(person),
  agent: {id: `agt_claude_code_${person}`, host_kind: 'claude-code', label: 'Claude Code'},
  device: {id: `dev_${person}_mbp`, name: `${person}-mbp`, kind: 'local' as const, platform: 'macOS 15'},
  session: {id: `ses_${person}_cc`, host_kind: 'claude-code', started_at: when},
  trust: 'device_hook' as const,
  at: when,
});

const section = (key: NoteSection['section'], person: Person, version: number, when: string, text: string): NoteSection => ({
  section: key,
  text: {text, author: ref(person)},
  version,
  updated_at: when,
  updated_by: attribution(person, when),
});

export interface ProjectWorld {
  /** Notes by project id; a project without one has no handoff note yet. */
  notes: Map<string, NoteSection[]>;
  bindings: Map<string, SourceBinding[]>;
  latestStatus: Map<string, StatusBlock>;
  /** Milestones by project; EU fee launch counts its items from the work board's cards. */
  milestones: Map<string, Milestone[]>;
  /** Grants by project: people outside the owning team who may work in it (R58.8). */
  grants: Map<string, (ProjectGrant & {reason: AuthoredText})[]>;
}

const milestone = (id: string, project: {id: string; key: string}, name: string, due: string | null, extra: Partial<Milestone> = {}): Milestone => ({
  id,
  project,
  name,
  due_date: due,
  state: 'open',
  items_done: 0,
  items_total: 0,
  open_by_state: {backlog: 0, ready: 0, in_progress: 0, blocked: 0, in_review: 0},
  overdue_items: 0,
  created_at: '2026-12-02T09:00:00Z',
  version: 1,
  ...extra,
});
const launch = {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'};

export function buildProjectWorld(): ProjectWorld {
  return {
    milestones: new Map([
      [
        'prj_eu_fee_launch',
        [
          milestone('mst_pricing', launch, 'Pricing proposal', '2027-01-15', {description: {text: 'The EU fee schedule and the report the pricing board decides on, with benchmarks for DE, FR, NL and ES.', author: ref('lea')}}),
          milestone('mst_launch', launch, 'Public launch', '2027-02-02'),
          milestone('mst_board', launch, 'Board review', '2026-12-12', {state: 'done', items_done: 4, items_total: 4, closed_at: '2026-12-12T17:00:00Z'}),
        ],
      ],
    ]),
    grants: new Map([
      [
        'prj_eu_fee_launch',
        [
          {member: ref('cara'), role: 'contributor', granted_by: ref('lea'), granted_at: '2026-12-03T09:00:00Z', reason: {text: 'Caps the fees in the fee engine.', author: ref('lea')}},
          {member: ref('raj'), role: 'maintainer', granted_by: ref('omar'), granted_at: '2026-11-28T09:00:00Z', reason: {text: 'Owns the fee engine’s caps.', author: ref('omar')}},
        ],
      ],
    ]),
    notes: new Map([
      [
        'prj_eu_fee_launch',
        [
          section('current_state', 'ana', 7, at(-62), 'The benchmarks have DE and NL; FR waits for a current source, which Source review for FR fees covers. Ben recomputes volumes on sales.orders v13 before section 3 is final.'),
          section('decisions_gotchas', 'lea', 4, '2026-12-18T16:00:00Z', 'Quote every fee in euro with the date of its source.\nSection claims are advisory: an edit in Word is not stopped, so say in the chat before you edit a section someone holds.'),
          section('links', 'lea', 2, '2026-12-02T09:00:00Z', 'EU fee launch plan; the pricing board deck, in Pricing › Board.'),
        ],
      ],
      [
        'prj_payments',
        [
          section('purpose', 'lea', 3, '2026-11-30T10:00:00Z', 'Payments takes card payments for Acme’s shops: authorization, capture, refunds and fees.\nNarrowed to card payments in November; wallets moved to their own project.'),
          section('current_state', 'ana', 12, at(-62), 'The refunds split landed on feat/refunds: intake, currency rules and webhook delivery are separate services.\nTests for partial refunds are next. The fee rounding fix for JPY waits for review.'),
          section('decisions_gotchas', 'ben', 8, '2026-12-18T16:00:00Z', 'Refunds keep the original currency (R4.3); never convert for display.\nJPY has no minor unit: round fees in the original currency.\nThe webhook queue must stay idempotent by refund id and attempt.'),
          section('links', 'lea', 2, '2026-12-02T09:00:00Z', ''),
        ],
      ],
    ]),
    bindings: new Map([
      [
        'prj_eu_fee_launch',
        [
          {id: 'bnd_eu_pricing', project: 'prj_eu_fee_launch', source: {id: 'src_pricing', kind: 'documents', provider: 'sharepoint', normalized_url: 'acme.sharepoint.com/sites/pricing', display_url: 'Pricing', path_case: 'insensitive'}, path_prefix: '', created_at: '2026-12-02T09:00:00Z'},
          {id: 'bnd_eu_benchmarks', project: 'prj_eu_fee_launch', source: {id: 'src_benchmarks', kind: 'corpus', provider: 'other', normalized_url: 'corpus/eu-fee-benchmarks', display_url: 'EU fee benchmarks', corpus_version: 3}, path_prefix: '', created_at: '2026-12-02T09:00:00Z'},
          {id: 'bnd_eu_orders', project: 'prj_eu_fee_launch', source: {id: 'src_orders', kind: 'dataset', provider: 'bigquery', normalized_url: 'acme-analytics/sales.orders', display_url: 'sales.orders'}, path_prefix: '', created_at: '2026-12-02T09:00:00Z'},
          {id: 'bnd_eu_share', project: 'prj_eu_fee_launch', source: {id: 'src_share', kind: 'folder', provider: 'local', normalized_url: 'pricing-share', display_url: 'Pricing share'}, path_prefix: '', created_at: '2026-12-04T09:00:00Z'},
          {id: 'bnd_eu_engine', project: 'prj_eu_fee_launch', source: {id: 'github.com/acme/fee-engine', kind: 'git', provider: 'git', normalized_url: 'github.com/acme/fee-engine', display_url: 'acme/fee-engine'}, path_prefix: '', created_at: '2026-12-05T09:00:00Z'},
        ],
      ],
      [
        'prj_fee_study',
        [
          {id: 'bnd_pricing', project: 'prj_fee_study', source: {id: 'src_pricing', kind: 'documents', provider: 'sharepoint', normalized_url: 'acme.sharepoint.com/sites/pricing', display_url: 'Pricing'}, path_prefix: ''},
          {id: 'bnd_share', project: 'prj_fee_study', source: {id: 'src_share', kind: 'folder', provider: 'local', normalized_url: 'pricing-share', display_url: 'Pricing share'}, path_prefix: ''},
          {id: 'bnd_orders', project: 'prj_fee_study', source: {id: 'src_orders', kind: 'dataset', provider: 'postgresql', normalized_url: 'warehouse/sales.orders', display_url: 'sales.orders'}, path_prefix: ''},
        ],
      ],
      [
        'prj_payments',
        [
          {id: 'bnd_payments', project: 'prj_payments', source: {id: 'src_payments', kind: 'git', normalized_url: 'github.com/acme/payments', display_url: 'github.com/acme/payments'}, path_prefix: ''},
          {id: 'bnd_docs', project: 'prj_payments', source: {id: 'src_docs', kind: 'git', normalized_url: 'github.com/acme/payments-docs', display_url: 'github.com/acme/payments-docs'}, path_prefix: 'payments/'},
        ],
      ],
    ]),
    latestStatus: new Map([
      [
        'prj_payments',
        {
          id: 'stb_lea_cc',
          session: 'ses_lea_cc',
          project: 'prj_payments',
          text: {text: '**Done:** export paging returns a cursor on every list.\n**Check:** ✓ 214 tests\n**Next:** refunds review with Ana.', author: ref('lea')},
          posted_at: at(-12),
        },
      ],
    ]),
  };
}

/** The notes, sources and statuses of the running fixture server. */
export const projectState: {world: ProjectWorld} = {world: buildProjectWorld()};
