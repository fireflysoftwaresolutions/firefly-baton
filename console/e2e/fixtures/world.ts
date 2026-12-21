// The fixture world of the end-to-end flows and the visual captures: the design's fictional organization Acme at
// one moment, 2026-12-21 10:42:05 in Madrid. Test data only; it never ships in a build. Every record is typed by
// the generated contract types, so a contract change that breaks a fixture fails the type check.
import type {
  Claim,
  Decision,
  Handoff,
  HolderSummary,
  InboxItem,
  Me,
  Member,
  MemberRef,
  Meta,
  Organization,
  Policy,
  PolicyDocument,
  Project,
  Request,
  Session,
  Team,
} from '../../projects/baton-ui/src/lib/api/index.ts';

export const NOW = new Date('2026-12-21T09:42:05Z');
export const at = (minutes: number) => new Date(NOW.getTime() + minutes * 60_000).toISOString();
export const seconds = (minutes: number) => ({at: at(minutes), seconds_remaining: Math.round(minutes * 60)});

export const organization: Organization = {
  id: 'org_acme',
  slug: 'acme',
  name: 'Acme',
  default_team: 'team_payments',
  retention_months: 13,
  legal_hold: false,
  stale_end_minutes: 60,
  idle_after_minutes: 15,
  surfaces: {claude_connectors: true, chatgpt_app: false, api_tokens: true},
  version: 3,
};

const member = (id: string, name: string, role: Member['org_role'] = 'member'): Member => ({
  id,
  kind: 'person',
  status: 'active',
  org_role: role,
  display_name: name,
  email: `${name.split(' ')[0].toLowerCase()}@acme.example`,
  time_zone: 'Europe/Madrid',
  version: 1,
});

export const members = {
  ana: member('mbr_ana', 'Ana Ruiz'),
  ben: member('mbr_ben', 'Ben Okafor'),
  lea: member('mbr_lea', 'Lea Park', 'admin'),
  omar: member('mbr_omar', 'Omar Haddad', 'admin'),
  ida: member('mbr_ida', 'Ida Novak', 'auditor'),
  cara: member('mbr_cara', 'Cara Lind'),
};
export type Person = keyof typeof members;

/** The import placeholder the devkit import made for a name it could not match (fictional: ana@old-mac). */
export const placeholder: Member = {
  id: 'mbr_placeholder_ana',
  kind: 'placeholder',
  status: 'active',
  org_role: 'member',
  display_name: 'ana@old-mac',
  placeholder_identity: 'ana@old-mac',
  created_at: '2026-12-21T08:00:00Z',
  version: 1,
};
export const ref = (person: Person): MemberRef => ({id: members[person].id, display_name: members[person].display_name});

export const teams: Team[] = [
  {
    id: 'team_payments',
    name: 'Payments',
    archived: false,
    version: 1,
    members: [
      {member: ref('lea'), role: 'lead'},
      {member: ref('ana'), role: 'member'},
      {member: ref('ben'), role: 'member'},
    ],
  },
  {id: 'team_ledger', name: 'Ledger', archived: false, version: 1, members: [{member: ref('cara'), role: 'member'}]},
];

const project = (id: string, key: string, name: string, team: (typeof teams)[number], extra: Partial<Project> = {}): Project => ({
  id,
  key,
  name,
  team: {id: team.id, name: team.name},
  visibility: 'organization',
  status: 'active',
  priority: 'normal',
  tags: [],
  your_role: 'maintainer',
  version: 4,
  ...extra,
});

