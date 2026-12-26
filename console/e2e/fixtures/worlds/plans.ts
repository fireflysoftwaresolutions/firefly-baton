// Plans of Payments at the fixture moment: the Refunds redesign spec (version 5, a draft again after Lea Park
// approved version 4), a bug fix plan, a superseded plan and a doc. Test data only.
import type {JournalEntry, Plan, PlanAnchor, PlanRevision} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

const text = (person: Person, value: string) => ({text: value, author: ref(person)});
const byConsole = (person: Person, minutes: number) => ({
  member: ref(person),
  agent: {id: `agt_claude_code_${person}`, host_kind: 'claude-code', label: 'Claude Code'},
  device: {id: `dev_${person}_mbp`, name: `${person}-mbp`, kind: 'local' as const, platform: 'macOS 15'},
  session: {id: `ses_${person}_cc`, host_kind: 'claude-code', started_at: at(-44)},
  trust: 'device_hook' as const,
  at: at(minutes),
});

export const REFUNDS_SPEC = 'P-ii8hmdz02jjq';

const refundsBody = (version: number) => `# Refunds redesign

## Summary

Refunds today run through one 900-line handler. This spec splits it into three services: refund intake, currency
rules and webhook delivery, so each can be tested and released alone.

## Requirements

- R4 Refunds follow the original payment.
- R4.3 Refunds keep the original currency, even when the merchant's settlement currency differs.
- R4.4 A refund never exceeds the captured amount.
${version >= 5 ? '- R4.5 Partial refunds are allowed, each with its own reason.\n' : ''}
## Acceptance

- [x] AC-12 Refund amounts keep the original currency in every test currency.
- [ ] AC-13 Webhook retries are idempotent.

## Currencies

| Currency | Minor unit | Rounding | Settlement | Refund window | Webhook | Owner |
| --- | --- | --- | --- | --- | --- | --- |
| EUR | 2 | half even | EUR | 180 days | refund.created | Payments |
| JPY | 0 | half up, in the original currency, never converted for display | JPY | 180 days | refund.created | Payments |
| KWD | 3 | half even | USD | 90 days | refund.settled | Ledger |

## Retry rule

\`\`\`text
retry(refund) = backoff(attempt) with key = refund.id + ":" + attempt, at most 8 attempts over 24 hours
\`\`\`

See [the webhook guide](https://docs.acme.example/webhooks) for the delivery contract.
`;

export interface PlansWorld {
  plans: Plan[];
  bodies: Map<string, Map<number, string>>;
  revisions: Map<string, PlanRevision[]>;
  anchors: Map<string, PlanAnchor[]>;
  drift: JournalEntry[];
}

function plan(id: string, title: string, extra: Partial<Plan>): Plan {
  return {
    id,
    kind: 'plan',
    project: 'prj_payments',
    title,
    state: 'draft',
    version: 1,
    sha256: `${id.slice(2, 10)}e9a1c2d3f4`,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: at(-60),
    ...extra,
  };
}

export const LAUNCH_PLAN = 'P-ii8w0plan01';

const launchBody = `# EU fee launch plan

## Summary

Recommend an EU fee schedule to the pricing board by Jan 15. Ana leads the benchmarks from public sources and two
acquirer interviews, Ben sizes the volumes from \`sales.orders\`, Lea writes the report, and the Ledger team caps the
fees in the engine once the numbers hold.

## Scope

- Card-present and card-not-present fees for DE, FR, NL and ES.
- A fee cap per country in \`acme/fee-engine\`.
- Not in scope: interchange caps outside the EU.

## What done means

| Part | Done when | Who answers |
| --- | --- | --- |
| Benchmarks | Every finding has two current sources | Lea Park |
| Report | Sections 1 to 4 approved | Lea Park |
| Fee caps | Tests pass for DE and NL | Raj Mehta |

## Requirements

| Id | Requirement | Priority |
| --- | --- | --- |
| R1 | Each country's fee rests on two current public sources. | Must |
| **R2** | The report recommends one fee per country, with its range. | Must |
| R2.1 | The fee caps hold in the fee engine's tests for DE and NL. | Should |
`;

/** The launch plan's requirements, rows of its Requirements table (ADR 0056), as GET /v1/plans/{id}/anchors lists them. */
const LAUNCH_REQUIREMENTS: readonly [string, string][] = [
  ['R1', "Each country's fee rests on two current public sources."],
  ['R2', 'The report recommends one fee per country, with its range.'],
  ['R2.1', "The fee caps hold in the fee engine's tests for DE and NL."],
];

