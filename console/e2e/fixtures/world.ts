// The fixture world of the end-to-end flows and the visual captures: the design's fictional organization Acme at
// one moment, 2026-12-21 10:42:05 in Madrid. Test data only; it never ships in a build. Every record is typed by
// the generated contract types, so a contract change that breaks a fixture fails the type check.
//
// EU fee launch, a mixed team's research, writing and data, leads every list and every flow that is not about code,
// and Fee pricing study has no repository at all. Payments, a repository, stays as the project the code flows need:
// path claims and their conflicts, branches, lessons anchored on files and commands, and a second project's lists.
import type {
  AgentRef,
  Claim,
  Decision,
  DeviceRef,
  Handoff,
  HolderSummary,
  InboxItem,
  Lane,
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
  WhoReport,
  SignInProviderRef,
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
  time_zone: 'Europe/Madrid',
  retention_months: 13,
  legal_hold: false,
  stale_end_minutes: 60,
  idle_after_minutes: 15,
  surfaces: {claude_connectors: true, chatgpt_app: false, api_tokens: true},
  surface_contact: {setting: 'nobody', text: null},
  version: 3,
};

const member = (id: string, name: string, role: Member['org_role'] = 'member', capabilities: string[] = []): Member => ({
  id,
  capabilities,
  kind: 'person',
  status: 'active',
  org_role: role,
  display_name: name,
  email: `${name.split(' ')[0].toLowerCase()}@acme.example`,
  time_zone: 'Europe/Madrid',
  version: 1,
});

export const members = {
  ana: member('mbr_ana', 'Ana Ruiz', 'member', ['research', 'writing', 'review']),
  ben: member('mbr_ben', 'Ben Okafor', 'member', ['data', 'software', 'review']),
  lea: member('mbr_lea', 'Lea Park', 'admin', ['writing', 'review']),
  omar: member('mbr_omar', 'Omar Haddad', 'admin'),
  ida: member('mbr_ida', 'Ida Novak', 'auditor'),
  cara: member('mbr_cara', 'Cara Lind', 'member', ['software']),
  // Raj is away until Jan 6; readers who share a team or a project with him see it (R59.7).
  raj: {...member('mbr_raj', 'Raj Mehta', 'member', ['software']), availability: {away: true, until: '2027-01-06', next: null}},
  tom: member('mbr_tom', 'Tom Nguyen', 'member', ['writing']),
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
      {member: ref('tom'), role: 'member'},
    ],
  },
  {
    id: 'team_ledger',
    name: 'Ledger',
    archived: false,
    version: 1,
    members: [
      {member: ref('cara'), role: 'lead'},
      {member: ref('raj'), role: 'member'},
    ],
  },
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
    // EU fee launch comes first (D136): a mixed team on a document, a corpus, a dataset, a folder and a repository.
    project('prj_eu_fee_launch', 'acme/eu-fee-launch', 'EU fee launch', teams[0], {
      milestone: 'Pricing proposal',
      due_date: '2027-01-15',
      your_role: role(['lea']),
      tags: ['research', 'writing', 'data', 'software'],
    }),
    // A project without a repository: baton coordinates any shared work, code is one kind of it.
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

/**
 * The machines and chat connectors agents run on, one per person and place; their ids match worlds/devices.ts. Lea's
 * lea-studio and Ana's ana-studio have run only their own CLI, so no agent runs on them (R46.9).
 */