export function projects(reader: Person): Project[] {
  const role = (maintainers: Person[]): Project['your_role'] => (maintainers.includes(reader) ? 'maintainer' : reader === 'ida' ? 'viewer' : 'contributor');
  return [
    // A project without a repository comes first: baton coordinates any shared work, code is one kind of it.
    project('prj_fee_study', 'acme/fee-pricing', 'Fee pricing study', teams[0], {
      milestone: 'EU pricing proposal',
      due_date: '2027-01-15',
      your_role: role(['lea']),
      tags: ['research', 'data'],
    }),
    project('prj_payments', 'acme/payments', 'Payments', teams[0], {
      priority: 'high',
      milestone: 'Relay',
      due_date: '2027-01-30',
      your_role: role(['lea']),
      remote_url: 'https://github.com/acme/payments',
      default_branch: 'main',
    }),
    project('prj_ledger', 'acme/ledger', 'Ledger', teams[1], {your_role: role(['cara']), visibility: 'team'}),
    project('prj_website', 'acme/website', 'Website', teams[0], {status: 'archived', your_role: role(['lea'])}),
  ];
}

const device = (name: string, kind: 'local' | 'cloud' | 'connector' = 'local', platform = 'macOS 15') => ({id: `dev_${name.replace(/\W/g, '_')}`, name, kind, platform});
const agent = (host: string, label: string) => ({id: `agt_${host}_${label.replace(/\W/g, '')}`, host_kind: host, label});

interface SessionSeed {
  id: string;
  who: Person;
  host: 'claude_code' | 'codex' | 'claude';
  device: ReturnType<typeof device>;
  project: Project;
  state: Session['state'];
  branch: string | null;
  startedMinutesAgo: number;
  lastSeenSecondsAgo: number;
  activity?: string;
  status?: string;
  run?: string;
  trust?: Session['trust'];
  liveness?: Session['liveness'];
  hooks?: Session['hooks_state'];
  cap?: Session['enforcement_cap'];
  leaseMinutes?: number;
  /** The agent's own name when it is not the host's ("Claude Cowork"). */
  label?: string;
  /** The work item its activity is on. */
  item?: string;
}

function sessionOf(seed: SessionSeed, claims: number): Session {
  const host = seed.label ?? {claude_code: 'Claude Code', codex: 'Codex', claude: 'Claude'}[seed.host];
  return {
    id: seed.id,
    member: ref(seed.who),
    agent: agent(seed.host, host),
    device: seed.device,
    project: {id: seed.project.id, key: seed.project.key},
    host_kind: seed.host,
    hooks_state: seed.hooks ?? (seed.host === 'claude' ? 'none' : 'active'),
    liveness: seed.liveness ?? (seed.host === 'claude' ? 'calls' : 'heartbeat'),
    enforcement_cap: seed.cap ?? 'none',
    trust: seed.trust ?? (seed.host === 'claude' ? 'mcp_connector' : 'device_hook'),
    branch: seed.branch,
    state: seed.state,
    started_at: at(-seed.startedMinutesAgo),
    last_seen_at: new Date(NOW.getTime() - seed.lastSeenSecondsAgo * 1000).toISOString(),
    turn_started_at: seed.state === 'idle' ? at(-18) : at(-2),
    lease_end: seconds(seed.leaseMinutes ?? 10),
    current_activity: seed.activity
      ? {id: `act_${seed.id}`, session: seed.id, item: seed.item ?? 'T-ihu5cyodam75', title: seed.activity, state: 'running', started_at: at(-44)}
      : null,
    latest_status: seed.status ? {id: `stb_${seed.id}`, session: seed.id, project: seed.project.id, text: {text: seed.status, author: ref(seed.who)}, posted_at: at(-11)} : null,
    run: seed.run ? {id: `run_${seed.id}`, headline: seed.run} : null,
    ended_at: seed.state === 'ended' ? at(-seed.startedMinutesAgo + 30) : null,
    end_reason: seed.state === 'ended' ? 'closed' : null,
    lanes: [],
    claims_held: claims,
  };
}

export function holderOf(session: Session, reader: Person): HolderSummary {
  return {
    member: session.member ?? null,
    your_other_session: false,
    agent: session.agent,
    device: session.device,
    session: {id: session.id, host_kind: session.host_kind, started_at: session.started_at, state: session.state},
  };
}

