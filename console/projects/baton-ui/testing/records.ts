// Records for component tests, shaped by the generated API types. Test data only: nothing here ships.
import type {Claim, HolderSummary, MemberRef, Session} from '../src/lib/api';

export const ana: MemberRef = {id: 'mem_ana', display_name: 'Ana Ruiz'};
export const ben: MemberRef = {id: 'mem_ben', display_name: 'Ben Okafor'};
export const lea: MemberRef = {id: 'mem_lea', display_name: 'Lea Park'};

export function holder(member: MemberRef | null, overrides: Partial<HolderSummary> = {}): HolderSummary {
  return {
    member,
    your_other_session: false,
    agent: {id: 'agt_1', host_kind: 'claude_code', label: 'Claude Code'},
    device: {id: 'dev_1', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
    session: {id: 'ses_1', host_kind: 'claude_code', started_at: '2026-12-21T08:58:00Z', state: 'active'},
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
    agent: {id: 'agt_1', host_kind: 'claude_code', label: 'Claude Code'},
    device: {id: 'dev_1', name: 'ana-mbp', kind: 'local', platform: 'macOS 15'},
    project: {id: 'prj_payments', key: 'acme/payments'},
    host_kind: 'claude_code',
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
