// Records for component tests, shaped by the generated API types. Test data only: nothing here ships.
import type {Claim, HolderSummary, MemberRef, Result, Run, Session, Step} from '../src/lib/api';

export const ana: MemberRef = {id: 'mem_ana', display_name: 'Ana Ruiz'};
export const ben: MemberRef = {id: 'mem_ben', display_name: 'Ben Okafor'};
export const lea: MemberRef = {id: 'mem_lea', display_name: 'Lea Park'};
export const omar: MemberRef = {id: 'mem_omar', display_name: 'Omar Haddad'};

export function holder(member: MemberRef | null, overrides: Partial<HolderSummary> = {}): HolderSummary {
  return {
    member,
    your_other_session: false,
    agent: {id: 'agt_1', host_kind: 'claude-code', label: 'Claude Code'},
    device: {id: 'dev_1', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
    session: {id: 'ses_1', host_kind: 'claude-code', started_at: '2026-12-21T08:58:00Z', state: 'active'},
    ...overrides,
  };
}

export function claim(overrides: Partial<Claim> = {}): Claim {
  return {
    id: 'clm_1',
    resource: {kind: 'path', patterns: ['src/api/**'], branches: '**', source: 'github.com/acme/payments'},
    resource_key: 'path:github.com/acme/payments:src/api/**',
    mode: 'exclusive',
    state: 'granted',
    lease_class: 'session',
    holder: holder(ana),
    reason: {text: 'refund refactor', author: ana},
    fencing_token: 70,
    granted_at: '2026-12-21T09:02:00Z',
    lease_end: {at: '2026-12-21T09:52:00Z', seconds_remaining: 600},
    hold_until: {at: '2026-12-21T16:58:00Z', seconds_remaining: 22_560},
    queue_position: null,
    queue_length: 1,
    auto: false,
    project: 'prj_payments',
    ...overrides,
  };
}

export function session(overrides: Partial<Session> = {}): Session {
  return {
    id: 'ses_1',
    member: ana,
    agent: {id: 'agt_1', host_kind: 'claude-code', label: 'Claude Code'},
    device: {id: 'dev_1', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
    project: {id: 'prj_payments', key: 'acme/payments'},
    host_kind: 'claude-code',
    hooks_state: 'active',
    liveness: 'heartbeat',
    trust: 'device_hook',
    branch: 'feat/refunds',
    state: 'active',
    started_at: '2026-12-21T08:58:00Z',
    last_seen_at: '2026-12-21T09:41:56Z',
    lease_end: {at: '2026-12-21T09:52:00Z', seconds_remaining: 600},
    claims_held: 2,
    ...overrides,
  };
}

const claudeCode = {id: 'agt_ana_code', host_kind: 'claude-code', label: 'Claude Code'};
const cowork = {id: 'agt_ben_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'};
const stepId = (number: number) => `stp_01jfb0q4z6x8n2m4k6h8g0s00${number}`;

/** One step of the EU fee benchmarks run, with only what a step always has. */
export function step(number: number, name: string, overrides: Partial<Step> = {}): Step {
  return {id: stepId(number), number, name, state: 'pending', depends_on: number > 1 ? [number - 1] : [], needs_recheck: false, skip_reason: null, version: 1, ...overrides};
}

/**
 * The market research run of EU fee benchmarks (docs/design/run-view.md) at 10:42 on December 21, 2026: steps 1 to 5
 * closed (2 skipped), 6 Fact check running with Ben Okafor's Claude Cowork, 7 and 8 pending.
 */
export function run(overrides: Partial<Run> = {}): Run {
  return {
    id: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1',
    session: 'ses_01jfb0q4z6x8n2m4k6h8g0f2s1',
    owner: ana,
    project: 'prj_eu_fee_launch',
    plan: 'P-ii8w0plan01',
    item: 'RS-ii8vx2k4m9pq',
    goal: {text: 'EU fee benchmarks', author: lea},
    mode: 'auto',
    state: 'running',
    decisions_waiting: 0,
    approvals_missing: [],
    headline: 'now 6. Fact check',
    progress: {done: 3, counted: 6, skipped: 2, running: [6], active_minutes: 140},
    started_at: '2026-12-18T13:10:00Z',
    started_by: {member: lea, agent: null, device: null, session: null, trust: 'console', at: '2026-12-18T13:10:00Z'},
    ended_at: null,
    ended_by: null,
    end_reason: null,
    version: 9,
    playbook: 'baton:playbook/market-research@1',
    playbook_withdrawn_by: null,
    unassigned_steps: [],
    steps: [
      step(1, 'Frame the question', {definition_key: 'frame', state: 'done', depends_on: [], assignee: {kind: 'person', member: lea, agent: null, team: null}, performer: {role: 'requester'}, outcome: 'approved', started_at: '2026-12-18T13:10:00Z', ended_at: '2026-12-18T15:02:00Z', approvals: [{id: 'apr_01jfb0q4z6x8n2m4k6h8g0f2a1', target_kind: 'step', target: stepId(1), verdict: 'approved', evidence: [], approver: {member: omar, agent: null, device: null, session: null, trust: 'console', at: '2026-12-18T15:02:00Z'}, self_approved_single_member: false, approver_wrote: {count: 0, inputs: []}, created_at: '2026-12-18T15:02:00Z'}]}),
      step(2, 'Plan the sources', {definition_key: 'plan-sources', state: 'skipped', optional: true, performer: {capability: 'research'}, ended_at: '2026-12-18T15:02:00Z', skip_reason: {text: 'The corpus EU fee benchmarks was planned before the run.', author: lea}}),
      step(3, 'Collect sources', {definition_key: 'collect', state: 'done', assignee: {kind: 'agent', member: ana, agent: claudeCode, team: null}, performer: {capability: 'research'}, outcome: 'done', started_at: '2026-12-18T15:02:00Z', ended_at: '2026-12-19T15:40:00Z', results: []}),
      step(4, 'Screen sources', {definition_key: 'screen', state: 'skipped', optional: true, performer: {capability: 'research'}, ended_at: '2026-12-19T15:40:00Z', skip_reason: {text: 'Every corpus entry was screened when it was added.', author: ana}}),
      step(5, 'Extract findings with citations', {definition_key: 'extract', state: 'done', assignee: {kind: 'agent', member: ana, agent: claudeCode, team: null}, performer: {capability: 'research'}, outcome: 'done', started_at: '2026-12-19T15:40:00Z', ended_at: '2026-12-21T08:40:00Z', results: ['res_01jfb0q4z6x8n2m4k6h8g0f2de', 'res_01jfb0q4z6x8n2m4k6h8g0f2fr', 'res_01jfb0q4z6x8n2m4k6h8g0f2n1']}),
      step(6, 'Fact check', {definition_key: 'fact-check',
        state: 'running',
        assignee: {kind: 'agent', member: ben, agent: cowork, team: null},
        performer: {capability: 'review'},
        outcomes: ['done', 'changes_requested'],
        transitions: [
          {outcome: 'done', to: {number: 7, name: 'Write the report'}},
          {outcome: 'changes_requested', to: {number: 5, name: 'Extract findings with citations'}},
        ],
        started_at: '2026-12-21T09:05:00Z',
        needs: [{type: 'check', detail: 'A passed fact check of every finding, by someone other than its author: 1 of 3'}],
        marks: [
          {mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}},
          {mark: 'source_missing', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2fr', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr', kind: 'finding', title: 'FR fees'}},
        ],
        last_checkpoint: {id: 'scp_01jfb0q4z6x8n2m4k6h8g0f2c6', cause: 'note', note: {text: 'Checked 3 findings: NL unchanged, the DE passage changed, the FR page is gone. Asked Ana to recheck DE and FR.', author: ben}, results: [], claims: [], recorded_at: '2026-12-21T09:20:00Z'},
        approvals: [],
        results: [],
      }),
      step(7, 'Write the report', {definition_key: 'synthesize', assignee: {kind: 'agent', member: ana, agent: claudeCode, team: null}, performer: {capability: 'writing'}, transitions: [{outcome: 'done', to: {number: 8, name: 'Review and approve'}}]}),
      step(8, 'Review and approve', {
        definition_key: 'review',
        assignee: {kind: 'person', member: lea, agent: null, team: null},
        performer: {role: 'requester'},
        outcomes: ['approved', 'changes_requested'],
        transitions: [
          {outcome: 'approved', to: null},
          {outcome: 'changes_requested', to: {number: 7, name: 'Write the report'}},
        ],
      }),
    ],
    ...overrides,
  };
}

/** A finding of step 5, as the run's What it produced lists it. */
export function finding(id: string, topic: string, overrides: Partial<Result> = {}): Result {
  return {
    id,
    kind: 'finding',
    natural_key: `RS-ii8vx2k4m9pq/${topic.toLowerCase().replace(/\s+/g, '-')}`,
    source: 'reported',
    state: 'recorded',
    details: {topic: `topic:${topic}`} as Result['details'],
    project: 'prj_eu_fee_launch',
    step: stepId(5),
    attribution: {member: ana, agent: claudeCode, device: {id: 'dev_ana', name: 'ana-mbp', kind: 'local'}, session: null, trust: 'mcp_device', at: '2026-12-21T08:40:00Z'},
    unattributed: false,
    checks: [],
    approvals: [],
    recorded_at: '2026-12-21T08:40:00Z',
    version: 1,
    ...overrides,
  } as Result;
}