interface ClaimSeed {
  id: string;
  session: string;
  patterns: string[];
  mode: Claim['mode'];
  state?: Claim['state'];
  leaseMinutes?: number;
  grantedMinutesAgo?: number;
  queueLength?: number;
  queuePosition?: number;
  reason?: string;
  token?: number;
  carriedBy?: string;
  /** A resource that is not a path of the Payments repository: a document part, a dataset, a named question. */
  resource?: Claim['resource'];
  /** The claim's lease follows a chat or Cowork session's calls (ADR 0040). */
  connector?: boolean;
}

export interface World {
  readonly reader: Person;
  readonly projects: Project[];
  readonly sessions: Session[];
  readonly claims: Claim[];
  readonly handoffs: Handoff[];
  readonly inbox: InboxItem[];
  readonly requests: Request[];
  readonly decisions: Decision[];
  readonly policies: Map<string, Policy>;
}

const policyDocument = (enforcement: PolicyDocument['enforcement']): PolicyDocument => ({
  kinds_needing_claims: ['path', 'item', 'named'],
  enforcement,
  lease_minutes: 10,
  max_hold_minutes: 480,
  wait_minutes: 30,
  lock_hours: 8,
  auto_claim: true,
  auto_mode: 'exclusive',
  exempt_paths: ['uv.lock', 'package-lock.json', '**/dist/**'],
  shared_paths: ['CHANGELOG.md'],
  fail: 'open',
  handoff_window_hours: 16,
  request_due_hours: 24,
  path_case: 'insensitive',
  store_quotes: false,
  connector_claim_lease_minutes: 70,
  approvals: {agent_approvals_for: [], single_member_self_approval: true, plan_approvers: 'maintainers'},
});

