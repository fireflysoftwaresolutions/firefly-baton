import {describe, expect, it} from 'vitest';
import {ana, ben, lea, run, session} from 'baton-ui/testing';
import type {Problem, Run, Session, Step} from 'baton-ui';
import {ApiError} from '../../core/api';
import {actToast, carryBannerOf, carryChoices, carryRefusal, closeConsequence, closeRefusal, stepRefusal} from './run-control-words';

// The words of the run controls (docs/design/run-view.md, Run controls): what each refusal says, what each done move
// says in its toast, the orphaned run's banner and which of the owner's sessions a carry may go to.

const now = new Date('2026-12-21T09:43:30Z');
const zone = 'Europe/Madrid';
/** Lea reads the Run view. */
const context = {project: 'EU fee launch', now, zone, reader: lea.id};
const refused = (status: number, slug: string, extra: Partial<Problem> = {}) => new ApiError(status, {type: `https://baton.firefly.dev/problems/${slug}`, title: slug, status, ...extra} as Problem, null);
const leaCode = {id: 'agt_lea_code', host_kind: 'claude-code', label: 'Claude Code'};
const numbered = (of: Run, number: number): Step => of.steps.find((one) => one.number === number)!;
const withSix = (fields: Partial<Step>): Run => run({steps: run().steps.map((one) => (one.number === 6 ? {...one, ...fields} : one)) as Run['steps']});

