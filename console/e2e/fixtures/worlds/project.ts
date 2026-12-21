// Payments' handoff note, sources and latest status at the fixture moment. Test data only.
import type {NoteSection, SourceBinding, StatusBlock} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

const attribution = (person: Person, when: string) => ({
  member: ref(person),
  agent: {id: `agt_claude_code_${person}`, host_kind: 'claude_code', label: 'Claude Code'},
  device: {id: `dev_${person}_mbp`, name: `${person}-mbp`, kind: 'local' as const, platform: 'macOS 15'},
  session: {id: `ses_${person}_cc`, host_kind: 'claude_code', started_at: when},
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
}

export function buildProjectWorld(): ProjectWorld {
  return {
    notes: new Map([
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
