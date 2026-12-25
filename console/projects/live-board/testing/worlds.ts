/*
 * The boards the live board's tests, its mock host and its captures show: the answers baton gives a host's tool
 * calls in a few moments of two projects. EU fee launch first (documents, a dataset and a question, a mixed team),
 * then Payments for the code journeys. Plain data with type-only imports, so the Playwright mock host can serve it
 * as JSON and the unit specs can import it.
 */
import type {Claim, Conflict, Handoff, InboxItem, MemberRef, Notice, Problem, Request, RunStepRef, Session} from '../../baton-ui/src/lib/api';
import type {BoardSnapshot, LiveBoardReader, LiveBoardWait, LiveBoardWaiter, StatusResult} from '../src/app/mcp-types';

/** 10:42:05 in Madrid: the moment every world shows. */
export const NOW = '2026-12-21T09:42:05Z';
export const ZONE = 'Europe/Madrid';
export const CONSOLE = 'https://baton.acme.example';

export const lea: MemberRef = {id: 'mbr_lea', display_name: 'Lea Park'};
export const ben: MemberRef = {id: 'mbr_ben', display_name: 'Ben Okafor'};
export const ana: MemberRef = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
export const cara: MemberRef = {id: 'mbr_cara', display_name: 'Cara Lind'};
export const tom: MemberRef = {id: 'mbr_tom', display_name: 'Tom Nguyen'};

