// The run controls' calls for the fixture world (docs/design/run-view.md, Run controls; AC-453, AC-456), as the
// server answers them for Lea's console sign-in session, which works in no project (D654): transitionStep on the
// EU fee benchmarks run, startRun naming a project, and carryRun of her orphaned run Fee table refresh into a live
// session of hers, refused with 409 run-in-another-project for a session of another project (D655). Test data only.
import type {Run, Session, Step} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule, Scenario} from '../server.ts';
import {at, members, ref, type Person, type World} from '../world.ts';
import {runOf, planWorkState} from '../worlds/plan-work.ts';
import {BENCHMARKS_RUN, runsState} from '../worlds/runs.ts';

const LAUNCH = {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch', name: 'EU fee launch'};
const PAYMENTS = {id: 'prj_payments', key: 'acme/payments'};
export const FEE_REFRESH_RUN = 'run_01jfb0q4z6x8n2m4k6h8g0fee1';
/** The session that ran Fee table refresh: Lea's Claude Code on lea-mbp, ended on Dec 19 at 17:05 in Madrid. */
const ENDED_SESSION = 'ses_lea_fees_dec19';

const state: {runs: Map<string, Run>; ended: Session | null; next: number} = {runs: new Map(), ended: null, next: 1};
const ours = (scenario: Scenario) => scenario.startsWith('run-controls');

/** Fee table refresh: Lea's run of EU fee launch, 2 of 4 steps done, orphaned since its session ended on Dec 19. */
function feeRefresh(): Run {
  const step = (number: number, name: string, fields: Partial<Step>): Step => ({id: `stp_01jfb0q4z6x8n2m4k6h8g0fe0${number}`, number, name, state: 'pending', depends_on: number > 1 ? [number - 1] : [], needs_recheck: false, skip_reason: null, version: 1, ...fields});
  return {
    id: FEE_REFRESH_RUN,
    session: ENDED_SESSION,
    owner: ref('lea'),
    project: LAUNCH.id,
    plan: null,
    item: null,
    goal: {text: 'Fee table refresh', author: ref('lea')},
    mode: 'auto',
    state: 'orphaned',
    headline: 'now 3. Update the fee table',
    progress: {done: 2, counted: 4, skipped: 0, running: [], active_minutes: 75},
    started_at: '2026-12-19T14:20:00Z',
    started_by: {member: ref('lea'), agent: null, device: null, session: null, trust: 'console', at: '2026-12-19T14:20:00Z'},
    ended_at: null,
    ended_by: null,
    end_reason: null,
    version: 4,
    playbook: null,
    playbook_withdrawn_by: null,
    steps: [
      step(1, 'Read the acquirers’ price lists', {state: 'done', outcome: 'done', ended_at: '2026-12-19T15:10:00Z'}),
      step(2, 'Compare them with last month', {state: 'done', outcome: 'done', ended_at: '2026-12-19T15:55:00Z'}),
      step(3, 'Update the fee table', {}),
      step(4, 'Tell the pricing team', {}),
    ],
  } as unknown as Run;
}

export function reset(reader: Person, scenario: Scenario, world: World): void {
  state.runs.clear();
  state.ended = null;
  state.next = 1;
  runsState.moves = {};
  if (!ours(scenario) || reader !== 'lea') return;
  state.runs.set(FEE_REFRESH_RUN, feeRefresh());
  const code = world.sessions.find((one) => one.id === 'ses_lea_cc');
  if (code) {
    // The session that ran Fee table refresh: the same agent on the same laptop, two days ago.
    state.ended = {...code, id: ENDED_SESSION, project: {id: LAUNCH.id, key: LAUNCH.key}, state: 'ended', run: null, lanes: [], claims_held: 0, started_at: '2026-12-19T14:15:00Z', last_seen_at: '2026-12-19T16:05:00Z', ended_at: '2026-12-19T16:05:00Z'} as Session;
    // AC-456: her Claude Code session works in EU fee launch; in the stale scenario the console's list says so too.
    if (scenario === 'run-controls-carry' || scenario === 'run-controls-stale') code.project = {id: LAUNCH.id, key: LAUNCH.key};
  }
}

const runControls: RouteModule = async ({path, method, reader, scenario, world, json, problem, body, emit}) => {
  if (!ours(scenario)) return false;
  const me = members[reader].id;
  const consoleSession = world.sessions.find((one) => one.device.kind === 'web_console' && one.member?.id === me) ?? null;

  if (method === 'GET' && path === `/v1/sessions/${ENDED_SESSION}` && state.ended) return (json(200, state.ended), true);
  const read = /^\/v1\/runs\/(run_[0-9a-z]+)$/.exec(path);
  if (method === 'GET' && read && state.runs.has(read[1])) return (json(200, state.runs.get(read[1])), true);

  // startRun from the console's sign-in session: any project she may see, one live run per session.
  if (method === 'POST' && path === '/v1/runs') {
    const input = (await body()) as {goal?: string; project?: string};
    if (typeof input.goal !== 'string' || !input.goal.trim() || input.goal.length > 2000) return (problem(422, 'validation', {errors: [{pointer: '/goal', message: 'Write what the run is for.'}]}), true);
    if (input.project !== LAUNCH.id) return (problem(404, 'not-found'), true);
    if (consoleSession?.run) return (problem(409, 'transition-not-allowed', {detail: 'This session already runs a run.'}), true);
    const id = `run_01jfb0q4z6x8n2m4k6h8g0dfc${state.next++}`;
    const started: Run = {...feeRefresh(), id, session: consoleSession?.id ?? null, goal: {text: input.goal.trim(), author: ref(reader)}, owner: ref(reader), state: 'running', headline: 'no steps yet', progress: {done: 0, counted: 0, skipped: 0, running: [], active_minutes: 0}, started_at: at(0), started_by: {member: ref(reader), agent: null, device: null, session: consoleSession?.id ?? null, trust: 'console', at: at(0)}, version: 1, steps: []} as unknown as Run;
    state.runs.set(id, started);
    if (consoleSession) consoleSession.run = {id, goal: started.goal.text, headline: 'no steps yet'} as Session['run'];
    emit('run.started', `run:${id}`, LAUNCH.id);
    return (json(201, started), true);
  }

  // carryRun: only into a live session of hers in the run's project (D542, D655); the console's own session passes.
  const carry = /^\/v1\/runs\/(run_[0-9a-z]+):carry$/.exec(path);
  if (method === 'POST' && carry) {
    const run = state.runs.get(carry[1]);
    if (!run) return (problem(404, 'not-found'), true);
    if (run.owner.id !== me) return (problem(403, 'forbidden'), true);
    if (run.state !== 'orphaned' && run.session !== consoleSession?.id) return (problem(409, 'transition-not-allowed'), true);
    const input = (await body()) as {session?: string};
    const target = world.sessions.find((one) => one.id === input.session && one.member?.id === me && one.state !== 'ended');
    if (!target) return (problem(404, 'not-found', {detail: 'No such session.'}), true);
    // The stale scenario: the session moved to Payments after the console listed it.
    if (scenario === 'run-controls-stale' && target.id === 'ses_lea_cc') target.project = {...PAYMENTS};
    if (target.project && target.project.id !== run.project) return (problem(409, 'run-in-another-project', {detail: `${run.goal.text} belongs to ${LAUNCH.name} (${LAUNCH.key}): carry it into a session of that project.`}), true);
    const carried = {...run, state: 'running', session: target.id, version: run.version + 1} as Run;
    state.runs.set(run.id, carried);
    emit('run.carried', `run:${run.id}`, LAUNCH.id);
    return (json(200, carried), true);
  }

  // transitionStep on EU fee benchmarks: the step's assignee or the run's owner, by the step state machine.
  const move = /^\/v1\/runs\/(run_[0-9a-z]+)\/steps\/(stp_[0-9a-z]+)\/transitions$/.exec(path);
  if (method === 'POST' && move && move[1] === BENCHMARKS_RUN) {
    const run = runOf(planWorkState.world, BENCHMARKS_RUN)!;
    const step = run.steps.find((one) => one.id === move[2]);
    if (!step) return (problem(404, 'not-found'), true);
    if (step.assignee?.member?.id !== me && run.owner.id !== me) return (problem(403, 'forbidden'), true);
    const input = (await body()) as {event?: string; reason?: string; glyph?: string; text?: string; results?: string[]; outcome?: string};
    const needsReason = input.event === 'block' || input.event === 'skip' || input.event === 'reopen';
    if (needsReason && (typeof input.reason !== 'string' || input.reason.trim().length < 10)) return (problem(422, 'reason-required'), true);
    const closed = (number: number) => ['done', 'skipped'].includes(run.steps.find((one) => one.number === number)?.state ?? 'done');
    const change: Partial<Step> | null =
      input.event === 'start' && step.state === 'pending'
        ? step.depends_on.every(closed)
          ? {state: 'running', started_at: at(1)}
          : null
        : input.event === 'block' && step.state === 'running'
          ? {state: 'blocked', needs: [{type: 'decision', detail: input.reason!.trim()}]}
          : input.event === 'unblock' && step.state === 'blocked'
            ? {state: 'running', needs: []}
            : input.event === 'close' && step.state === 'running'
              ? {state: 'done', outcome: input.outcome ?? 'done', ended_at: at(2)}
              : input.event === 'skip' && step.optional && ['pending', 'running', 'blocked'].includes(step.state)
                ? {state: 'skipped', skip_reason: {text: input.reason!.trim(), author: ref(reader)}, ended_at: at(2)}
                : input.event === 'reopen' && (step.state === 'done' || step.state === 'skipped')
                  ? {state: 'running', started_at: at(2), ended_at: null}
                  : null;
    if (input.event === 'start' && step.state === 'pending' && !change) {
      const waiting = run.steps.find((one) => step.depends_on.includes(one.number) && !closed(one.number))!;
      return (problem(409, 'entry-criteria-unmet', {detail: `Step ${step.number} cannot start yet: it needs ${waiting.number}. ${waiting.name} closed.`}), true);
    }
    if (input.event === 'close' && (!input.glyph || (!input.text?.trim() && !input.results?.length))) return (problem(422, 'validation', {errors: [{pointer: '/text', message: 'close needs glyph and text or results'}]}), true);
    if (!change) return (problem(409, 'transition-not-allowed', {allowed_transitions: []}), true);
    runsState.moves[step.number] = {...runsState.moves[step.number], ...change};
    emit('step.transitioned', `step:${step.id}`, LAUNCH.id);
    return (json(200, {...step, ...change, version: step.version + 1}), true);
  }
  return false;
};

export default runControls;