describe('run control words', () => {
  it('says each refusal of Start step 6 in one sentence, from the step as baton reads it again', () => {
    const pending = numbered(withSix({state: 'pending', assignee: {kind: 'agent', member: lea, agent: leaCode, team: null}}), 6);
    const say = (failure: ApiError, step = pending, of = run()) => stepRefusal('start', failure, step, of, context).text;
    expect(say(refused(409, 'entry-criteria-unmet', {detail: 'Step 6 cannot start yet: it needs 5. Extract findings with citations closed.'}))).toBe('Step 6 cannot start yet: it needs 5. Extract findings with citations closed.');
    const startedByAna = numbered(withSix({state: 'running', started_at: '2026-12-21T09:43:00Z', assignee: {kind: 'person', member: ana, agent: null, team: null}}), 6);
    expect(say(refused(409, 'transition-not-allowed'), startedByAna)).toBe('Step 6 is running now: Ana Ruiz has it, since 10:43.');
    const bens = numbered(withSix({state: 'pending', assignee: {kind: 'person', member: ben, agent: null, team: null}}), 6);
    expect(say(refused(403, 'forbidden'), bens)).toBe('Step 6 is Ben Okafor’s now, so Ben or Ana Ruiz, the run’s owner, starts it.');
    expect(say(refused(409, 'run-in-another-project', {detail: 'This run belongs to EU fee launch (acme/eu-fee-launch): start, close, resume or carry its steps from a session in that project.'}))).toBe(
      'This run belongs to EU fee launch (acme/eu-fee-launch): start, close, resume or carry its steps from a session in that project.',
    );
    expect(say(refused(409, 'archived-project'))).toBe('EU fee launch is archived: its runs take no changes.');
    expect(say(refused(404, 'not-found'))).toBe('This run no longer exists, or you cannot see it.');
    // The shared sentences of console.md, Errors.
    expect(say(refused(503, 'unavailable'))).toBe('baton is read-only right now. Your change was not saved; try again in a moment.');
    expect(say(new ApiError(0, null, null))).toBe('baton did not answer, so nothing changed. Try again in a moment.');
  });

  it('says a step her own agent started first is hers, never in the third person', () => {
    const startedByHerAgent = numbered(withSix({state: 'running', started_at: '2026-12-21T09:43:00Z', assignee: {kind: 'agent', member: lea, agent: leaCode, team: null}}), 6);
    expect(stepRefusal('start', refused(409, 'transition-not-allowed'), startedByHerAgent, run(), context).text).toBe('Step 6 is running now: it is yours, since 10:43.');
  });

  it('says the refusals of a move: a short reason, and a step someone moved first', () => {
    const done = numbered(withSix({state: 'done', ended_at: '2026-12-21T09:44:00Z'}), 6);
    expect(stepRefusal('block', refused(422, 'reason-required'), done, run(), context).text).toBe('Write a reason of at least 10 characters.');
    expect(stepRefusal('unblock', refused(409, 'transition-not-allowed'), done, run(), context).text).toBe('Step 6 is done now: it closed at 10:44.');
    expect(stepRefusal('skip', refused(409, 'archived-project'), done, run(), context).text).toBe('EU fee launch is archived: its runs take no changes.');
  });

  it('says why a close was refused, with what is still missing and that changes requested needs no check', () => {
    const failure = refused(409, 'exit-criteria-unmet', {detail: 'Step 6 cannot close yet: it needs a passed fact check of every finding, by someone other than its author.', missing: ['a passed fact check of DE fees', 'a passed fact check of FR fees']});
    expect(closeRefusal(failure, numbered(run(), 6))).toEqual({
      lines: ['Step 6 cannot close yet: it needs a passed fact check of every finding, by someone other than its author.', 'Still missing: a passed fact check of DE fees and a passed fact check of FR fees.'],
      hint: 'Closing as Changes requested needs no check.',
      failure,
    });
  });

  it('says what a close leads to before it is sent', () => {
    const six = numbered(run(), 6);
    expect(closeConsequence(six, run(), 'done')).toBe('Step 6 closes as Done, and 7. Write the report is ready for Ana Ruiz’s Claude Code agent.');
    expect(closeConsequence(six, run(), 'changes_requested')).toBe('Step 6 closes as Changes requested, and 5. Extract findings with citations runs again for Ana Ruiz.');
  });

  it('says in a toast what each move did, from the run as baton reads it after', () => {
    const before = numbered(run(), 6);
    const after = (fields: Partial<Step>, more: (one: Step) => Step = (one) => one) => run({steps: run().steps.map((one) => more(one.number === 6 ? {...one, ...fields} : one)) as Run['steps']});
    expect(actToast('start', before, after({state: 'running'}))).toBe('Started step 6, Fact check.');
    expect(actToast('block', before, after({state: 'blocked'}))).toBe('Blocked step 6. Its row says what it waits for.');
    expect(actToast('unblock', before, after({state: 'running'}))).toBe('Step 6 runs again.');
    expect(actToast('close', before, after({state: 'done', outcome: 'done'}), 'done')).toBe('Closed step 6 as Done. 7. Write the report is ready for Ana Ruiz’s Claude Code agent.');
    expect(actToast('close', before, after({state: 'done', outcome: 'changes_requested'}), 'changes_requested')).toBe('Closed step 6 as Changes requested. Step 5 runs again.');
    const four = numbered(run(), 4);
    // Step 4 skipped while 5 and after still wait: the toast names the next one.
    const skipped = run({steps: run().steps.map((one) => (one.number === 5 || one.number === 6 ? {...one, state: 'pending' as const} : one)) as Run['steps']});
    expect(actToast('skip', {...four, state: 'pending'}, skipped)).toBe('Skipped step 4. 5. Extract findings with citations is next.');
    const five = numbered(run(), 5);
    expect(actToast('reopen', five, after({needs_recheck: true}))).toBe('Reopened step 5. Step 6 needs a recheck.');
    expect(actToast('reopen', five, run())).toBe('Reopened step 5.');
  });

  it('puts the carry banner on an orphaned run for its owner only, naming the session that ended', () => {
    const orphaned = run({goal: {text: 'Fee table refresh', author: lea}, owner: lea, state: 'orphaned', session: 'ses_lea_old'});
    const ended = session({id: 'ses_lea_old', member: lea, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local', platform: 'macOS 15'}, state: 'ended', ended_at: '2026-12-19T16:05:00Z'});
    const banner = carryBannerOf(orphaned, ended, {reader: lea.id, project: 'EU fee launch', now, zone, past: false});
    expect(banner).toEqual({
      lead: 'Nothing runs Fee table refresh: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05.',
      next: 'Carry it into a session of EU fee launch to go on.',
      command: `baton run carry ${orphaned.id}`,
      primary: true,
    });
    expect(carryBannerOf(orphaned, null, {reader: lea.id, project: 'EU fee launch', now, zone, past: false})?.lead).toBe('Nothing runs Fee table refresh: its session ended.');
    expect(carryBannerOf(orphaned, ended, {reader: ana.id, project: 'EU fee launch', now, zone, past: false})).toBeNull();
    expect(carryBannerOf(orphaned, ended, {reader: lea.id, project: 'EU fee launch', now, zone, past: true})).toBeNull();
    expect(carryBannerOf(run({owner: lea}), null, {reader: lea.id, project: 'EU fee launch', now, zone, past: false})).toBeNull();
    // A run she started from the console runs in her console session: the same banner, its button secondary.
    const inConsole = run({goal: {text: 'Fee check', author: lea}, owner: lea, session: 'ses_lea_console', steps: []});
    const signIn = session({id: 'ses_lea_console', member: lea, host_kind: 'direct', device: {id: null, name: 'web console', kind: 'web_console', platform: null}, project: null});
    expect(carryBannerOf(inConsole, null, {reader: lea.id, project: 'EU fee launch', now, zone, past: false})).toBeNull();
    expect(carryBannerOf(inConsole, signIn, {reader: lea.id, project: 'EU fee launch', now, zone, past: false})).toEqual({
      lead: 'Fee check runs in your console session.',
      next: 'Carry it into a session of EU fee launch so your agent works on it.',
      command: `baton run carry ${inConsole.id}`,
      primary: false,
    });
  });

  it('offers the carry only the owner’s sessions of the run’s project, coding first and the latest chosen; her others listed apart; never a console sign-in', () => {
    const mine = (id: string, fields: Partial<Session>) => session({id, member: lea, ...fields});
    const cowork = mine('ses_lea_cowork', {host_kind: 'mcp:claude-ai', agent: {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: {id: null, name: 'Claude', kind: 'connector', platform: null}, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}, last_seen_at: '2026-12-21T09:41:30Z'});
    const code = mine('ses_lea_cc', {project: {id: 'prj_payments', key: 'acme/payments'}, last_seen_at: '2026-12-21T09:43:27Z'});
    const terminal = mine('ses_lea_terminal', {host_kind: 'direct', agent: {id: 'agt_lea_direct', host_kind: 'direct', label: ''}, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}});
    const signIn = mine('ses_lea_console', {host_kind: 'direct', device: {id: null, name: 'web console', kind: 'web_console', platform: null}, project: null});
    const choices = carryChoices([signIn, code, cowork, terminal], 'prj_eu_fee_launch');
    expect(choices.here.map((one) => one.id)).toEqual(['ses_lea_cowork']);
    expect(choices.elsewhere.map((one) => one.id)).toEqual(['ses_lea_cc']);
    expect(choices.chosen).toBe('ses_lea_cowork');
    const inProject = carryChoices([cowork, {...code, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}}], 'prj_eu_fee_launch');
    expect(inProject.here.map((one) => one.id)).toEqual(['ses_lea_cc', 'ses_lea_cowork']);
    expect(inProject.chosen).toBe('ses_lea_cc');
  });

  it('says each refusal of a carry, naming the run, the session and the projects', () => {
    const words = {run: 'Fee table refresh', owner: 'Lea Park', session: 'Claude Code on lea-mbp', sessionProject: 'Payments', project: 'EU fee launch'};
    const say = (failure: ApiError) => carryRefusal(failure, words).text;
    expect(say(refused(409, 'run-in-another-project', {detail: 'Fee table refresh belongs to EU fee launch (acme/eu-fee-launch).'}))).toBe('Fee table refresh belongs to EU fee launch, and Claude Code on lea-mbp works in Payments. Carry it into a session of EU fee launch.');
    expect(say(refused(404, 'not-found'))).toBe('Claude Code on lea-mbp ended before you carried the run. Nothing changed; choose a session again.');
    expect(say(refused(409, 'transition-not-allowed'))).toBe('Fee table refresh runs again: it was carried first, so nothing changed.');
    expect(carryRefusal(refused(409, 'transition-not-allowed'), {...words, carriedInto: {session: 'Claude Cowork', at: '10:43'}}).text).toBe('Fee table refresh runs again: your Claude Cowork carried it at 10:43.');
    expect(say(refused(403, 'forbidden'))).toBe('Only Lea Park, its owner, carries Fee table refresh.');
  });
});