export const DEVICES = {
  'lea-mbp': {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local', platform: 'macOS 15'},
  'lea-claude': {id: 'dev_claude_lea', name: 'Claude', kind: 'connector', platform: 'claude.ai'},
  'ana-mbp': {id: 'dev_ana_mbp', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
  'ana-claude': {id: 'dev_claude_ana', name: 'Claude', kind: 'connector', platform: 'claude.ai'},
  'ben-xps': {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local', platform: 'Windows 11'},
  'ben-claude': {id: 'dev_claude_ben', name: 'Claude', kind: 'connector', platform: 'Claude Desktop'},
  'ben-chatgpt': {id: 'dev_chatgpt_ben', name: 'ChatGPT', kind: 'connector', platform: 'chatgpt.com'},
  'tom-claude': {id: 'dev_claude_tom', name: 'Claude', kind: 'connector', platform: 'claude.ai'},
  'cara-web': {id: 'dev_cara_web', name: 'cara-web', kind: 'cloud', platform: 'Linux'},
} satisfies Record<string, DeviceRef>;

/**
 * An agent is one host acting for one person on one device or connector (R46.9, D528): its id says all three. The host
 * is the server's host kind (contracts/openapi.yaml, SessionStartRequest.host_kind), mcp:claude-ai for a Claude chat.
 */
const agentOn = (person: Person, host: string, device: DeviceRef, label: string) => ({
  id: `agt_${person}_${host.replace(/[^a-z0-9]+/g, '_')}_${device.id!.replace(/^dev_/, '')}`,
  member: ref(person),
  host_kind: host,
  label,
  device,
});

/**
 * Every agent of the fixture, named by its own label on every screen: Lea's chat agent is "Claude Cowork" in claude.ai
 * and in Cowork alike; Ana's chat agent is labelled only "Claude", so screens name it "Claude in claude.ai" (D284).
 */
export const AGENTS = {
  'lea-cowork': agentOn('lea', 'mcp:claude-ai', DEVICES['lea-claude'], 'Claude Cowork'),
  'lea-code': agentOn('lea', 'claude-code', DEVICES['lea-mbp'], 'Claude Code'),
  'ana-claude': agentOn('ana', 'mcp:claude-ai', DEVICES['ana-claude'], 'Claude'),
  'ana-code': agentOn('ana', 'claude-code', DEVICES['ana-mbp'], 'Claude Code'),
  'ana-codex': agentOn('ana', 'codex', DEVICES['ana-mbp'], 'Codex'),
  'ben-codex': agentOn('ben', 'codex', DEVICES['ben-xps'], 'Codex'),
  'ben-cowork': agentOn('ben', 'mcp:claude-ai', DEVICES['ben-claude'], 'Claude Cowork'),
  'ben-chatgpt': agentOn('ben', 'mcp:chatgpt', DEVICES['ben-chatgpt'], 'ChatGPT'),
  'tom-cowork': agentOn('tom', 'mcp:claude-ai', DEVICES['tom-claude'], 'Claude Cowork'),
  'cara-code': agentOn('cara', 'claude-code', DEVICES['cara-web'], 'Claude Code'),
} satisfies Record<string, AgentRef & {member: AgentRef['member']; device: DeviceRef}>;
export type AgentKey = keyof typeof AGENTS;

/** An agent as a record names it: its id, host and own label, with its device or connector. */
export const agentRef = (key: AgentKey): AgentRef => {
  const agent = AGENTS[key];
  return {id: agent.id, host_kind: agent.host_kind, label: agent.label, device: agent.device};
};

/** The steps live sessions run through a lane, with their run and its number of steps (R16.24, D547). */
export const RUNNING_STEPS: Record<string, NonNullable<WhoRow['run_step']>> = {
  stp_01jfb0q4z6x8n2m4k6h8g0s006: {run: {id: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1', goal: {text: 'EU fee benchmarks', author: ref('lea')}}, id: 'stp_01jfb0q4z6x8n2m4k6h8g0s006', number: 6, name: 'Fact check', of: 8, more: 0},
  stp_ses_ana_cc_3: {run: {id: 'run_ses_ana_cc', goal: {text: 'Refunds split', author: ref('ana')}}, id: 'stp_ses_ana_cc_3', number: 3, name: 'Write tests', of: 5, more: 0},
  stp_ses_lea_cc_2: {run: {id: 'run_ses_lea_cc', goal: {text: 'Ledger export paging', author: ref('lea')}}, id: 'stp_ses_lea_cc_2', number: 2, name: 'Page the ledger export', of: 4, more: 0},
};
type WhoRow = WhoReport['sessions'][number];

/** Steps a run skipped, which count in neither number of its progress line: EU fee benchmarks skipped two (worlds/runs.ts). */
const SKIPPED_STEPS: Record<string, number> = {run_01jfb0q4z6x8n2m4k6h8g0f2b1: 2};

/**
 * A run's progress line as the server's Run.headline writes it, from the step its sub-agent runs (RUNNING_STEPS): the
 * steps before it done, skipped steps counted in neither number, "2 of 5 steps · now 3. Write tests".
 */
export function runHeadline(runId: string): string {
  const running = Object.values(RUNNING_STEPS).find((step) => step.run.id === runId);
  if (!running) throw new Error(`The fixture world runs no step of ${runId}.`);
  const skipped = SKIPPED_STEPS[runId] ?? 0;
  return `${running.number - 1 - skipped} of ${running.of - skipped} steps${skipped ? ` · ${skipped} skipped` : ''} · now ${running.number}. ${running.name}`;
}

/** The run a session runs, as Session.run names it: by its goal, with its progress line (D997). */
const runOf = (id: string, goal: string): NonNullable<Session['run']> => ({id, goal, headline: runHeadline(id)});

/**
 * The step a session runs, as the who report names it (R16.24): a running step of its own project's run that one of its
 * lanes runs, the lowest-numbered when it runs more than one; null otherwise. Owning the run never names a step.
 */
export function runStepOf(session: Session): WhoRow['run_step'] {
  const steps = (session.lanes ?? [])
    .filter((lane) => !lane.ended_at && lane.step)
    .map((lane) => RUNNING_STEPS[lane.step!])
    .filter((step): step is NonNullable<WhoRow['run_step']> => !!step)
    .sort((a, b) => a.number - b.number);
  return steps.length ? {...steps[0], more: steps.length - 1} : null;
}

/**
 * The deprecated step words as the server fills them until D587: "6. Fact check", the running step of the run the
 * session owns, whoever runs it. Ana's chat owns EU fee benchmarks, so its row gets the words of the step that Ben's
 * Claude Cowork runs, with run_step null: a client reads them only from a server that sends no run_step at all.
 */
export function ownedRunStepWords(session: Session): string | null {
  const running = Object.values(RUNNING_STEPS)
    .filter((step) => step.run.id === session.run?.id)
    .sort((a, b) => a.number - b.number)[0];
  return running ? `${running.number}. ${running.name}` : null;
}

interface SessionSeed {
  id: string;
  who: Person;
  /** Which of the person's agents runs it: one host on one device or connector. */
  agent: AgentKey;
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
  /** Its sub-agents (lanes): a run step it runs (an stp_ id of RUNNING_STEPS, labelled by the step), or a sub-agent. */
  lanes?: (string | LaneSeed)[];
  /** The work item its activity is on. */
  item?: string;
  /** Where it works: a source and a part of it. */
  place?: Session['place'];
}

/** A sub-agent of a session: its label, the step it runs, its scope, when it started and how it ended. */
interface LaneSeed {
  label: string;
  step?: string;
  scope?: string[];
  startedMinutesAgo?: number;
  ended?: {minutesAgo: number; outcome: NonNullable<Lane['outcome']>};
}

function laneOf(seed: SessionSeed, lane: string | LaneSeed, index: number): Lane {
  const sub = typeof lane === 'string' ? {label: RUNNING_STEPS[lane]?.name ?? 'a lane', step: lane} : lane;
  return {
    id: `lan_${seed.id}_${index + 1}`,
    label: sub.label,
    agent_type: null,
    step: sub.step ?? null,
    scope_patterns: sub.scope ?? [],
    started_at: at(-(sub.startedMinutesAgo ?? 30)),
    ended_at: sub.ended ? at(-sub.ended.minutesAgo) : null,
    outcome: sub.ended?.outcome ?? null,
  };
}

/**
 * The surface a session runs on, by its host kind, as the server's surface_of names it (R46.5,
 * packages/server/src/baton_server/shared/kernel/surfaces.py): every chat through the Claude connector is claude.ai, in a
 * browser, Claude Desktop's chat or Cowork alike (D791, D1039); an MCP client baton cannot tell is an MCP client, and
 * any other host Other.
 */
const SURFACES: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  'claude-agent-sdk': 'Claude Agent SDK',
  'openai-agents-sdk': 'OpenAI Agents SDK',
  direct: 'API',
  'mcp:claude-ai': 'claude.ai',
  'mcp:claude-desktop': 'Claude Desktop',
  'mcp:chatgpt': 'ChatGPT',
  'mcp:vscode': 'VS Code',
  'mcp:claude-code': 'Claude Code',
  'mcp:codex': 'Codex',
};
const surfaceOf = (host_kind: string): string => SURFACES[host_kind] ?? (host_kind.startsWith('mcp:') ? 'MCP client' : 'Other');

function sessionOf(seed: SessionSeed, claims: number): Session {
  const agent = AGENTS[seed.agent];
  const chat = agent.device.kind === 'connector';
  return {
    id: seed.id,
    member: ref(seed.who),
    agent: agentRef(seed.agent),
    device: agent.device,
    project: {id: seed.project.id, key: seed.project.key},
    host_kind: agent.host_kind,
    hooks_state: seed.hooks ?? (chat ? 'none' : 'active'),
    liveness: seed.liveness ?? (chat ? 'calls' : 'heartbeat'),
    enforcement_cap: seed.cap ?? 'none',
    trust: seed.trust ?? (chat ? 'mcp_connector' : 'device_hook'),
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
    // The run the session owns: Ana's chat session owns EU fee benchmarks (worlds/runs.ts), so Live opens that run.
    // As on the server, the run is named by its goal; its headline is the progress line, never its name (D997).
    run: seed.run ? runOf(seed.run === 'EU fee benchmarks' ? 'run_01jfb0q4z6x8n2m4k6h8g0f2b1' : `run_${seed.id}`, seed.run) : null,
    ended_at: seed.state === 'ended' ? at(-seed.startedMinutesAgo + 30) : null,
    end_reason: seed.state === 'ended' ? 'closed' : null,
    lanes: (seed.lanes ?? []).map((lane, index) => laneOf(seed, lane, index)),
    claims_held: claims,
    place: seed.place ?? null,
    // As the server records them: how it detected the host, never an app, and the surface the host runs on.
    host_detected: chat ? 'declared' : 'payload',
    surface: surfaceOf(agent.host_kind),
  };
}

/**
 * The person herself, never an agent (host_kind direct, ADR 0017 decision 4, D726), as the server records her: the
 * reader's console sign-in, live and holding nothing, which the server starts at every sign-in (its direct record
 * carries no device); and Lea in a terminal on lea-mbp outside any agent, holding the launch checklist with the baton
 * CLI. listAgents never answers either record; Live lists only the second, which holds a claim.
 */
function directSessions(reader: Person, launch: Project, held: (id: string) => number): Session[] {
  const direct = {host_kind: 'direct', host_detected: 'declared', surface: 'API', hooks_state: 'none', liveness: 'calls', enforcement_cap: 'none', branch: null, state: 'active', current_activity: null, latest_status: null, run: null, ended_at: null, end_reason: null, place: null} as const;
  const signIn = consoleSignIn(reader);
  return [
    {
      ...direct,
      ...signIn,
      member: ref(reader),
      agent: {id: `agt_${reader}_direct`, host_kind: 'direct', label: '', device: null},
      device: {id: null, name: 'web console', kind: 'web_console', platform: null},
      project: null,
      trust: 'console',
      last_seen_at: new Date(NOW.getTime() - 5_000).toISOString(),
      turn_started_at: null,
      lease_end: seconds(30),
      lanes: [],
      claims_held: held(signIn.id),
    },
    {
      ...direct,
      id: 'ses_lea_terminal',
      member: ref('lea'),
      agent: {id: 'agt_lea_direct_lea_mbp', host_kind: 'direct', label: '', device: DEVICES['lea-mbp']},
      device: DEVICES['lea-mbp'],
      project: {id: launch.id, key: launch.key},
      trust: 'device_cli',
      started_at: at(-20),
      last_seen_at: new Date(NOW.getTime() - 60_000).toISOString(),
      turn_started_at: null,
      lease_end: seconds(10),
      lanes: [],
      claims_held: held('ses_lea_terminal'),
    },
  ];
}

export function holderOf(session: Session): HolderSummary {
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
  /** The claim's lease follows a chat's calls (ADR 0040). */
  connector?: boolean;
  /** The source of a path claim, when it is not the Payments repository. */
  source?: string;
  /** Advisory: baton keeps agents that ask from colliding, an edit made elsewhere is not stopped. */
  advisory?: boolean;
  /** When a waiting request asked. */
  requestedMinutesAgo?: number;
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
  const launch = visible.find((one) => one.id === 'prj_eu_fee_launch')!;
  const study = visible.find((one) => one.id === 'prj_fee_study')!;
  const payments = visible.find((one) => one.id === 'prj_payments')!;
  const place = (id: string, kind: 'git' | 'documents' | 'folder' | 'dataset' | 'corpus', name: string, part?: {kind: 'folder' | 'document' | 'section' | 'dataset' | 'branch'; label: string}): Session['place'] => ({
    source: {id, kind, name},
    part: part ?? null,
  });
  const seeds: SessionSeed[] = [
    // EU fee launch at 10:42: 5 people and 7 agents, one session each (AC-430): Lea 1, Ana 2, Ben 2, Tom 1 and Cara 1.
    {
      id: 'ses_lea_cowork',
      who: 'lea',
      agent: 'lea-cowork',
      project: launch,
      state: 'active',
      branch: null,
      startedMinutesAgo: 40,
      lastSeenSecondsAgo: 65,
      activity: 'Drafting 3 Fees by country',
      item: 'DLV-ii8vx3n5p7rs',
      place: place('src_pricing', 'documents', 'Pricing', {kind: 'document', label: 'EU fee report.docx'}),
      leaseMinutes: 59,
    },
    {
      // Ana's chat session owns the run; its own activity mentions step 6, which Ben's Claude Cowork runs (R16.24).
      id: 'ses_ana_claude',
      who: 'ana',
      agent: 'ana-claude',
      project: launch,
      state: 'active',
      branch: null,
      startedMinutesAgo: 70,
      lastSeenSecondsAgo: 1,
      activity: 'Rechecks DE and FR fees for step 6',
      item: 'RS-ii8vx2k4m9pq',
      run: 'EU fee benchmarks',
      place: place('src_benchmarks', 'corpus', 'EU fee benchmarks'),
      leaseMinutes: 48,
    },
    {
      id: 'ses_ana_drafts',
      who: 'ana',
      agent: 'ana-code',
      project: launch,
      state: 'idle',
      branch: null,
      startedMinutesAgo: 62,
      lastSeenSecondsAgo: 1080,
      place: place('src_share', 'folder', 'Pricing share', {kind: 'folder', label: 'drafts/'}),
    },
    {
      id: 'ses_ben_volumes',
      who: 'ben',
      agent: 'ben-codex',
      project: launch,
      state: 'active',
      branch: null,
      startedMinutesAgo: 44,
      lastSeenSecondsAgo: 4,
      activity: 'Recompute EU volumes on v13',
      item: 'AN-ii8vx4q6r8st',
      place: place('src_orders', 'dataset', 'acme-analytics', {kind: 'dataset', label: 'sales.orders'}),
      leaseMinutes: 59,
    },
    {
      // Ben's Claude Cowork runs step 6, which is given to it, through a lane; it holds nothing (R16.20's 7 claims).
      id: 'ses_ben_factcheck',
      who: 'ben',
      agent: 'ben-cowork',
      project: launch,
      state: 'active',
      branch: null,
      startedMinutesAgo: 36,
      lastSeenSecondsAgo: 8,
      activity: 'Fact check',
      item: 'RS-ii8vx2k4m9pq',
      lanes: ['stp_01jfb0q4z6x8n2m4k6h8g0s006'],
      place: place('src_benchmarks', 'corpus', 'EU fee benchmarks'),
      leaseMinutes: 58,
    },
    {
      // Tom's Claude Cowork stopped calling baton while it held the recommendation: the stuck claim of a writer.
      id: 'ses_tom_cowork',
      who: 'tom',
      agent: 'tom-cowork',
      project: launch,
      state: 'stale',
      branch: null,
      startedMinutesAgo: 70,
      lastSeenSecondsAgo: 780,
      place: place('src_pricing', 'documents', 'Pricing', {kind: 'document', label: 'EU fee report.docx'}),
      leaseMinutes: 8,
    },
    {
      id: 'ses_cara_caps',
      who: 'cara',
      agent: 'cara-code',
      project: launch,
      state: 'stale',
      branch: 'feat/eu-fee-caps',
      startedMinutesAgo: 95,
      lastSeenSecondsAgo: 540,
      cap: 'advise',
      trust: 'cloud_reported',
      place: place('src_fee_engine', 'git', 'acme/fee-engine', {kind: 'branch', label: 'feat/eu-fee-caps'}),
      leaseMinutes: 1,
    },
    {
      // The same agent in Fee pricing study: it records an activity on the item, and runs no step of the run (R54.12).
      id: 'ses_ben_cowork',
      who: 'ben',
      agent: 'ben-cowork',
      project: study,
      state: 'active',
      branch: null,
      startedMinutesAgo: 50,
      lastSeenSecondsAgo: 40,
      activity: 'Fact check',
      item: 'RS-ii8vx2k4m9pq',
      status: '**Done:** fact checked 3 findings\n**Check:** ⚠ DE source changed, FR source gone\n**Next:** Ana rechecks DE and FR',
      leaseMinutes: 58,
    },
    {id: 'ses_lea_study', who: 'lea', agent: 'lea-cowork', project: study, state: 'ended', branch: null, startedMinutesAgo: 120, lastSeenSecondsAgo: 5400},
    // Ben's ChatGPT updated the fee model sheet and waits, so the study's people work in Claude Cowork and ChatGPT
    // alike; his Claude Cowork is the latest chat he used, which a handoff to him picks first (R35.12).
    {
      id: 'ses_ben_sheet',
      who: 'ben',
      agent: 'ben-chatgpt',
      project: study,
      state: 'idle',
      branch: null,
      startedMinutesAgo: 34,
      lastSeenSecondsAgo: 240,
      activity: 'Update the EU volumes in the fee model',
      place: place('src_pricing', 'documents', 'Pricing', {kind: 'document', label: 'Fee model.xlsx'}),
      leaseMinutes: 52,
    },
    {
      id: 'ses_ana_cc',
      who: 'ana',
      agent: 'ana-code',
      project: payments,
      state: 'active',
      branch: 'feat/refunds',
      startedMinutesAgo: 44,
      lastSeenSecondsAgo: 4,
      activity: 'Write tests',
      run: 'Refunds split',
      // AC-469: its sub-agent "test writer" runs step 3 from inside this one session.
      lanes: [{label: 'test writer', step: 'stp_ses_ana_cc_3', startedMinutesAgo: 11}],
      status: '**Done:** split the refund handler into three services\n**Check:** ✓ 48 tests pass\n**Next:** tests for partial refunds',
    },
    {id: 'ses_ana_codex', who: 'ana', agent: 'ana-codex', project: payments, state: 'idle', branch: 'feat/refunds', startedMinutesAgo: 40, lastSeenSecondsAgo: 20},
    {
      id: 'ses_ben',
      who: 'ben',
      agent: 'ben-codex',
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
      agent: 'lea-code',
      project: payments,
      state: 'active',
      branch: 'feat/export-paging',
      startedMinutesAgo: 25,
      lastSeenSecondsAgo: 3,
      activity: 'Page the ledger export',
      run: 'Ledger export paging',
      // Many sub-agents: the one on step 2, then four more, one with a long label, and one that finished.
      lanes: [
        {label: 'export pager', step: 'stp_ses_lea_cc_2', startedMinutesAgo: 22},
        {label: 'docs writer', scope: ['docs/ledger/**', 'docs/api/**'], startedMinutesAgo: 9},
        {label: 'Review the ledger export paging plan against the refunds API contract and list every gap', startedMinutesAgo: 7},
        {label: 'rounding checker', startedMinutesAgo: 5},
        {label: 'fact finder', startedMinutesAgo: 14},
        {label: 'schema reader', startedMinutesAgo: 20, ended: {minutesAgo: 12, outcome: 'done'}},
      ],
      status: '**Done:** merged the fee rounding fix\n**Check:** ✓ 214 tests\n**Next:** refunds review with Ana',
    },
    // Lea's chat agent, labelled Claude Cowork, in a Claude chat: the same agent as her other chats, with the same name (AC-434).
    {id: 'ses_lea', who: 'lea', agent: 'lea-cowork', project: payments, state: 'active', branch: null, startedMinutesAgo: 12, lastSeenSecondsAgo: 30, activity: 'Reviewing the refunds plan'},
    {
      id: 'ses_cara',
      who: 'cara',
      agent: 'cara-code',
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
  const report = `${pricing}/EU fee report.docx`;
  const section = (heading: string): Claim['resource'] => ({kind: 'doc_part', document: 'EU fee report.docx', uri: report, part: {scheme: 'heading', path: [heading], label: heading}, branches: '**'});
  const claimSeeds: ClaimSeed[] = [
    // EU fee launch: 9 claims in 4 sources. Lea's Cowork holds two sections of the report and Ben waits for one.
    {id: 'clm_lea_market', session: 'ses_lea_cowork', patterns: [], mode: 'exclusive', leaseMinutes: 59, grantedMinutesAgo: 38, token: 91, connector: true, advisory: true, resource: section('2 Market size')},
    {id: 'clm_lea_fees', session: 'ses_lea_cowork', patterns: [], mode: 'exclusive', leaseMinutes: 59, grantedMinutesAgo: 30, token: 92, connector: true, advisory: true, queueLength: 1, resource: section('3 Fees by country')},
    {id: 'clm_ben_fees', session: 'ses_ben_volumes', patterns: [], mode: 'exclusive', state: 'waiting', queuePosition: 1, requestedMinutesAgo: 11, advisory: true, reason: 'Paste the EU volumes table into the fees section.', resource: section('3 Fees by country')},
    {id: 'clm_ben_orders_eu', session: 'ses_ben_volumes', patterns: [], mode: 'exclusive', leaseMinutes: 59, grantedMinutesAgo: 40, token: 93, advisory: true, resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders'}, branches: '**'}},
    {id: 'clm_ana_de', session: 'ses_ana_claude', patterns: [], mode: 'exclusive', leaseMinutes: 48, grantedMinutesAgo: 25, token: 94, connector: true, resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}},
    {id: 'clm_ana_topic', session: 'ses_ana_claude', patterns: [], mode: 'intent', leaseMinutes: 78, grantedMinutesAgo: 20, token: 95, connector: true, resource: {kind: 'named', named: 'topic:interchange-caps', branches: '**'}},
    // Lea herself in a terminal on lea-mbp, outside any agent, holds the launch checklist (host_kind direct, D726).
    {id: 'clm_lea_checklist', session: 'ses_lea_terminal', patterns: [], mode: 'exclusive', leaseMinutes: 120, grantedMinutesAgo: 15, token: 96, advisory: true, resource: {kind: 'doc', document: 'Launch checklist.docx', uri: `${pricing}/Launch checklist.docx`, branches: '**'}},
    {id: 'clm_tom_reco', session: 'ses_tom_cowork', patterns: [], mode: 'exclusive', leaseMinutes: 8, grantedMinutesAgo: 55, token: 97, connector: true, advisory: true, reason: 'Draft the recommendation.', resource: section('4 Recommendation')},
    {id: 'clm_cara_caps', session: 'ses_cara_caps', patterns: ['src/fees/caps/**'], mode: 'exclusive', leaseMinutes: 1, grantedMinutesAgo: 90, token: 15, source: 'github.com/acme/fee-engine'},

    // The study: a section of a document, a dataset partition, questions and a deck, held through Claude Cowork.
    {id: 'clm_ben_de', session: 'ses_ben_cowork', patterns: [], mode: 'exclusive', leaseMinutes: 58, grantedMinutesAgo: 30, token: 81, reason: 'fact check of the DE sources', connector: true, resource: {kind: 'doc_part', document: 'EU fee study.docx', uri: `${pricing}/EU fee study.docx`, part: {scheme: 'heading', path: ['Sources', 'DE'], label: 'Sources/DE'}, branches: '**'}},
    {id: 'clm_ben_orders', session: 'ses_ben_cowork', patterns: [], mode: 'shared', leaseMinutes: 58, grantedMinutesAgo: 28, token: 82, connector: true, resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value: 'EU'}]}, branches: '**'}},
    {id: 'clm_ben_fr', session: 'ses_ben_cowork', patterns: [], mode: 'intent', leaseMinutes: 58, grantedMinutesAgo: 20, token: 83, connector: true, resource: {kind: 'named', named: 'question:eu-fees-fr', branches: '**'}},
    {id: 'clm_ben_deck', session: 'ses_ben_cowork', patterns: [], mode: 'intent', leaseMinutes: 58, grantedMinutesAgo: 12, token: 84, connector: true, resource: {kind: 'doc', document: 'Pricing deck.pptx', uri: `${pricing}/Pricing deck.pptx`, branches: '**'}},
    {id: 'clm_ben_sheet', session: 'ses_ben_sheet', patterns: [], mode: 'exclusive', leaseMinutes: 52, grantedMinutesAgo: 30, token: 85, reason: 'Update the EU volumes in the fee model.', connector: true, resource: {kind: 'doc', document: 'Fee model.xlsx', uri: `${pricing}/sheets/Fee model.xlsx`, branches: '**'}},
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
  const sessions = [...seeds.map((seed) => sessionOf(seed, held(seed.id))), ...directSessions(reader, launch, held)];
  const byId = new Map(sessions.map((session) => [session.id, session]));
  const claims: Claim[] = claimSeeds.map((seed) => {
    const session = byId.get(seed.session)!;
    const waiting = seed.state === 'waiting';
    const source = seed.source ?? 'github.com/acme/payments';
    return {
      id: seed.id,
      resource: seed.resource ?? {kind: 'path', patterns: seed.patterns, branches: '**', source},
      resource_key: seed.resource ? `${seed.resource.kind}:${seed.resource.document ?? seed.resource.named ?? seed.resource.dataset?.name}:${seed.resource.part?.label ?? ''}` : `path:${source}:${seed.patterns.join(',')}`,
      mode: seed.mode,
      state: seed.state ?? 'granted',
      lease_class: seed.connector ? 'connector' : 'session',
      holder: holderOf(session),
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
      requested_at: waiting && seed.requestedMinutesAgo ? at(-seed.requestedMinutesAgo) : null,
      ...(seed.advisory ? {enforcement: 'advisory' as const} : {}),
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
          {id: 'inb_eu_request', kind: 'request', ref: 'req_ben_fees', project: {id: launch.id, key: launch.key}, summary: 'Ben Okafor waits for 3 Fees by country of EU fee report.docx, first in line since 10:31.', created_at: at(-11), actions: ['open', 'answer', 'decline']},
          {id: 'inb_eu_approval', kind: 'approval', ref: 'res_desk_research', project: {id: launch.id, key: launch.key}, summary: 'Approve step 5, desk research', created_at: at(-24), ends_at: '2026-12-21T16:00:00Z', actions: ['open', 'done']},
          {id: 'inb_eu_take', kind: 'request', ref: 'req_01jfb0q4z6x8n2m4k6h8g0take1', project: {id: launch.id, key: launch.key}, summary: 'Asked to take Source review for FR fees', created_at: at(-30), actions: ['open', 'accept', 'decline']},
          {id: 'inb_eu_decision', kind: 'decision', ref: 'dec_nl', project: {id: launch.id, key: launch.key}, summary: 'Ana Ruiz asks you to decide: include NL in the summary?', created_at: at(-32), actions: ['open', 'decide']},
          {id: 'inb_conflict', kind: 'contention', ref: 'claim:clm_lea_cursor', project: {id: payments.id, key: payments.key}, summary: 'Your Claude Code session on lea-mbp asked for src/ledger/0043_export_cursor.sql. Ben Okafor holds it, as part of src/**/*.sql, until 11:10.', created_at: at(-1), actions: ['open', 'done']},
          {id: 'inb_handoff', kind: 'handoff', ref: 'hof_refunds', project: {id: payments.id, key: payments.key}, summary: 'Ana Ruiz handed you “Refunds API” with 2 claims.', created_at: at(-42), actions: ['open', 'accept', 'decline']},
          {id: 'inb_request', kind: 'request', ref: 'req_cara_export', project: {id: payments.id, key: payments.key}, summary: 'Cara Lind asks you to hand over src/ledger/export.py.', created_at: at(-20), actions: ['open', 'answer', 'decline']},
          {id: 'inb_decision', kind: 'decision', ref: 'dec_jpy', project: {id: payments.id, key: payments.key}, summary: 'Ben Okafor asks you to decide: round JPY refunds up or down?', created_at: at(-15), ends_at: '2026-12-21T16:00:00Z', actions: ['open', 'decide']},
          {id: 'inb_mention', kind: 'mention', ref: 'T-ihu5cyodam75#cmt_jpy', project: {id: payments.id, key: payments.key}, summary: 'Ben Okafor mentioned you in Refunds API.', created_at: at(-60), actions: ['open', 'done']},
        ]
      : [];
  const leaCc = sessions.find((one) => one.id === 'ses_lea_cc')!;
  const requests: Request[] =
    reader === 'lea'
      ? [
          {
            id: 'req_ben_fees',
            kind: 'handoff',
            project: launch.id,
            subject: 'claim:clm_lea_fees',
            run: null,
            from: {member: ref('ben'), agent: agentRef('ben-codex'), device: DEVICES['ben-xps'], session: {id: 'ses_ben_volumes', host_kind: 'codex', started_at: at(-44)}, trust: 'device_hook', at: at(-11)},
            to: {member: ref('lea')},
            text: {text: 'Paste the EU volumes table into the fees section.', author: ref('ben')},
            due_at: at(78),
            state: 'open',
            created_at: at(-11),
            version: 1,
          },
          {
            id: 'req_cara_export',
            kind: 'handoff',
            project: payments.id,
            subject: 'claim:clm_lea_export',
            run: null,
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
            id: 'dec_nl',
            project: launch.id,
            question: {text: 'Include NL in the summary? NL fees passed the fact check, but its source is from 2024.', author: ref('ana')},
            options: [
              {letter: 'A', text: 'Include NL with a note on the source', author: ref('ana')},
              {letter: 'B', text: 'Leave NL out until the 2026 source is in', author: ref('ana')},
            ],
            recommended: 'A',
            mode: 'guided',
            addressee: ref('lea'),
            state: 'open',
            automatic: false,
            due_at: null,
            created_at: at(-32),
            version: 1,
          },
          {
            id: 'dec_jpy',
            project: payments.id,
            question: {text: 'Round JPY refunds up or down?', author: ref('ben')},
            options: [
              {letter: 'A', text: 'Round half up', author: ref('ben')},
              {letter: 'B', text: 'Round half to even', author: ref('ben')},
            ],
            recommended: 'B',
            mode: 'guided',
            addressee: ref('lea'),
            state: 'open',
            automatic: false,
            // Its inbox item ends at the same time (worlds/inbox.ts).
            due_at: '2026-12-21T16:00:00Z',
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

/**
 * The scenario research-handoff: before her day ends, Ana hands Lea the desk research of EU fee benchmarks from her
 * Claude chat, with her claims on its two questions and the run she owns. It is the newest of what waits for Lea, so
 * her inbox lists it first, beside Ana's handoff of Refunds API.
 */
export function handOverResearch(world: World): void {
  if (world.reader !== 'lea') return;
  const ana = world.sessions.find((one) => one.id === 'ses_ana_claude');
  if (!ana) return;
  const claims = world.claims.filter((claim) => claim.id === 'clm_ana_de' || claim.id === 'clm_ana_topic');
  for (const claim of claims) claim.carried_by = 'hof_benchmarks';
  world.handoffs.push({
    id: 'hof_benchmarks',
    project: 'prj_eu_fee_launch',
    sender: {member: ref('ana'), agent: ana.agent, device: ana.device, session: {id: ana.id, host_kind: ana.host_kind, started_at: ana.started_at}, trust: 'mcp_connector', at: at(-6)},
    sender_kind: 'session',
    receiver: {kind: 'member', member: ref('lea')},
    state: 'proposed',
    claims,
    items: ['RS-ii8vx2k4m9pq'],
    runs: ['run_01jfb0q4z6x8n2m4k6h8g0f2b1'],
    context: {
      current_state: {text: 'Step 6 checked the findings: NL passed, the DE source changed since Dec 19, and the FR source is gone.', author: ref('ana')},
      next_steps: {text: 'Recheck DE against its new source and find a 2026 source for FR before the review step.', author: ref('ana')},
    },
    evidence: [],
    expires_at: seconds(16 * 60 - 6),
    created_at: at(-6),
    version: 1,
  });
  world.inbox.push({id: 'inb_research_handoff', kind: 'handoff', ref: 'hof_benchmarks', project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}, summary: 'Ana Ruiz handed you “EU fee benchmarks” with 2 claims.', created_at: at(-6), actions: ['open', 'accept', 'decline']});
}

/**
 * How the reader's console session signed in, which the organization's sign-in area sets per scenario: through the
 * deployment's provider (Acme ID) or the organization's own, a break-glass session, and what GET /v1/meta says
 * about organization providers.
 */
export const signInState: {
  through: SignInProviderRef;
  breakGlass: boolean;
  /** Whether any organization of the deployment has its provider on (Meta.auth.organization_providers). */
  organizationProviders: boolean;
  /** Acme's provider when it is on, for GET /v1/meta?organization=acme. */
  acmeProvider: SignInProviderRef | null;
} = {through: {id: null, kind: 'deployment', name: 'Acme ID'}, breakGlass: false, organizationProviders: false, acmeProvider: null};

/** The session the reader's console sign-in opened, as Me.principal.session names it (R17.8, D615): a run the console
 * starts runs in it. The world lists it with the reader's other sessions. */
function consoleSignIn(reader: Person) {
  return {id: `ses_${reader}_console`, host_kind: 'direct', surface: 'API', started_at: at(-25), state: 'active'} as const;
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
      session: consoleSignIn(reader),
      signed_in_at: signedInAt,
      admin_until: adminUntil,
      recent_sign_in_until: recentUntil,
      session_expires_at: signInState.breakGlass ? at(58) : at(600),
      session_idle_expires_at: signInState.breakGlass ? at(58) : at(480),
      signed_in_through: signInState.through,
      break_glass: signInState.breakGlass,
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
