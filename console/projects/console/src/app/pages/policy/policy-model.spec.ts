import type {PolicyDocument} from 'baton-ui';
import {session} from 'baton-ui/testing';
import {changeLine, changeMeaning, changedFields, conflictLine, numberProblem, overridesOf, patternProblem, reach, repositoriesLine, unchangedSessions, unsavedField, unsavedSummary, versionContext} from './policy-model';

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
  it('says the version in force, who saved it, when and why', () => {
    const now = new Date('2026-12-21T09:42:00Z');
    const policy = {version: 6, created_at: '2026-12-18T09:00:00Z', created_by: {member: {id: 'mbr_lea', display_name: 'Lea Park'}}, reason: {text: 'Shorter wait for the launch week'}};
    expect(versionContext(policy, now, 'Europe/Madrid')).toBe('Version 6 by Lea Park, Dec 18: “Shorter wait for the launch week”');
    expect(versionContext({version: 1, created_at: '2026-12-21T08:00:00Z'}, now, 'Europe/Madrid')).toBe('Version 1, today');
  });

  it('lists the changed fields in form order and says each change in the form’s words', () => {
    const before = document();
    const after = document({enforcement: 'enforce', wait_minutes: 20, exempt_paths: ['uv.lock', '**/dist/**']});
    expect(changedFields(before, after)).toEqual(['enforcement', 'wait_minutes', 'exempt_paths']);
    expect(changeLine('enforcement', before, after)).toBe('when two agents want the same part, Warn to Stop');
    expect(changeLine('wait_minutes', before, after)).toBe('waiting in line, 30 minutes to 20 minutes');
    expect(unsavedSummary(['enforcement'], before, after)).toBe('1 change not saved: when two agents want the same part, Warn to Stop.');
    expect(unsavedSummary(['enforcement', 'wait_minutes'], before, after)).toBe('2 changes not saved: when two agents want the same part, Warn to Stop; waiting in line, 30 minutes to 20 minutes.');
    expect(unsavedField('enforcement', before, after)).toBe('Not saved: you changed this from Warn to Stop');
  });

  it('says what someone else changed meanwhile, by their first name', () => {
    expect(conflictLine('Raj Mehta', 'wait_minutes', document(), document({wait_minutes: 20}))).toBe('Raj changed waiting in line from 30 minutes to 20 minutes.');
  });

  it('gives each number its range in the field’s own unit', () => {
    expect(numberProblem('lease_minutes', 90)).toBe('Use 2 to 60 minutes.');
    expect(numberProblem('max_hold_minutes', 4321)).toBe('Use 15 to 4,320 minutes.');
    expect(numberProblem('lock_hours', 1.5)).toBe('Use 1 to 72 hours.');
    expect(numberProblem('lease_minutes', 10)).toBeNull();
  });

  it('names the repositories the path rules apply to, or says there is none', () => {
    expect(repositoriesLine(['acme/fee-engine'], 'EU fee launch')).toBe('These apply only to acme/fee-engine, the project’s one repository.');
    expect(repositoriesLine(['acme/payments', 'acme/payments-docs'], 'Payments')).toBe('These apply only to the project’s 2 repositories: acme/payments and acme/payments-docs.');
    expect(repositoriesLine([], 'Fee pricing study')).toBe('Fee pricing study has no repository, so these apply to none of its sources yet.');
  });

  it('says what an enforcement change means and whom it does not change', () => {
    expect(changeMeaning('enforcement', document({enforcement: 'enforce'}), 'EU fee launch')).toEqual([
      'Coding agents in EU fee launch are stopped, not warned, when they edit a path someone holds.',
      'Claims on documents, data and questions stay advisory: an edit in Word or Excel is never stopped.',
    ]);
    const sessions = [
      session({id: 'a'}),
      session({id: 'b', member: {id: 'mem_cara', display_name: 'Cara Lind'}, enforcement_cap: 'advise'}),
      session({id: 'c', device: {name: 'Claude', kind: 'connector'}}),
      session({id: 'd', state: 'ended'}),
    ];
    expect(reach(sessions)).toBe('It affects 2 people and 3 live agent sessions.');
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
