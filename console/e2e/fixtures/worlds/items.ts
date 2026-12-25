// Work items at the fixture moment (10:42:05), with their comments, changelog, activities, results and time. EU fee
// launch first: the board's cards open as items, and 3 Fees by country (DOC-ii8w0c3fbyxa) is Lea Park's section of
// the report, drafted by her Claude Cowork and waiting on Ben's EU fee volumes. Then Payments: Refunds API
// (T-ihu5cyodam75) is In progress, locked by Ana Ruiz on feat/refunds; Lea Park approved its commit c3d4e5f at 10:38.
// Test data only.
import type {
  AccountingTime,
  Activity,
  BoardCard,
  ChangelogEntry,
  Comment,
  Dependency,
  Label,
  Result,
  WorkItem,
} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {DEVICES, agentRef, at, members, ref, type Person} from '../world.ts';

/** The board's section of the report, as its item page reads it. */
export const FEES_SECTION = 'DOC-ii8w0c3fbyxa';
/** EU fee benchmarks, Ana's research item that follows the market research playbook. */
export const BENCHMARKS = 'RS-ii8vx2k4m9pq';
const launch = {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'};

/**
 * A card of the EU fee launch board as a work item, so each card opens its item page; 3 Fees by country carries the
 * description, criteria, roles and lock the design shows.
 */
/** The launch plan's items with an accountable of their own; the plan's work says the same (plan-work.ts). */
const OWN_ACCOUNTABLE: Partial<Record<string, Person>> = {'F-ii8w0f5tz7mo': 'raj', 'F-ii8w0fqy8nb2': 'raj'};
const ownAccountable = (id: string) => {
  const person = OWN_ACCOUNTABLE[id];
  return person ? ref(person) : null;
};

export function launchItem(card: BoardCard): WorkItem {
  const base: WorkItem = {
    id: card.id,
    type: card.type,
    project: launch,
    title: card.title,
    state: card.state,
    bucket: 'now',
    priority: card.priority,
    assignee: card.responsible ? {kind: card.responsible.kind === 'lane' ? 'agent' : card.responsible.kind, member: card.responsible.member, team: card.responsible.team, agent: card.responsible.agent} : null,
    due_date: card.due_date,
    milestone: card.milestone,
    plan: card.plan,
    // An item of the launch plan answers to the plan's default (Lea) unless it names its own, as Raj's fee caps do.
    accountable: ownAccountable(card.id),
    criteria: [],
    allowed_transitions: [],
    labels: [...card.labels],
    watching: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: at(-60),
    version: card.version,
  };
  if (card.id === BENCHMARKS) {
    // The flagship research item says what it is and when it is done (D511): its question, scope and own criterion.
    return {
      ...base,
      description: {
        context: text('ana', 'Desk research on EU card fees by country, for the Pricing proposal.'),
        question: text('ana', 'What do card and bank payments cost small merchants in Germany, France, the Netherlands, Italy and Spain?'),
        scope: text('ana', 'Small merchants, and the 2026 price lists of the largest acquirers.'),
      },
      criteria: [{text: text('ana', 'Every finding has at least one citation, and every citation passed a fact check'), checked: false}],
    };
  }
  if (card.id !== FEES_SECTION) return base;
  return {
    ...base,
    accountable: ref('lea'),
    consulted: [{kind: 'person', member: ref('ben'), team: null, agent: null}],
    informed: [{kind: 'person', member: ref('raj'), team: null, agent: null}],
    lock: {claim: 'clm_item_fees', holder: ref('lea'), linked_branch: null, lease_end: {at: '2026-12-21T17:12:00Z', seconds_remaining: 27_235}},
    description: {
      context: text('lea', 'The fees for card-present and card-not-present payments in DE, FR, NL and ES, each with its source and date, and the volume each fee applies to from Ben’s analysis.'),
    },
    criteria: [
      {text: text('lea', 'Every fee cites a source from 2025 or later'), checked: true},
      {text: text('lea', 'The volume table uses sales.orders v13'), checked: false},
    ],
    blocked_by_open: ['DAT-ii8w0d9kq2re'],
    version: 6,
    updated_at: at(-30),
  };
}

const payments = {id: 'prj_payments', key: 'acme/payments'};
const author = (person: Person) => ref(person);
const text = (person: Person, value: string) => ({text: value, author: author(person)});
const attribution = (person: Person, minutes: number, device = `${person}-mbp`) => ({
  member: ref(person),
  agent: {id: `agt_claude_code_${person}`, host_kind: 'claude-code', label: 'Claude Code'},
  device: {id: `dev_${person}_mbp`, name: device, kind: 'local' as const, platform: 'macOS 15'},
  session: {id: `ses_${person}_cc`, host_kind: 'claude-code', started_at: at(-44)},
  trust: 'device_hook' as const,
  at: at(minutes),
});
/** Each person's own agent for the results of EU fee launch: Ben's Codex, Ana's Claude in claude.ai, Lea's Cowork. */
const RESULT_AGENTS: Partial<Record<Person, ReturnType<typeof agentRef>>> = {
  ben: agentRef('ben-codex'),
  ana: agentRef('ana-claude'),
  lea: agentRef('lea-cowork'),
  cara: agentRef('cara-code'),
};
const inConsole = (person: Person, minutes: number) => ({
  member: ref(person),
  agent: null,
  device: {name: 'console', kind: 'web_console' as const},
  session: null,
  trust: 'console' as const,
  at: at(minutes),
});

function item(id: string, title: string, extra: Partial<WorkItem>): WorkItem {
  return {
    id,
    type: 'task',
    project: payments,
    title,
    state: 'ready',
    bucket: 'now',
    priority: 'normal',
    criteria: [],
    allowed_transitions: [],
    labels: [],
    watching: false,
    created_at: '2026-12-01T09:00:00Z',
    updated_at: at(-60),
    version: 3,
    ...extra,
  };
}

export const REFUNDS_ITEM = 'T-ihu5cyodam75';
export const RETRIES = 'T-ihu5d0wbrt12';
export const PARTIAL = 'T-ihu5d1prtl34';

export interface ItemsWorld {
  items: WorkItem[];
  comments: Comment[];
  changelog: Map<string, ChangelogEntry[]>;
  dependencies: Dependency[];
  activities: Activity[];
  results: Result[];
  labels: Label[];
  /** Minutes each person worked on each item, for the time privacy rule. */
  minutes: Map<string, Partial<Record<Person, number>>>;
}

export function buildItemsWorld(): ItemsWorld {
  const items: WorkItem[] = [
    item(REFUNDS_ITEM, 'Refunds API', {
      type: 'feature',
      state: 'in_progress',
      priority: 'high',
      assignee: {member: ref('ana')},
      lock: {claim: 'clm_item_refunds', holder: ref('ana'), linked_branch: 'feat/refunds', lease_end: {at: '2026-12-21T17:02:00Z', seconds_remaining: 26_635}},
      due_date: '2026-12-23',
      description: {
        context: text('ana', 'Refunds are a single 900-line handler that mixes currency rules, webhook delivery and retries.\nSplitting it lets each part be tested and changed alone.'),
        scope: text('ana', 'The refund API and its handler. The webhook queue is a separate item.'),
      },
      criteria: [
        {text: text('ana', 'Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)'), checked: true},
        {text: text('ana', 'Webhook retries are idempotent'), checked: false},
      ],
      estimate_minutes: 360,
      children_open: 2,
      blocked_by_open: [],
      labels: ['refunds', 'api'],
      initiative: {id: 'ini_refunds', slug: 'refunds-v2'},
      external_refs: ['github.com/acme/payments/issues/142'],
      links: [{kind: 'branch', ref: 'feat/refunds'}, {kind: 'plan', ref: 'P-ii8hmdz02jjq'}],
      allowed_transitions: ['submit', 'block', 'release'],
      version: 14,
      updated_at: at(-4),
    }),
    item(RETRIES, 'Refund webhook retries', {state: 'blocked', parent: REFUNDS_ITEM, assignee: {member: ref('ben')}, blocked_by_open: ['T-ihu5e4queu11'], labels: ['refunds']}),
    item(PARTIAL, 'Partial refunds', {state: 'ready', parent: REFUNDS_ITEM, labels: ['refunds']}),
    item('T-ihu6a2jpyr56', 'Fee rounding for JPY', {type: 'bug', state: 'in_review', assignee: {member: ref('ben')}, due_date: '2026-12-22', labels: ['fees']}),
    item('T-ihu6b3xpag78', 'Export paging', {
      state: 'in_progress',
      assignee: {member: ref('lea')},
      lock: {claim: 'clm_item_export', holder: ref('lea'), linked_branch: 'feat/export-paging', lease_end: {at: '2026-12-21T17:30:00Z', seconds_remaining: 28_315}},
      labels: ['api'],
    }),
    item('T-ihu5e4queu11', 'Webhook delivery queue', {bucket: 'next', state: 'ready', priority: 'high', assignee: {team: {id: 'team_payments', name: 'Payments'}}}),
    item('T-ihu7a1stmt22', 'Monthly statement PDF', {bucket: 'next', state: 'backlog', type: 'feature'}),
    item('T-ihu7b2kkrw33', 'Currency table for KRW', {bucket: 'next', state: 'ready', labels: ['currency']}),
    item('T-ihu7c3audt44', 'Audit export for refunds', {bucket: 'next', state: 'backlog', type: 'spike'}),
    item('T-ihu8a1chbk55', 'Chargeback disputes', {bucket: 'later', state: 'backlog', type: 'feature', priority: 'low'}),
    item('T-ihu8b2ledg66', 'Ledger reconciliation report', {bucket: 'later', state: 'backlog'}),
    item('T-ihu8c3mult77', 'Multi-currency payouts', {bucket: 'later', state: 'backlog', type: 'feature'}),
    item('T-ihu5c2cmig90', 'Currency table migration', {bucket: 'now', state: 'done', closed_at: '2026-12-20T15:40:00Z', closed_by: ref('lea'), assignee: {member: ref('ana')}, labels: ['currency']}),
    item('T-ihu4z9oldf88', 'Remove legacy refund flags', {bucket: 'later', state: 'canceled', closed_at: '2026-12-18T11:00:00Z', closed_by: ref('ana')}),
  ];
  const comments: Comment[] = [
    {
      id: 'cmt_fees_volumes',
      item: FEES_SECTION,
      text: text('ben', 'The NL volumes are in. @lea-park the table needs v13, not v12: 1,204 more orders.'),
      attribution: inConsole('ben', -(17 * 60 + 2)),
      mentions: [{member: ref('lea')}],
      created_at: '2026-12-20T15:40:00Z',
      deleted: false,
      version: 1,
    },
    {
      id: 'cmt_fees_wait',
      item: FEES_SECTION,
      text: text('lea', 'Thanks. Waiting for your v13 run before I paste the table.'),
      attribution: {member: ref('lea'), agent: agentRef('lea-cowork'), device: DEVICES['lea-claude'], session: null, trust: 'mcp_connector', at: at(-61)},
      mentions: [],
      created_at: at(-61),
      deleted: false,
      version: 1,
    },
    {
      id: 'cmt_jpy',
      item: REFUNDS_ITEM,
      text: text('ben', 'rounding differs for JPY, @ana-ruiz can you check?'),
      attribution: inConsole('ben', -(17 * 60 + 2)),
      mentions: [{member: ref('ana')}],
      created_at: '2026-12-20T15:40:00Z',
      deleted: false,
      version: 1,
    },
    {
      id: 'cmt_minor',
      item: REFUNDS_ITEM,
      text: text('ana', '@ben-okafor JPY has no minor unit. The split keeps the original currency, so the fix belongs in fee rounding.'),
      attribution: inConsole('ana', -97),
      mentions: [{member: ref('ben')}],
      created_at: at(-97),
      deleted: false,
      version: 1,
    },
    {
      id: 'cmt_approved',
      item: REFUNDS_ITEM,
      text: text('lea', 'Approved c3d4e5f against its 2 checks. @payments please read the partial refunds part of the plan.'),
      attribution: inConsole('lea', -4),
      mentions: [{team: 'Payments'}],
      created_at: at(-4),
      deleted: false,
      version: 1,
    },
  ];
  const entry = (version: number, minutes: number, person: Person, type: string, change: Record<string, unknown>, reason?: string): ChangelogEntry => ({
    version,
    at: at(minutes),
    attribution: person === 'lea' ? inConsole('lea', minutes) : attribution(person, minutes),
    type,
    change: change as never,
    reason: reason ? text(person, reason) : null,
    entry: `jre_${REFUNDS_ITEM}_${version}`,
  });
  /** The change as a sub-agent of its session made it: the attribution names the lane after the agent. */
  const withLane = (change: ChangelogEntry, label: string): ChangelogEntry => ({...change, attribution: {...change.attribution, lane: {id: 'lan_ana_refund_paths', label}}});
  const changelog = new Map<string, ChangelogEntry[]>([
    [
      REFUNDS_ITEM,
      [
        entry(14, -4, 'lea', 'item.changed', {changed: ['labels']}),
        // Ana's sub-agent made it, under a label longer than the line shows whole.
        withLane(entry(12, -44, 'ana', 'item.transitioned', {from: 'ready', to: 'in_progress'}, 'Starting the handler split'), 'Split the refund handler and check every partial refund path against the API contract'),
        entry(9, -60 * 20, 'lea', 'item.assigned', {changed: ['assignee']}),
        entry(1, -60 * 24 * 20, 'lea', 'item.created', {}),
      ],
    ],
  ]);
  const dependencies: Dependency[] = [
    {blocker: 'DAT-ii8w0d9kq2re', blocked: FEES_SECTION, blocker_state: 'in_progress', created_at: '2026-12-18T09:00:00Z'},
    {blocker: 'T-ihu5c2cmig90', blocked: REFUNDS_ITEM, blocker_state: 'done', created_at: '2026-12-10T09:00:00Z'},
    {blocker: 'T-ihu5e4queu11', blocked: RETRIES, blocker_state: 'ready', created_at: '2026-12-12T09:00:00Z'},
  ];
  const activities: Activity[] = [
    {id: 'act_fees_nl', session: 'ses_lea_cowork', item: FEES_SECTION, title: 'Drafting the NL row', state: 'running', started_at: at(-30)},
    {id: 'act_fees_de_fr', session: 'ses_lea_cowork', item: FEES_SECTION, title: 'DE and FR drafted', state: 'succeeded', started_at: at(-64), ended_at: at(-44), active_minutes: 20, results: ['res_fees_v4']},
    {id: 'act_split', session: 'ses_ana_cc', item: REFUNDS_ITEM, title: 'Split the refund handler', state: 'succeeded', started_at: at(-44), ended_at: at(-11), active_minutes: 30, results: ['res_c3d4e5f']},
    {id: 'act_ses_ana_cc', session: 'ses_ana_cc', item: REFUNDS_ITEM, title: 'Write tests', state: 'running', started_at: at(-11)},
  ];
  const results: Result[] = [
    {
      id: 'res_fees_v4',
      kind: 'document_version',
      natural_key: 'EU fee report.docx v4',
      run: null,
      source: 'reported',
      state: 'recorded',
      details: {},
      project: launch.id,
      activity: 'act_fees_de_fr',
      item: FEES_SECTION,
      attribution: {member: ref('lea'), agent: agentRef('lea-cowork'), device: DEVICES['lea-claude'], session: null, trust: 'mcp_connector', at: at(-44)},
      unattributed: false,
      recorded_at: at(-44),
      version: 1,
    },
    {
      id: 'res_c3d4e5f',
      kind: 'commit',
      natural_key: 'c3d4e5f',
      run: null,
      source: 'observed',
      state: 'approved',
      details: {repository: 'github.com/acme/payments', sha: 'c3d4e5f8a91b', branch: 'feat/refunds', paths_changed: 12},
      project: 'prj_payments',
      activity: 'act_split',
      item: REFUNDS_ITEM,
      attribution: attribution('ana', -12),
      unattributed: false,
      checks: [
        {id: 'chk_pytest', result: 'res_c3d4e5f', kind: 'tests', command: 'pytest packages/server', outcome: 'passed', output_sha256: '9f2c1e0a', ran_by: attribution('ana', -12), ran_at: at(-12)},
        {id: 'chk_ruff', result: 'res_c3d4e5f', kind: 'ci', command: 'ruff check .', outcome: 'passed', output_sha256: '1a2b3c4d', ran_by: attribution('ana', -12), ran_at: at(-12)},
      ],
      approvals: [
        {
          id: 'apr_c3d4e5f',
          target_kind: 'result',
          target: 'res_c3d4e5f',
          approver_wrote: {count: 0, inputs: []},
          verdict: 'approved',
          evidence: ['chk_pytest', 'chk_ruff'],
          approver: inConsole('lea', -4),
          self_approved_single_member: false,
          created_at: at(-4),
        },
      ],
      recorded_at: at(-12),
      version: 2,
    },
    // What EU fee launch produced in its last days, a mixed team's results (console.md, History).
    ...([
      ['res_orders_v13', 'dataset_version', 'sales.orders, version 13', 'ben', -2, 'recorded'],
      // A recheck of the DE fees after their source changed: named apart from step 5's first DE fees finding.
      ['res_de_fees', 'finding', 'DE fees recheck, finding', 'ana', -30, 'recorded'],
      ['res_summary', 'document_version', '1 Summary, EU fee report.docx', 'lea', -90, 'approved'],
      ['res_volumes', 'analysis', 'EU fee volumes, analysis', 'ben', -120, 'recorded'],
      ['res_7e8f9a0', 'commit', 'Commit 7e8f9a0, fee caps API docs', 'cara', -200, 'recorded'],
    ] as const).map(([id, kind, key, who, minutes, state]): Result => ({
      id,
      kind,
      natural_key: key,
      run: null,
      source: kind === 'commit' ? 'observed' : 'reported',
      state,
      details: {},
      project: launch.id,
      attribution: {...attribution(who, minutes), agent: RESULT_AGENTS[who] ?? null},
      unattributed: false,
      recorded_at: at(minutes),
      version: 1,
    })),
  ];
  const labels: Label[] = ['api', 'currency', 'fees', 'refunds'].map((name) => ({id: `lbl_${name}`, name}));
  const minutes = new Map<string, Partial<Record<Person, number>>>([[REFUNDS_ITEM, {ana: 80, ben: 25}]]);
  return {items, comments, changelog, dependencies, activities, results, labels, minutes};
}

/**
 * An item's spent_minutes as the server reads it to a reader (ADR 0058), without its days: the reader's own time, and
 * everyone's once at least 3 people worked on it, the reader among them; null when the item has time and none of it
 * counts for the reader; 0 when nobody worked on it.
 */
export function spentMinutes(world: ItemsWorld, item: string, reader: Person): number | null {
  const people = Object.entries(world.minutes.get(item) ?? {}) as [Person, number][];
  if (!people.length) return 0;
  const own = people.find(([person]) => person === reader)?.[1] ?? 0;
  if (own && people.length >= 3) return people.reduce((sum, [, value]) => sum + value, 0);
  return own || null;
}

/** The item total under the privacy rule: totals only with 3 people or more (R36.2). */
export function itemTime(world: ItemsWorld, item: string): AccountingTime {
  const people = Object.values(world.minutes.get(item) ?? {});
  const total = people.reduce((sum, value) => sum + (value ?? 0), 0);
  const base = {scope: {kind: 'item' as const, id: item}, from: '2026-12-01T00:00:00Z', to: at(0), contributors: people.length};
  return people.length >= 3 ? {...base, wall_minutes: total, agent_minutes: total} : {...base, suppressed: 'fewer than 3 people'};
}

/** The reader's own minutes, grouped by item. */
export function readerTime(world: ItemsWorld, reader: Person): AccountingTime {
  const groups = [...world.minutes.entries()].filter(([, people]) => people[reader]).map(([key, people]) => ({key, wall_minutes: people[reader] ?? 0, agent_minutes: people[reader] ?? 0}));
  return {scope: {kind: 'member', id: members[reader].id}, from: '2026-12-01T00:00:00Z', to: at(0), groups};
}

/** The items of the running fixture server, shared by the route modules that read them. */
export const itemsState: {world: ItemsWorld; watching: Set<string>} = {world: buildItemsWorld(), watching: new Set()};