const EU = {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'};
const EU_PROJECT = {...EU, name: 'EU fee launch'};
const PAY = {id: 'prj_payments', key: 'acme/payments'};
const PAY_PROJECT = {...PAY, name: 'Payments'};
const ACME = {id: 'org_acme', name: 'Acme'};
/** The project's policy as the snapshot gives it (the organization's defaults here). */
export const LIMITS = {lease_minutes: 10, connector_claim_lease_minutes: 60, max_hold_minutes: 480};
const readerAs = (member: MemberRef | null, first_time = false): LiveBoardReader => ({member, organization: ACME, time_zone: ZONE, first_time});
const REPORT = 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx';

// One agent per person, host and device or connector (R46.9): each person's own connector and machines.
const chatsOf = (who: string) => ({id: `dev_claude_${who}`, name: 'Claude', kind: 'connector'}) as const;
const connector = chatsOf('lea');
const leaCowork = {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
const anaChat = {id: 'agt_ana_claude', host_kind: 'mcp:claude-ai', label: 'Claude'};
const tomChatAgent = {id: 'agt_tom_claude', host_kind: 'mcp:claude-ai', label: 'Claude'};
const cowork = {id: 'agt_ben_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
const codex = {id: 'agt_ben_codex', host_kind: 'codex', label: 'Codex'};
const anaClaudeCode = {id: 'agt_ana_code', host_kind: 'claude-code', label: 'Claude Code'};
const leaClaudeCode = {id: 'agt_lea_code', host_kind: 'claude-code', label: 'Claude Code'};
const caraClaudeCode = {id: 'agt_cara_code', host_kind: 'claude-code', label: 'Claude Code'};

function session(overrides: Partial<Session> & Pick<Session, 'id' | 'member' | 'agent' | 'device'>): Session {
  return {
    host_kind: overrides.agent.host_kind,
    hooks_state: overrides.device.kind === 'connector' ? 'none' : 'active',
    liveness: overrides.device.kind === 'connector' ? 'calls' : 'heartbeat',
    trust: overrides.device.kind === 'connector' ? 'mcp_connector' : 'device_hook',
    branch: null,
    state: 'active',
    started_at: '2026-12-21T08:30:00Z',
    last_seen_at: '2026-12-21T09:42:00Z',
    lease_end: {at: '2026-12-21T09:52:00Z', seconds_remaining: 595},
    claims_held: 0,
    ...overrides,
  };
}

function claim(overrides: Partial<Claim> & Pick<Claim, 'id' | 'resource' | 'resource_key' | 'holder'>): Claim {
  return {
    mode: 'exclusive',
    state: 'granted',
    lease_class: 'session',
    reason: null,
    fencing_token: 12,
    granted_at: '2026-12-21T09:05:00Z',
    lease_end: {at: '2026-12-21T10:41:00Z', seconds_remaining: 3535},
    hold_until: {at: '2026-12-21T17:05:00Z', seconds_remaining: 26_335},
    queue_position: null,
    queue_length: 0,
    auto: false,
    enforcement: 'advisory',
    ...overrides,
  };
}

const section = (title: string) => ({kind: 'doc_part' as const, uri: REPORT, part: {scheme: 'heading' as const, path: [title]}, branches: '**'});
const holderOf = (who: Session) => ({member: who.member ?? null, your_other_session: false, agent: who.agent, device: who.device, session: {id: who.id, host_kind: who.host_kind, started_at: who.started_at, state: who.state}});

// ------------------------------------------------------------ EU fee launch, as Lea sees it in Claude Desktop

const benCodex = session({
  id: 'ses_ben_codex',
  member: ben,
  agent: codex,
  device: {id: 'dev_ben', name: 'ben-xps', kind: 'local'},
  project: EU,
  place: {source: {id: 'src_analytics', kind: 'dataset', name: 'acme-analytics'}, part: {kind: 'dataset', label: 'sales.orders'}},
  current_activity: {id: 'act_volumes', session: 'ses_ben_codex', item: 'T-ih0volumes01', title: 'Recompute EU volumes on v13', state: 'running', started_at: '2026-12-21T09:20:00Z'},
  claims_held: 1,
});
const leaChat = session({
  id: 'ses_lea_chat',
  member: lea,
  agent: leaCowork,
  device: connector,
  host_detected: 'declared',
  surface: 'claude.ai',
  project: EU,
  place: {source: {id: 'src_pricing', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}},
  current_activity: {id: 'act_drafting', session: 'ses_lea_chat', item: 'DLV-ii8vx3n5p7rs', title: 'Drafting 3 Fees by country', state: 'running', started_at: '2026-12-21T09:05:00Z'},
  claims_held: 2,
});
/** Ben's Claude Cowork runs step 6, which is given to it, through a lane (R16.24); it holds nothing. */
const benFactCheck = session({
  id: 'ses_ben_factcheck',
  member: ben,
  agent: cowork,
  device: chatsOf('ben'),
  host_detected: 'declared',
  surface: 'claude.ai',
  project: EU,
  started_at: '2026-12-21T09:06:00Z',
  place: {source: {id: 'src_benchmarks', kind: 'corpus', name: 'EU fee benchmarks'}, part: null},
  current_activity: {id: 'act_factcheck', session: 'ses_ben_factcheck', item: 'RS-ii8vx2k4m9pq', title: 'Fact check', state: 'running', started_at: '2026-12-21T09:10:00Z'},
});
/** The steps sessions run, as baton names them on the board (run_steps): step 6 of EU fee benchmarks on Ben's Cowork. */
const RUN_STEPS: Readonly<Record<string, RunStepRef>> = {
  ses_ben_factcheck: {run: {id: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1', goal: {text: 'EU fee benchmarks', author: lea}}, id: 'stp_01jfb0q4z6x8n2m4k6h8g0s006', number: 6, name: 'Fact check', of: 8, more: 0},
};
/** Ana's chat owns the run; its title mentions step 6, which Ben's Claude Cowork runs, so it names no step. */
const anaClaude = session({
  id: 'ses_ana_claude',
  member: ana,
  agent: anaChat,
  device: chatsOf('ana'),
  host_detected: 'declared',
  surface: 'claude.ai',
  project: EU,
  place: {source: {id: 'src_benchmarks', kind: 'corpus', name: 'EU fee benchmarks'}, part: null},
  current_activity: {id: 'act_check', session: 'ses_ana_claude', item: 'RS-ii8vx2k4m9pq', title: 'Rechecks DE and FR fees for step 6', state: 'running', started_at: '2026-12-21T09:30:00Z'},
  claims_held: 1,
});
const anaCode = session({
  id: 'ses_ana_cc',
  member: ana,
  agent: anaClaudeCode,
  device: {id: 'dev_ana', name: 'ana-mbp', kind: 'local'},
  project: EU,
  state: 'idle',
  last_seen_at: '2026-12-21T09:24:00Z',
});
const caraCode = session({
  id: 'ses_cara_cc',
  member: cara,
  agent: caraClaudeCode,
  device: {id: 'dev_cara_cloud', name: 'cloud', kind: 'cloud'},
  project: EU,
  state: 'stale',
  last_seen_at: '2026-12-21T09:33:00Z',
  lease_end: {at: '2026-12-21T09:43:00Z', seconds_remaining: 55},
  claims_held: 1,
});

export const marketSize = claim({
  id: 'clm_lea_market',
  resource: section('2 Market size'),
  resource_key: 'doc:pricing:eu-fee-report#2',
  holder: holderOf(leaChat),
  lease_class: 'connector',
  fencing_token: 31,
  reason: {text: 'Updating the market size with the 2026 volumes', author: lea},
});
export const feesByCountry = claim({
  id: 'clm_lea_fees',
  resource: section('3 Fees by country'),
  resource_key: 'doc:pricing:eu-fee-report#3',
  holder: holderOf(leaChat),
  lease_class: 'connector',
  fencing_token: 32,
  queue_length: 1,
  lease_end: {at: '2026-12-21T09:48:00Z', seconds_remaining: 355},
});
export const benWaits = claim({
  id: 'clm_ben_wait_fees',
  resource: section('3 Fees by country'),
  resource_key: 'doc:pricing:eu-fee-report#3',
  holder: holderOf(benCodex),
  state: 'waiting',
  fencing_token: null,
  granted_at: null,
  lease_end: null,
  queue_position: 1,
  requested_at: '2026-12-21T09:31:00Z',
  reason: {text: 'Paste the EU volumes table into the fees section.', author: ben},
});
const orders = claim({
  id: 'clm_ben_orders',
  resource: {kind: 'dataset', dataset: {namespace: 'sales', name: 'orders'}, branches: '**'},
  resource_key: 'dataset:analytics:sales.orders',
  holder: holderOf(benCodex),
  reason: {text: 'recomputing v13', author: ben},
});
const question = claim({
  id: 'clm_ana_question',
  resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'},
  resource_key: 'named:question:eu-fees-de',
  holder: holderOf(anaClaude),
  lease_class: 'connector',
});
// Ana's intent on the topic she follows, as the console's Live lists it beside her question.
const topic = claim({
  id: 'clm_ana_topic',
  resource: {kind: 'named', named: 'topic:interchange-caps', branches: '**'},
  resource_key: 'named:topic:interchange-caps',
  mode: 'intent',
  holder: holderOf(anaClaude),
  lease_class: 'connector',
  queue_length: 0,
});
const caps = claim({
  id: 'clm_cara_caps',
  resource: {kind: 'path', patterns: ['src/fees/caps/**'], source: 'github.com/acme/fee-engine', branches: '**'},
  resource_key: 'path:github.com/acme/fee-engine:src/fees/caps/**',
  holder: holderOf(caraCode),
  enforcement: 'enforced',
  lease_end: {at: '2026-12-21T09:43:00Z', seconds_remaining: 55},
  reason: {text: 'EU fee caps', author: cara},
});

export const approval: InboxItem = {
  id: 'inb_approve_step5',
  kind: 'approval',
  ref: 'step:stp_desk5',
  project: EU,
  summary: 'Approve step 5, desk research',
  created_at: '2026-12-21T09:15:00Z',
  ends_at: '2026-12-21T16:00:00Z',
  actions: ['open', 'approve', 'reject'],
  // A finding the step uses cites a source whose fact check failed (R44.4).
  marks: [
    {mark: 'source_changed', because: 'cit_de_fees', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}},
    {mark: 'source_changed', because: 'cit_nl_fees', since: '2026-12-21T09:21:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding', title: 'NL fees'}},
  ],
};

/** Ben asked Lea, from his Codex session, to hand the section over (baton_request_handoff); he also waits in line. */
export const benAsks: Request = {
  id: 'req_ben_fees',
  kind: 'handoff',
  project: EU.id,
  subject: `claim:${feesByCountry.id}`,
  run: null,
  from: {surface: 'Codex', member: ben, agent: codex, device: benCodex.device, session: {id: benCodex.id, host_kind: 'codex', started_at: benCodex.started_at, state: 'active'}, trust: 'device_hook', at: '2026-12-21T09:32:00Z'},
  to: {member: lea},
  text: {text: 'Paste the EU volumes table into the fees section.', author: ben},
  due_at: '2026-12-21T17:00:00Z',
  state: 'open',
  answer: null,
  answered_by: null,
  answered_at: null,
  created_at: '2026-12-21T09:32:00Z',
  version: 1,
};

const euSessions = [benCodex, benFactCheck, leaChat, anaClaude, anaCode, caraCode];
const euClaims = [orders, benWaits, marketSize, feesByCountry, question, topic, caps];
const benWaitsOnLea: LiveBoardWaiter = {claim: feesByCountry.id, first_waiter: benWaits.id, request: benAsks, since: '2026-12-21T09:31:00Z'};

type Parts = Pick<BoardSnapshot, 'sessions' | 'claims'> & Partial<Pick<BoardSnapshot, 'my_conflicts' | 'my_waits' | 'waiting_for_me' | 'my_pending_handoffs' | 'handoff_items' | 'cursor' | 'limits'>>;

function snapshot(project: {id: string; key: string; name: string} | null, reader: LiveBoardReader, parts: Parts): BoardSnapshot {
  return {
    project,
    reader,
    console_url: CONSOLE,
    limits: LIMITS,
    generated_at: NOW,
    cursor: '4210',
    changed: true,
    my_conflicts: [],
    my_waits: [],
    waiting_for_me: [],
    my_pending_handoffs: [],
    handoff_items: [],
    refresh_seconds: 10,
    // Every key is a session the snapshot lists.
    run_steps: Object.fromEntries(parts.sessions.filter((one) => RUN_STEPS[one.id]).map((one) => [one.id, RUN_STEPS[one.id]])),
    ...parts,
  };
}

/** baton_status's text: the board reads nothing from it, so its lines differ from what the snapshot says. */
function statusText(key: string): string {
  return `baton status for ${key} at 10:42\nThe console's board for this project is at https://elsewhere.example/board?project=${key}`;
}

const status = (session: Session | null, more: Partial<StatusResult> = {}): StatusResult => ({session, claims: [], notices: [], conflicts_for_me: [], pending_handoffs: [], inbox_open: 0, ...more});

/** One moment as a host sees it: the answer of baton_status that rendered the board, then each tool's answer. */
export interface World {
  /** The arguments the model called baton_status with. */
  readonly input: Record<string, unknown>;
  /** baton_status's answer: its text and its structured content. */
  readonly status: {readonly text: string; readonly structured: StatusResult | null};
  readonly board: BoardSnapshot;
  readonly approvals: readonly InboxItem[];
}

export const euLive: World = {
  input: {project: 'acme/eu-fee-launch'},
  status: {text: statusText('acme/eu-fee-launch'), structured: status(leaChat, {claims: [marketSize, feesByCountry], inbox_open: 2})},
  board: snapshot(EU_PROJECT, readerAs(lea), {sessions: euSessions, claims: euClaims, waiting_for_me: [benWaitsOnLea]}),
  approvals: [approval],
};

/** Lea handed 3 Fees by country over: the claim is carried by her handoff to Ben until he accepts. */
export const euHandedOver: World = {
  ...euLive,
  board: {...euLive.board, cursor: '4214', claims: euClaims.map((one) => (one.id === feesByCountry.id ? {...one, carried_by: 'hof_lea_gives_ben'} : one))},
};

/** Lea answered Ben's request "not yet": Ben still waits first in line, and the request is answered. */
export const euAnswered: World = {
  ...euLive,
  board: {
    ...euLive.board,
    cursor: '4216',
    waiting_for_me: [
      {
        ...benWaitsOnLea,
        request: {...benAsks, state: 'answered', answer: {text: 'Not yet: I still need 3 Fees by country.', author: lea}, answered_at: '2026-12-21T09:44:00Z', version: 2},
      },
    ],
  },
};

/** Ben asked Lea for the section without waiting in line: a request alone, nobody in the queue. */
export const euAskedOnly: World = {
  ...euLive,
  board: {
    ...euLive.board,
    claims: euClaims.filter((one) => one.id !== benWaits.id).map((one) => (one.id === feesByCountry.id ? {...one, queue_length: 0} : one)),
    waiting_for_me: [{...benWaitsOnLea, first_waiter: null, since: benAsks.created_at}],
  },
};

/** Nothing waits for Lea: Ben no longer waits, and the approval is done. */
export const euQuiet: World = {
  ...euLive,
  board: snapshot(EU_PROJECT, readerAs(lea), {
    sessions: euSessions,
    claims: euClaims.filter((one) => one.id !== benWaits.id).map((one) => (one.id === feesByCountry.id ? {...one, queue_length: 0, lease_end: {at: '2026-12-21T10:41:00Z', seconds_remaining: 3535}} : one)),
  }),
  approvals: [],
};

/** Nobody works in the project. */
export const euEmpty: World = {
  input: {project: 'acme/eu-fee-launch'},
  status: {text: statusText('acme/eu-fee-launch'), structured: status(null)},
  board: snapshot(EU_PROJECT, readerAs(lea), {sessions: [], claims: []}),
  approvals: [],
};

/** Tom connected Claude a minute ago: his chat is his only session, and he never held or waited for a claim. */
const tomChat = session({id: 'ses_tom_chat', member: tom, agent: tomChatAgent, device: chatsOf('tom'), project: EU, host_detected: 'declared', surface: 'claude.ai', started_at: '2026-12-21T09:41:00Z'});
export const firstBoard: World = {
  input: {project: 'acme/eu-fee-launch'},
  status: {text: statusText('acme/eu-fee-launch'), structured: status(tomChat)},
  board: snapshot(EU_PROJECT, readerAs(tom, true), {sessions: [...euSessions, tomChat], claims: euClaims.filter((one) => one.id !== benWaits.id)}),
  approvals: [],
};

/** While Lea's chat was quiet, baton gave her 2 Market size from the queue; the answer that rendered the board says so. */
export const grantedWhileQuiet: World = {
  ...euQuiet,
  status: {
    text: statusText('acme/eu-fee-launch'),
    structured: status(leaChat, {
      claims: [marketSize, feesByCountry],
      // The notice's created_at is the grant, a few milliseconds after the claim's granted_at (never compared).
      notices: [{id: 'ntc_grant_market', kind: 'granted_from_queue', summary: 'Granted from the queue', ref: marketSize.id, created_at: '2026-12-21T09:12:00.017Z'} satisfies Notice],
    }),
  },
  board: {...euQuiet.board, claims: euQuiet.board.claims.map((one) => (one.id === marketSize.id ? {...one, granted_at: '2026-12-21T09:12:00Z'} : one))},
};

// ------------------------------------------------------------ Ben in Cowork: Lea hands him a section

const benCowork = session({
  id: 'ses_ben_cowork',
  member: ben,
  agent: cowork,
  device: chatsOf('ben'),
  host_detected: 'declared',
  surface: 'claude.ai',
  project: EU,
  place: {source: {id: 'src_pricing', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}},
});

const leaQuestion = claim({
  id: 'clm_lea_question_de',
  resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'},
  resource_key: 'named:question:eu-fees-de',
  holder: holderOf(leaChat),
  lease_class: 'connector',
  fencing_token: 33,
});

export const leaToBen: Handoff = {
  id: 'hof_lea_to_ben',
  project: EU.id,
  sender: {surface: 'claude.ai', member: lea, agent: leaCowork, device: connector, session: {id: leaChat.id, host_kind: 'mcp:claude-ai', started_at: leaChat.started_at, state: 'active'}, trust: 'mcp_connector', at: '2026-12-21T09:40:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: ben},
  state: 'proposed',
  claims: [{...feesByCountry, queue_length: 0}, leaQuestion],
  items: [],
  runs: [],
  context: {current_state: {text: 'DE and NL are drafted; FR waits for a current source. The fees table follows the 2026 tariff sheet.', author: lea}},
  evidence: [],
  expires_at: {at: '2026-12-22T00:50:00Z', seconds_remaining: 54_475},
  created_at: '2026-12-21T09:40:00Z',
  version: 1,
};

const benSessions = [benCowork, leaChat, anaClaude, caraCode];
// Ana's Claude still follows her topic while Lea hands her section to Ben.
const benClaims = [marketSize, {...feesByCountry, queue_length: 0}, leaQuestion, topic, caps];

export const benHandoff: World = {
  input: {},
  status: {
    text: statusText('acme/eu-fee-launch'),
    structured: status(benCowork, {pending_handoffs: [leaToBen], inbox_open: 1}),
  },
  board: snapshot(EU_PROJECT, readerAs(ben), {sessions: benSessions, claims: benClaims, my_pending_handoffs: [leaToBen]}),
  approvals: [],
};

/** After Ben accepted: his Claude chat holds the section and the question. */
export const benAccepted: World = {
  ...benHandoff,
  board: snapshot(EU_PROJECT, readerAs(ben), {
    sessions: benSessions,
    claims: [
      marketSize,
      // Accepting starts a new connector lease of 60 minutes, as the handoff's outcome line said: until 11:42.
      {...feesByCountry, id: 'clm_ben_fees', holder: holderOf(benCowork), fencing_token: 41, queue_length: 0, lease_end: {at: '2026-12-21T10:42:05Z', seconds_remaining: 3600}},
      {...leaQuestion, id: 'clm_ben_question', holder: holderOf(benCowork), fencing_token: 42, lease_end: {at: '2026-12-21T10:42:05Z', seconds_remaining: 3600}},
      caps,
    ],
    cursor: '4222',
  }),
};

// ------------------------------------------------------------ Payments, the code journeys, as Lea sees it

// Lea's chat agent in claude.ai: the same Claude Cowork agent as in EU fee launch, with the same name (AC-434).
const leaPayChat = session({id: 'ses_lea_paychat', member: lea, agent: leaCowork, device: connector, project: PAY, host_detected: 'declared', surface: 'claude.ai', claims_held: 1});
const leaCode = session({
  id: 'ses_lea_cc',
  member: lea,
  agent: leaClaudeCode,
  device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local'},
  project: PAY,
  branch: 'feat/export-paging',
  place: {source: {id: 'src_payments', kind: 'git', name: 'acme/payments'}, part: {kind: 'branch', label: 'feat/export-paging'}},
  claims_held: 1,
});
const anaPay = session({
  id: 'ses_ana_paycc',
  member: ana,
  agent: anaClaudeCode,
  device: {id: 'dev_ana', name: 'ana-mbp', kind: 'local'},
  project: PAY,
  branch: 'feat/refunds',
  place: {source: {id: 'src_payments', kind: 'git', name: 'acme/payments'}, part: {kind: 'branch', label: 'feat/refunds'}},
  current_activity: {id: 'act_tests', session: 'ses_ana_paycc', item: 'T-ih0refunds01', title: 'Write tests', state: 'running', started_at: '2026-12-21T09:10:00Z'},
  claims_held: 2,
});
const benPay = session({
  id: 'ses_ben_paycodex',
  member: ben,
  agent: codex,
  device: {id: 'dev_ben', name: 'ben-xps', kind: 'local'},
  project: PAY,
  branch: 'feat/fees',
  place: {source: {id: 'src_payments', kind: 'git', name: 'acme/payments'}, part: {kind: 'branch', label: 'feat/fees'}},
  current_activity: {id: 'act_mig', session: 'ses_ben_paycodex', item: 'T-ih0feetable1', title: 'Fee table migration', state: 'running', started_at: '2026-12-21T09:05:00Z'},
  claims_held: 1,
});
const payPath = (id: string, pattern: string, who: Session, overrides: Partial<Claim> = {}) =>
  claim({id, resource: {kind: 'path', patterns: [pattern], source: 'github.com/acme/payments', branches: '**'}, resource_key: `path:github.com/acme/payments:${pattern}`, holder: holderOf(who), enforcement: 'enforced', ...overrides});

const sql = payPath('clm_ben_sql', 'src/**/*.sql', benPay, {lease_end: {at: '2026-12-21T10:10:00Z', seconds_remaining: 1675}, reason: {text: 'fee table migration', author: ben}, queue_length: 1});
const leaWaitsSql = payPath('clm_lea_wait_sql', 'src/ledger/0043_export_cursor.sql', leaCode, {state: 'waiting', fencing_token: null, granted_at: null, lease_end: null, queue_position: 1, requested_at: '2026-12-21T09:40:00Z'});
const exportPy = payPath('clm_lea_export', 'src/ledger/export.py', leaCode, {fencing_token: 51});
const architecture = payPath('clm_lea_arch', 'docs/architecture.md', leaPayChat, {mode: 'shared', lease_class: 'connector', fencing_token: 52, lease_end: {at: '2026-12-21T09:52:00Z', seconds_remaining: 595}});
const refundsApi = payPath('clm_ana_api', 'src/api/**', anaPay, {fencing_token: 61, queue_length: 1});
const refundsDoc = payPath('clm_ana_doc', 'docs/refunds.md', anaPay, {mode: 'intent', fencing_token: 62});
const benWaitsUsers = payPath('clm_ben_wait_users', 'src/api/users.py', benPay, {state: 'waiting', fencing_token: null, granted_at: null, lease_end: null, queue_position: 1, requested_at: '2026-12-21T09:20:00Z'});

export const sqlConflict: Conflict = {
  claim: sql.id,
  holder: sql.holder,
  mode: 'exclusive',
  patterns: ['src/**/*.sql'],
  reason: {text: 'fee table migration <b>now</b>', author: ben},
  granted_at: '2026-12-21T09:05:00Z',
  lease_end: {at: '2026-12-21T10:10:00Z', seconds_remaining: 1675},
  lease_class: 'session',
  queue_length: 1,
  overlap: 'certain',
};

export const anaToLea: Handoff = {
  id: 'hof_ana_to_lea',
  project: PAY.id,
  sender: {surface: 'Claude Code', member: ana, agent: anaClaudeCode, device: {id: 'dev_ana', name: 'ana-mbp', kind: 'local'}, session: {id: anaPay.id, host_kind: 'claude-code', started_at: anaPay.started_at, state: 'active'}, trust: 'device_hook', at: '2026-12-21T09:30:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: lea},
  state: 'proposed',
  claims: [refundsApi, refundsDoc],
  items: ['T-ih0refunds01', 'T-ih0ledger0001'],
  runs: [],
  context: {current_state: {text: 'The refund endpoints are split; tests for partial refunds are half written. <img src=x onerror=alert(1)>refund', author: ana}},
  evidence: [],
  expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_075},
  created_at: '2026-12-21T09:30:00Z',
  version: 1,
};

const paySessions = [leaPayChat, leaCode, anaPay, benPay];
const payClaims = [sql, leaWaitsSql, exportPy, architecture, refundsApi, refundsDoc, benWaitsUsers];

export const payments: World = {
  input: {project: 'acme/payments'},
  status: {
    text: statusText('acme/payments'),
    structured: status(leaPayChat, {claims: [architecture], conflicts_for_me: [sqlConflict], pending_handoffs: [anaToLea], inbox_open: 2}),
  },
  board: snapshot(PAY_PROJECT, readerAs(lea), {
    sessions: paySessions,
    claims: payClaims,
    my_conflicts: [sqlConflict],
    my_waits: [{claim: leaWaitsSql.id, blocked_by: [sql.id]}] satisfies LiveBoardWait[],
    my_pending_handoffs: [anaToLea],
    // The second item is in a project Lea may not read: baton leaves it out, and the board shows its id.
    handoff_items: [{id: 'T-ih0refunds01', title: 'Refunds API'}],
  }),
  approvals: [],
};

/** Payments with no coding session of Lea's live: only this chat. */
export const paymentsChatOnly: World = {
  ...payments,
  board: snapshot(PAY_PROJECT, readerAs(lea), {
    sessions: [leaPayChat, anaPay, benPay],
    claims: [sql, architecture, refundsApi, refundsDoc, benWaitsUsers],
    my_pending_handoffs: [anaToLea],
    handoff_items: [{id: 'T-ih0refunds01', title: 'Refunds API'}],
    // Payments parks accepted claims for 2 hours, and a chat's document claims last 30 minutes.
    limits: {lease_minutes: 10, connector_claim_lease_minutes: 30, max_hold_minutes: 120},
  }),
};

/** Seven people in EU fee launch: the list folds after four. */
export const euCrowded: World = (() => {
  const more = ['Omar Haddad', 'Tom Nguyen', 'Mia Chen'].map((name, index) =>
    session({
      id: `ses_more_${index}`,
      member: {id: `mbr_more_${index}`, display_name: name},
      agent: {id: `agt_more_${index}`, host_kind: 'mcp:claude-ai', label: 'Claude'},
      device: chatsOf(`more_${index}`),
      host_detected: 'declared',
      surface: 'claude.ai',
      project: EU,
      place: {source: {id: 'src_pricing', kind: 'documents', name: 'Pricing'}, part: {kind: 'document', label: 'EU fee report.docx'}},
    }),
  );
  return {...euQuiet, board: {...euQuiet.board, sessions: [...euSessions, ...more]}};
})();

/** No project: the session has none and the model gave none; the limits are the organization's defaults. */
export const noProject: World = {
  input: {},
  status: {text: 'baton status of your work in every project at 10:42', structured: status(null)},
  board: snapshot(null, readerAs(lea), {sessions: [], claims: []}),
  approvals: [],
};

/**
 * Whom a surface-disabled refusal names to an active member, as Acme's setting says (D521): nobody (the default), its
 * admins by display name, or its own text. Never a member id or an email.
 */
export function acmeContact(setting: 'nobody' | 'admins' | 'text'): NonNullable<Problem['contact']> {
  if (setting === 'admins') return {setting, admins: [{display_name: 'Omar Haddad'}, {display_name: 'Lea Park'}], text: null};
  if (setting === 'text') return {setting, admins: [], text: 'the IT service desk, #it-help'};
  return {setting, admins: [], text: null};
}
export const ORGANIZATION = ACME;

export const WORLDS = {
  live: euLive,
  answered: euAnswered,
  'asked-only': euAskedOnly,
  'handed-over': euHandedOver,
  none: euQuiet,
  empty: euEmpty,
  first: firstBoard,
  granted: grantedWhileQuiet,
  many: euCrowded,
  ben: benHandoff,
  'ben-accepted': benAccepted,
  pay: payments,
  'pay-chat-only': paymentsChatOnly,
  'no-project': noProject,
} as const;

export type WorldName = keyof typeof WORLDS;
