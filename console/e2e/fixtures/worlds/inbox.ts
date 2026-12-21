// The inbox area of the fixture world: what waits for each reader beyond the core items, the results to approve,
// the requests they sent and the handoffs they sent. Test data only.
import type {Claim, Handoff, InboxItem, Request, Result} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person, type World} from '../world.ts';

const payments = {id: 'prj_payments', key: 'acme/payments'};

export function inboxItems(reader: Person): InboxItem[] {
  if (reader === 'lea') {
    return [
      {id: 'inb_approval', kind: 'approval', ref: 'res_7e8f9a0', project: payments, summary: 'Commit 7e8f9a0, 2 checks passed', created_at: at(-50), actions: ['open', 'approve', 'reject']},
      {id: 'inb_plan', kind: 'request', ref: 'req_plan_v5', project: payments, summary: 'Version 5 of Refunds redesign', created_at: at(-88), actions: ['open', 'decline']},
      {id: 'inb_lessons', kind: 'notice', ref: 'lessons:prj_payments', project: payments, summary: '2,403 lessons in Payments wait for someone in Payments to confirm them.', created_at: at(-30), actions: ['open', 'done']},
      {id: 'inb_break', kind: 'break', ref: 'claim:clm_lea_fees', project: payments, summary: 'Omar Haddad broke your claim on src/ledger/fees.py: “You were away and Cara needed it for the hotfix.”', created_at: '2026-12-20T15:40:00Z', actions: ['open', 'done']},
      {id: 'inb_done_old', kind: 'mention', ref: 'T-ihu5cyodam75#cmt_old', project: payments, summary: 'Ana Ruiz mentioned you in Refunds API.', created_at: '2026-12-19T10:00:00Z', done_at: '2026-12-19T11:00:00Z', actions: ['open']},
    ];
  }
  if (reader === 'ben') {
    return [
      {id: 'inb_study', kind: 'handoff', ref: 'hof_study', project: {id: 'prj_fee_study', key: 'acme/fee-pricing'}, summary: 'Market sizing/Europe in EU fee study.docx and question:eu-fees-de', created_at: at(-75), actions: ['open', 'accept', 'decline']},
      {id: 'inb_team', kind: 'team_assignment', ref: 'T-ihu5d1partial', project: payments, summary: 'Partial refunds is assigned to the Payments team.', created_at: at(-25), actions: ['open', 'take']},
    ];
  }
  return [];
}

export function sentRequests(reader: Person): Request[] {
  if (reader !== 'lea') return [];
  return [
    {
      id: 'req_lea_review',
      kind: 'review',
      project: payments.id,
      subject: 'item:T-ihu5cyodam75',
      from: {member: ref('lea'), agent: null, device: null, session: null, trust: 'console', at: at(-60)},
      to: {member: ref('ana')},
      text: {text: 'Could you walk me through the refunds split before 15:00?', author: ref('lea')},
      due_at: at(258),
      state: 'open',
      created_at: at(-60),
      version: 1,
    },
  ];
}

export function planRequest(): Request {
  return {
    id: 'req_plan_v5',
    kind: 'approval',
    project: payments.id,
    subject: 'plan:P-ii8hmdz02jjq@5',
    from: {member: ref('ana'), agent: null, device: null, session: null, trust: 'console', at: at(-88)},
    to: {member: ref('lea')},
    text: {text: 'Version 5 adds partial refunds (R4.4, AC-12). Could you approve it before Ben’s review?', author: ref('ana')},
    due_at: '2026-12-23T16:00:00Z',
    state: 'open',
    created_at: at(-88),
    version: 1,
  };
}

export function results(): Result[] {
  const ben = {member: ref('ben'), agent: {id: 'agt_codex', host_kind: 'codex', label: 'Codex'}, device: {id: 'dev_ben', name: 'ben-xps', kind: 'local' as const}, session: {id: 'ses_ben', host_kind: 'codex', started_at: at(-30)}, trust: 'git_hook' as const, at: at(-52)};
  return [
    {
      id: 'res_7e8f9a0',
      kind: 'commit',
      natural_key: 'github.com/acme/payments@7e8f9a0c1d2e',
      source: 'observed',
      state: 'passed',
      details: {repository: 'github.com/acme/payments', sha: '7e8f9a0c1d2e', branch: 'fix/jpy'},
      project: payments.id,
      attribution: ben,
      unattributed: false,
      checks: [
        {id: 'chk_pytest', result: 'res_7e8f9a0', kind: 'test', command: 'pytest packages/server', outcome: 'passed', output_sha256: '2d71a9c03f8e8b04', ran_by: ben, ran_at: at(-61)},
        {id: 'chk_ruff', result: 'res_7e8f9a0', kind: 'lint', command: 'ruff check', outcome: 'passed', output_sha256: 'c09a77d2e1a051fe', ran_by: ben, ran_at: at(-61)},
      ],
      approvals: [],
      recorded_at: at(-52),
      version: 1,
    },
    {
      // Step 5 of EU fee benchmarks, desk research: a report Ana's Claude recorded, waiting for Lea's approval.
      id: 'res_desk_research',
      kind: 'report',
      natural_key: 'RS-ii8vx2k4m9pq/desk-research',
      source: 'reported',
      state: 'recorded',
      details: {title: 'Desk research, EU fee benchmarks'} as Result['details'],
      project: 'prj_eu_fee_launch',
      attribution: {member: ref('ana'), agent: {id: 'agt_ana_claude', host_kind: 'claude', label: 'Claude'}, device: {id: 'dev_Claude', name: 'Claude', kind: 'connector' as const}, session: {id: 'ses_ana_claude', host_kind: 'claude', started_at: at(-70)}, trust: 'mcp_connector' as const, at: at(-24)},
      unattributed: false,
      checks: [],
      approvals: [],
      recorded_at: at(-24),
      version: 1,
    },
  ];
}

/** A handoff the reader sent, still waiting for Ben. */
export function sentHandoff(world: World): Handoff | null {
  if (world.reader !== 'lea') return null;
  const lea = world.sessions.find((one) => one.id === 'ses_lea');
  if (!lea) return null;
  const claims: Claim[] = world.claims.filter((claim) => claim.id === 'clm_lea_arch');
  return {
    id: 'hof_lea_arch',
    project: payments.id,
    sender: {member: ref('lea'), agent: lea.agent, device: lea.device, session: {id: lea.id, host_kind: lea.host_kind, started_at: lea.started_at}, trust: 'mcp_connector', at: at(-5)},
    sender_kind: 'session',
    receiver: {kind: 'member', member: ref('ben')},
    state: 'proposed',
    claims,
    items: [],
    runs: [],
    context: {current_state: {text: 'The architecture notes are reviewed up to the queue section.', author: ref('lea')}},
    evidence: [],
    expires_at: {at: at(16 * 60 - 5), seconds_remaining: (16 * 60 - 5) * 60},
    created_at: at(-5),
    version: 1,
  };
}