export function buildPlansWorld(): PlansWorld {
  const bodies = new Map<string, Map<number, string>>([
    [LAUNCH_PLAN, new Map([[4, launchBody]])],
    ['P-ii8w0deskres', new Map([[2, '# Market and desk research, EU\n\nThe public sources and the interviews behind the benchmarks.\n']])],
    ['P-ii8w0notes01', new Map([[3, '# Launch notes\n\nWhat the pricing board asked, and what we told them.\n']])],
    [REFUNDS_SPEC, new Map([1, 2, 3, 4, 5].map((version): [number, string] => [version, refundsBody(version)]))],
    ['P-ii8hy6i0cnzb', new Map([[1, '# Fee rounding\n\n## Cause\n\nJPY fees were rounded in EUR before the conversion.\n'], [2, '# Fee rounding\n\n## Cause\n\nJPY fees were rounded in EUR before the conversion.\n\n## Fix\n\n- R1 Round fees in the original currency.\n']])],
    ['P-ii8j2webhks', new Map([[3, '# Webhooks\n\nReplaced by the Refunds redesign spec.\n']])],
    ['P-ii8k3archdc', new Map([[2, '# Payments architecture\n\nThe services, their stores and how a payment moves between them.\n\n## Services\n\nIntake, currency rules, webhook delivery.\n']])],
  ]);
  const plans: Plan[] = [
    // EU fee launch first (D136): a plan with its work, a draft, and a document that holds no work.
    plan(LAUNCH_PLAN, 'EU fee launch plan', {
      project: 'prj_eu_fee_launch',
      state: 'approved',
      version: 4,
      approved_version: 4,
      approved_by: ref('raj'),
      approved_at: '2026-12-19T11:00:00Z',
      owner: ref('lea'),
      owner_active: true,
      // Lea answers for the launch plan's work unless an item names its own accountable (Raj's fee caps).
      settings: {open_to_take: false, default_accountable: ref('lea'), milestone: {id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open'}, version: 2},
      body: text('lea', launchBody),
      updated_at: at(-62),
    }),
    plan('P-ii8w0deskres', 'Market and desk research, EU', {project: 'prj_eu_fee_launch', state: 'draft', version: 2, owner: ref('ana'), owner_active: true, settings: {open_to_take: true, default_accountable: null, milestone: null, version: 1}, body: text('ana', bodies.get('P-ii8w0deskres')!.get(2)!), updated_at: '2026-12-20T15:00:00Z'}),
    plan('P-ii8w0notes01', 'Launch notes', {project: 'prj_eu_fee_launch', kind: 'doc', state: null, version: 3, owner: null, settings: null, body: text('lea', bodies.get('P-ii8w0notes01')!.get(3)!), updated_at: '2026-12-18T11:00:00Z'}),
    plan(REFUNDS_SPEC, 'Refunds redesign', {
      kind: 'spec',
      state: 'draft',
      version: 5,
      sha256: '9a7def9e1c2b3a4d5e6f',
      // As the server sends it: version 5 reset Lea's approval of version 4, which its revision names.
      approved_version: null,
      approved_by: null,
      path_hint: 'plans/2026-12-refunds-redesign.md',
      body: text('ana', refundsBody(5)),
      updated_at: at(-82),
    }),
    plan('P-ii8hy6i0cnzb', 'Fee rounding', {kind: 'bugfix', state: 'approved', version: 2, approved_version: 2, approved_by: ref('lea'), body: text('ben', bodies.get('P-ii8hy6i0cnzb')!.get(2)!), updated_at: '2026-12-19T15:00:00Z'}),
    plan('P-ii8j2webhks', 'Webhooks', {state: 'superseded', version: 3, superseded_by: REFUNDS_SPEC, body: text('ben', bodies.get('P-ii8j2webhks')!.get(3)!), updated_at: '2026-12-15T10:00:00Z'}),
    plan('P-ii8k3archdc', 'Payments architecture', {kind: 'doc', state: null, version: 2, body: text('lea', bodies.get('P-ii8k3archdc')!.get(2)!), updated_at: '2026-12-12T10:00:00Z'}),
  ];
  const reasons = ['First draft', 'Requirements for currencies', 'Retry rule', 'Ready for approval', 'Add partial refunds'];
  const revisions = new Map<string, PlanRevision[]>([
    [LAUNCH_PLAN, [4, 3, 2, 1].map((version) => ({version, sha256: `${version}c4e8`, body_changed: true, reason: text('lea', ['First draft', 'Benchmarks and volumes', 'Fee caps in the engine', 'Ready for the board'][version - 1]), attribution: byConsole('lea', -60 * 24 * (6 - version)), created_at: at(-60 * 24 * (6 - version))}))],
    [
      REFUNDS_SPEC,
      reasons
        .map((reason, index) => ({
          version: index + 1,
          sha256: `${index + 1}a7def9e1c2b3a4d5e6f`,
          body_changed: true,
          approval_reset_from: index === 4 ? 4 : null,
          reason: text(index === 3 ? 'lea' : 'ana', reason),
          attribution: byConsole(index === 3 ? 'lea' : 'ana', -82 - (4 - index) * 60 * 24),
          created_at: at(-82 - (4 - index) * 60 * 24),
        }))
        .reverse(),
    ],
    ['P-ii8hy6i0cnzb', [2, 1].map((version) => ({version, sha256: `${version}b2c3`, body_changed: true, reason: text('ben', version === 2 ? 'The fix' : 'The cause'), attribution: byConsole('ben', -60 * 48), created_at: at(-60 * 48)}))],
  ]);
  const anchors = new Map<string, PlanAnchor[]>([
    [LAUNCH_PLAN, LAUNCH_REQUIREMENTS.map(([anchor, heading]) => ({anchor, ref: `plan:${LAUNCH_PLAN}#${anchor}`, heading, first_version: 4}))],
    [
      REFUNDS_SPEC,
      ['R4', 'R4.3', 'R4.4', 'R4.5', 'AC-12', 'AC-13'].map((anchor) => ({anchor, ref: `plan:${REFUNDS_SPEC}#${anchor}`, heading: 'Requirements', first_version: anchor === 'R4.5' ? 5 : 2})),
    ],
  ]);
  const drift: JournalEntry[] = [
    {
      id: 'jre_drift_fee',
      chain: 'chn_payments',
      seq: 1201,
      type: 'plan.body_drift_detected',
      type_version: 1,
      recorded_at: at(-30),
      subject: {type: 'plan', id: 'P-ii8hy6i0cnzb'},
      project: 'prj_payments',
      attribution: byConsole('ben', -30),
      payload: {recorded_sha256: '2b2c3', received_sha256: 'ff01'} as never,
      texts: [],
      client: {outage: false},
      prev_hash: 'a1',
      hash: 'b2',
    },
  ];
  return {plans, bodies, revisions, anchors, drift};
}

/** The plans of the running fixture server. */
export const plansState: {world: PlansWorld} = {world: buildPlansWorld()};
