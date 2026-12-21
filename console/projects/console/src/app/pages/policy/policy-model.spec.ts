import type {PolicyDocument} from 'baton-ui';
import {session} from 'baton-ui/testing';
import {changeLine, changeMeaning, changedFields, overridesOf, patternProblem, policyAnswer, reach, unchangedSessions, unsavedSummary} from './policy-model';

const document = (extra: Partial<PolicyDocument> = {}): PolicyDocument => ({
  kinds_needing_claims: ['path', 'item', 'named'],
  enforcement: 'advise',
  lease_minutes: 10,
  max_hold_minutes: 480,
  wait_minutes: 30,
  lock_hours: 8,
  auto_claim: true,
  auto_mode: 'exclusive',
  exempt_paths: ['uv.lock'],
  shared_paths: ['CHANGELOG.md'],
  fail: 'open',
  handoff_window_hours: 16,
  request_due_hours: 24,
  path_case: 'insensitive',
  store_quotes: false,
  connector_claim_lease_minutes: 70,
  approvals: {agent_approvals_for: [], single_member_self_approval: true, plan_approvers: 'maintainers'},
  ...extra,
});

describe('policy model', () => {
  it('answers what the project follows', () => {
    expect(policyAnswer('Payments', document())).toBe('Payments warns on conflicts (advise). Claims last 10 minutes and renew with heartbeats.');
    expect(policyAnswer('Payments', document({enforcement: 'enforce', lease_minutes: 1}))).toBe('Payments stops edits on conflicts (enforce). Claims last 1 minute and renew with heartbeats.');
  });

  it('lists the changed fields in form order and says each change in words', () => {
    const before = document();
    const after = document({enforcement: 'enforce', lease_minutes: 15, exempt_paths: ['uv.lock', '**/dist/**']});
    expect(changedFields(before, after)).toEqual(['enforcement', 'lease_minutes', 'exempt_paths']);
    expect(changeLine('enforcement', before, after)).toBe('Enforcement: advise to enforce');
    expect(changeLine('lease_minutes', before, after)).toBe('Lease time: 10 minutes to 15 minutes');
    expect(unsavedSummary(['enforcement'], before, after, 'Payments')).toBe(
      '1 unsaved change. Enforcement: advise to enforce. Nothing changes for Payments until you save it with a reason.',
    );
  });

  it('says what an enforcement change means and whom it does not change', () => {
    expect(changeMeaning('enforcement', document({enforcement: 'enforce'}), 'Payments')).toBe('Agents in Payments will be stopped, not warned, when they edit a path someone else holds.');
    const sessions = [
      session({id: 'a'}),
      session({id: 'b', member: {id: 'mem_cara', display_name: 'Cara Lind'}, enforcement_cap: 'advise'}),
      session({id: 'c', device: {name: 'Claude', kind: 'connector'}}),
      session({id: 'd', state: 'ended'}),
    ];
    expect(reach(sessions, 'Payments')).toBe('This affects 2 people and 3 live sessions in Payments.');
    expect(unchangedSessions(sessions, ['enforcement'])).toEqual(['Cara Lind’s cloud session has no runner identity, so it still only warns.', 'Chat sessions edit no files.']);
    expect(unchangedSessions(sessions, ['lease_minutes'])).toEqual([]);
  });

  it('accepts the claim pattern language and says what is wrong otherwise', () => {
    expect(['uv.lock', '**/dist/**', 'src/*.sql', 'src/billing/', '**'].map(patternProblem)).toEqual([null, null, null, null, null]);
    const rule = 'Use literal names, * inside a name or ** across folders. ? [ ] { } and \\ are not allowed.';
    expect(['src/?.py', 'src/[ab].py', 'src/{a,b}', 'src\\a', '/abs', 'src/**x', 'a//b', '../up'].map(patternProblem)).toEqual(Array(8).fill(rule));
    expect(patternProblem('  ')).toBe('Write a path or a pattern.');
  });

  it('stores only the fields set for the project', () => {
    expect(overridesOf(document({enforcement: 'enforce', lease_minutes: 15}), new Set(['enforcement']))).toEqual({enforcement: 'enforce'});
  });
});