/** A fresh world for one scenario. Each call builds new records, so a test's changes never leak into the next. */
export function buildWorld(reader: Person = 'lea'): World {
  const visible = projects(reader);
  const study = visible.find((one) => one.id === 'prj_fee_study')!;
  const payments = visible.find((one) => one.id === 'prj_payments')!;
  const ledger = visible.find((one) => one.id === 'prj_ledger')!;
  const seeds: SessionSeed[] = [
    {
      id: 'ses_ben_cowork',
      who: 'ben',
      host: 'claude',
      label: 'Claude Cowork',
      device: device('Claude Cowork', 'connector', 'claude.ai'),
      project: study,
      state: 'active',
      branch: null,
      startedMinutesAgo: 50,
      lastSeenSecondsAgo: 40,
      activity: 'Fact check',
      item: 'RS-ii8vx2k4m9pq',
      run: 'EU fee benchmarks',
      status: '**Done:** fact checked 3 findings\n**Check:** ⚠ DE source changed, FR source gone\n**Next:** Ana rechecks DE and FR',
      leaseMinutes: 58,
    },
    {id: 'ses_lea_study', who: 'lea', host: 'claude', device: device('Claude', 'connector', 'claude.ai'), project: study, state: 'ended', branch: null, startedMinutesAgo: 120, lastSeenSecondsAgo: 5400},
    {
      id: 'ses_ana_cc',
      who: 'ana',
      host: 'claude_code',
      device: device('ana-mbp'),
      project: payments,
      state: 'active',
      branch: 'feat/refunds',
      startedMinutesAgo: 44,
      lastSeenSecondsAgo: 4,
      activity: 'Write tests',
      run: 'Refunds split',
      status: '**Done:** split the refund handler into three services\n**Check:** ✓ 48 tests pass\n**Next:** tests for partial refunds',
    },
    {id: 'ses_ana_codex', who: 'ana', host: 'codex', device: device('ana-mbp'), project: payments, state: 'idle', branch: 'feat/refunds', startedMinutesAgo: 40, lastSeenSecondsAgo: 20},
    {
      id: 'ses_ben',
      who: 'ben',
      host: 'codex',
      device: device('ben-xps', 'local', 'Windows 11'),
      project: payments,
      state: 'active',
      branch: 'feat/fees',
      startedMinutesAgo: 30,
      lastSeenSecondsAgo: 6,
      activity: 'Fee table migration',
      status: '**Done:** fee table migration\n**Next:** wait for src/api/users.py',
    },
    {
      id: 'ses_lea_cc',
      who: 'lea',
      host: 'claude_code',
      device: device('lea-mbp'),
      project: payments,
      state: 'active',
      branch: 'feat/export-paging',
      startedMinutesAgo: 25,
      lastSeenSecondsAgo: 3,
      activity: 'Page the ledger export',
      run: 'Ledger export paging',
      status: '**Done:** merged the fee rounding fix\n**Check:** ✓ 214 tests\n**Next:** refunds review with Ana',
    },
    {id: 'ses_lea', who: 'lea', host: 'claude', device: device('Claude', 'connector', 'claude.ai'), project: payments, state: 'active', branch: null, startedMinutesAgo: 12, lastSeenSecondsAgo: 30, activity: 'Reviewing the refunds plan'},
    {
      id: 'ses_cara',
      who: 'cara',
      host: 'claude_code',
      device: device('cara-web', 'cloud', 'Linux'),
      project: payments,
      state: 'stale',
      branch: 'fix/ledger-rounding',
      startedMinutesAgo: 90,
      lastSeenSecondsAgo: 540,
      cap: 'advise',
      trust: 'cloud_reported',
      leaseMinutes: 55 / 60,
    },
  ];
  const pricing = 'https://acme.sharepoint.com/sites/pricing';
  const claimSeeds: ClaimSeed[] = [
    // The study: a section of a document, a dataset partition, questions and a deck, held through Claude Cowork.
    {id: 'clm_ben_de', session: 'ses_ben_cowork', patterns: [], mode: 'exclusive', leaseMinutes: 58, grantedMinutesAgo: 30, token: 81, reason: 'fact check of the DE sources', connector: true, resource: {kind: 'doc_part', document: 'EU fee study.docx', uri: `${pricing}/EU fee study.docx`, part: {scheme: 'heading', path: ['Sources', 'DE'], label: 'Sources/DE'}, branches: '**'}},
    {id: 'clm_ben_orders', session: 'ses_ben_cowork', patterns: [], mode: 'shared', leaseMinutes: 58, grantedMinutesAgo: 28, token: 82, connector: true, resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value: 'EU'}]}, branches: '**'}},
    {id: 'clm_ben_fr', session: 'ses_ben_cowork', patterns: [], mode: 'intent', leaseMinutes: 58, grantedMinutesAgo: 20, token: 83, connector: true, resource: {kind: 'named', named: 'question:eu-fees-fr', branches: '**'}},
    {id: 'clm_ben_deck', session: 'ses_ben_cowork', patterns: [], mode: 'intent', leaseMinutes: 58, grantedMinutesAgo: 12, token: 84, connector: true, resource: {kind: 'doc', document: 'Pricing deck.pptx', uri: `${pricing}/Pricing deck.pptx`, branches: '**'}},
    {id: 'clm_lea_europe', session: 'ses_lea_study', patterns: [], mode: 'exclusive', leaseMinutes: 968, grantedMinutesAgo: 110, token: 79, reason: 'market sizing for Europe', carriedBy: 'hof_study', resource: {kind: 'doc_part', document: 'EU fee study.docx', uri: `${pricing}/EU fee study.docx`, part: {scheme: 'heading', path: ['Market sizing', 'Europe'], label: 'Market sizing/Europe'}, branches: '**'}},
    {id: 'clm_lea_question', session: 'ses_lea_study', patterns: [], mode: 'exclusive', leaseMinutes: 968, grantedMinutesAgo: 100, token: 80, carriedBy: 'hof_study', resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}},
    {id: 'clm_ana_api', session: 'ses_ana_cc', patterns: ['src/api/**'], mode: 'exclusive', leaseMinutes: 10, grantedMinutesAgo: 40, queueLength: 1, reason: 'refund refactor', token: 70, carriedBy: 'hof_refunds'},
    {id: 'clm_ana_docs', session: 'ses_ana_cc', patterns: ['docs/refunds.md'], mode: 'intent', leaseMinutes: 48, grantedMinutesAgo: 30, token: 71, carriedBy: 'hof_refunds'},
    {id: 'clm_ben_wait', session: 'ses_ben', patterns: ['src/api/users.py'], mode: 'exclusive', state: 'waiting', queuePosition: 1, reason: 'fee rounding needs the user lookup'},
    {id: 'clm_ben_sql', session: 'ses_ben', patterns: ['src/**/*.sql'], mode: 'exclusive', leaseMinutes: 28, grantedMinutesAgo: 25, token: 76, reason: 'fee table migration'},
    {id: 'clm_ben_billing', session: 'ses_ben', patterns: ['src/billing/'], mode: 'intent', leaseMinutes: 48, grantedMinutesAgo: 22, token: 77},
    {id: 'clm_ben_arch', session: 'ses_ben', patterns: ['docs/architecture.md'], mode: 'shared', leaseMinutes: 23, grantedMinutesAgo: 20, token: 73},
    {id: 'clm_lea_export', session: 'ses_lea_cc', patterns: ['src/ledger/export.py'], mode: 'exclusive', leaseMinutes: 13, grantedMinutesAgo: 20, token: 75, reason: 'export paging'},
    {id: 'clm_lea_arch', session: 'ses_lea', patterns: ['docs/architecture.md'], mode: 'shared', leaseMinutes: 23, grantedMinutesAgo: 10, token: 74},
    {id: 'clm_cara', session: 'ses_cara', patterns: ['src/ledger/rounding.py'], mode: 'exclusive', leaseMinutes: 55 / 60, grantedMinutesAgo: 80, token: 12},
    {id: 'clm_lea_cursor', session: 'ses_lea_cc', patterns: ['src/ledger/0043_export_cursor.sql'], mode: 'exclusive', state: 'denied', grantedMinutesAgo: 1},
  ];
  const held = (id: string) => claimSeeds.filter((seed) => seed.session === id && !seed.state).length;
  const sessions = seeds.map((seed) => sessionOf(seed, held(seed.id)));
  const byId = new Map(sessions.map((session) => [session.id, session]));
  const claims: Claim[] = claimSeeds.map((seed) => {
    const session = byId.get(seed.session)!;
    const waiting = seed.state === 'waiting';
    const source = 'github.com/acme/payments';
    return {
      id: seed.id,
      resource: seed.resource ?? {kind: 'path', patterns: seed.patterns, branches: '**', source},
      resource_key: seed.resource ? `${seed.resource.kind}:${seed.resource.document ?? seed.resource.named ?? seed.resource.dataset?.name}:${seed.resource.part?.label ?? ''}` : `path:${source}:${seed.patterns.join(',')}`,
      mode: seed.mode,
      state: seed.state ?? 'granted',
      lease_class: seed.connector ? 'connector' : 'session',
      holder: holderOf(session, reader),
      reason: seed.reason ? {text: seed.reason, author: session.member ?? null} : null,
      fencing_token: waiting || seed.state === 'denied' ? null : seed.token ?? null,
      granted_at: waiting || seed.state === 'denied' ? null : at(-(seed.grantedMinutesAgo ?? 10)),
      lease_end: waiting || seed.state === 'denied' ? null : seconds(seed.leaseMinutes ?? 10),
      hold_until: waiting || seed.state === 'denied' ? null : seconds(440),
      ended_at: seed.state === 'denied' ? at(-1) : null,
      queue_position: seed.queuePosition ?? null,
      queue_length: seed.queueLength ?? 0,
      wait_until: waiting ? at(18) : null,
      linked_branch: seed.resource ? null : session.branch ?? null,
      carried_by: seed.carriedBy ?? null,
      auto: false,
      project: session.project?.id ?? null,
    };
  });
  const anaSession = sessions.find((one) => one.id === 'ses_ana_cc')!;
  const leaStudy = sessions.find((one) => one.id === 'ses_lea_study')!;
  const handoffs: Handoff[] = [
    {
      id: 'hof_refunds',
      project: payments.id,
      sender: {member: ref('ana'), agent: anaSession.agent, device: anaSession.device, session: {id: anaSession.id, host_kind: anaSession.host_kind, started_at: anaSession.started_at}, trust: 'device_hook', at: at(-42)},
      sender_kind: 'session',
      receiver: {kind: 'member', member: ref('lea')},
      state: 'proposed',
      claims: claims.filter((claim) => claim.carried_by === 'hof_refunds'),
      items: ['T-ihu5cyodam75'],
      runs: ['run_ses_ana_cc'],
      context: {
        current_state: {text: 'The handler is split into three services; tests for partial refunds are half written.', author: ref('ana')},
        next_steps: {text: 'Finish the partial refund tests, then ask Ben about JPY rounding.', author: ref('ana')},
      },
      evidence: [],
      expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: Math.round((Date.parse('2026-12-22T01:00:00Z') - NOW.getTime()) / 1000)},
      created_at: at(-42),
      version: 1,
    },
    {
      // Lea hands the market sizing to Ben before her day ends; Ben's only live session there is Claude Cowork.
      id: 'hof_study',
      project: study.id,
      sender: {member: ref('lea'), agent: leaStudy.agent, device: leaStudy.device, session: {id: leaStudy.id, host_kind: leaStudy.host_kind, started_at: leaStudy.started_at}, trust: 'mcp_connector', at: at(-75)},
      sender_kind: 'session',
      receiver: {kind: 'member', member: ref('ben')},
      state: 'proposed',
      claims: claims.filter((claim) => claim.carried_by === 'hof_study'),
      items: [],
      runs: [],
      context: {
        current_state: {text: 'The Europe section has DE and NL drafted; FR waits for the new source.', author: ref('lea')},
        next_steps: {text: 'Answer question:eu-fees-de from sales.orders, then finish Market sizing/Europe.', author: ref('lea')},
      },
      evidence: [],
      expires_at: {at: '2026-12-22T00:50:00Z', seconds_remaining: Math.round((Date.parse('2026-12-22T00:50:00Z') - NOW.getTime()) / 1000)},
      created_at: at(-75),
      version: 1,
    },
  ];
  const inbox: InboxItem[] =
    reader === 'lea'
      ? [
          {id: 'inb_conflict', kind: 'contention', ref: 'claim:clm_lea_cursor', project: {id: payments.id, key: payments.key}, summary: 'Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor holds it, as part of src/**/*.sql, until 11:10.', created_at: at(-1), actions: ['open', 'done']},
          {id: 'inb_handoff', kind: 'handoff', ref: 'hof_refunds', project: {id: payments.id, key: payments.key}, summary: 'Ana Ruiz handed you “Refunds API” with 2 claims. It expires at 02:00 (in 15 h).', created_at: at(-42), actions: ['open', 'accept', 'decline']},
          {id: 'inb_request', kind: 'request', ref: 'req_cara_export', project: {id: payments.id, key: payments.key}, summary: 'Cara Lind asks you to hand over src/ledger/export.py. Due 12:00.', created_at: at(-20), actions: ['open', 'answer', 'decline']},
          {id: 'inb_decision', kind: 'decision', ref: 'dec_jpy', project: {id: payments.id, key: payments.key}, summary: 'Ben Okafor asks you to decide: round JPY refunds up or down? Due 17:00.', created_at: at(-15), actions: ['open', 'decide']},
          {id: 'inb_mention', kind: 'mention', ref: 'T-ihu5cyodam75#cmt_jpy', project: {id: payments.id, key: payments.key}, summary: 'Ben Okafor mentioned you in Refunds API.', created_at: at(-60), actions: ['open', 'done']},
        ]
      : [];
  const leaCc = sessions.find((one) => one.id === 'ses_lea_cc')!;
  const requests: Request[] =
    reader === 'lea'
      ? [
          {
            id: 'req_cara_export',
            kind: 'handoff',
            project: payments.id,
            subject: 'claim:clm_lea_export',
            from: {member: ref('cara'), agent: null, device: null, session: null, trust: 'console', at: at(-20)},
            to: {member: ref('lea')},
            text: {text: 'Could you hand src/ledger/export.py to me when you reach a stopping point?', author: ref('cara')},
            due_at: at(78),
            state: 'open',
            created_at: at(-20),
            version: 1,
          },
        ]
      : [];
  const decisions: Decision[] =
    reader === 'lea'
      ? [
          {
            id: 'dec_jpy',
            project: payments.id,
            question: {text: 'Round JPY refunds up or down?', author: ref('ben')},
            options: [
              {letter: 'A', text: 'Round half up'},
              {letter: 'B', text: 'Round half to even'},
            ],
            recommended: 'B',
            mode: 'guided',
            addressee: ref('lea'),
            state: 'open',
            automatic: false,
            created_at: at(-15),
            version: 1,
          },
        ]
      : [];
  void leaCc;
  const policies = new Map<string, Policy>([
    ['prj_payments', {project: 'prj_payments', version: 6, document: policyDocument('advise'), effective: policyDocument('advise'), overrides: [], created_at: '2026-12-18T09:00:00Z'}],
    ['prj_ledger', {project: 'prj_ledger', version: 2, document: policyDocument('enforce'), effective: policyDocument('enforce'), overrides: ['enforcement'], created_at: '2026-12-10T09:00:00Z'}],
  ]);
  return {reader, projects: visible, sessions, claims, handoffs, inbox, requests, decisions, policies};
}

/** The reader as GET /v1/me says: signed in recently, long ago (08:10), or just now after a step-up. */
export function meOf(reader: Person, signIn: 'recent' | 'old' | 'now' = 'recent'): Me {
  const admin = members[reader].org_role === 'admin';
  const signedInAt = signIn === 'old' ? '2026-12-21T07:10:00Z' : signIn === 'now' ? NOW.toISOString() : at(-10);
  const recentUntil = new Date(Date.parse(signedInAt) + 15 * 60_000).toISOString();
  const adminUntil = admin ? recentUntil : null;
  return {
    member: members[reader],
    organization,
    principal: {
      kind: 'console',
      scopes: ['read', 'claims', 'work', 'plans', 'ledger', 'handoffs', 'inbox', 'journal:read', ...(admin && signIn !== 'old' ? (['admin'] as const) : [])],
      signed_in_at: signedInAt,
      admin_until: adminUntil,
      recent_sign_in_until: recentUntil,
      session_expires_at: at(600),
      session_idle_expires_at: at(480),
    },
    csrf_token: 'csrf-fixture',
  };
}

export const meta: Meta = {
  service: 'firefly-baton',
  version: '26.12.0',
  api_versions: ['v1'],
  time: NOW.toISOString(),
  organization: {name: 'Acme', slug: 'acme'},
  auth: {
    oidc_issuer: 'https://id.acme.example/realms/acme',
    device_authorization_endpoint: '/v1/auth/device/code',
    console_login: '/auth/login',
    identity_provider_name: 'Acme ID',
  },
  limits: {patterns_per_claim: 32, paths_per_check: 500, waiters_per_resource: 50, page_max: 500},
};
