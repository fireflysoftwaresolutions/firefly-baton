// The runs that Payments sessions run through their sub-agents (world.ts, RUNNING_STEPS): Ana's Refunds split and
// Lea's Ledger export paging, as getRun answers them, so a session sheet names its sub-agents' steps.
import type {Run} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {RouteModule} from '../server.ts';
import {RUNNING_STEPS, at, runHeadline} from '../world.ts';

const sessionRuns: RouteModule = ({path, method, world, json}) => {
  if (method !== 'GET') return false;
  const match = /^\/v1\/runs\/(run_ses_[a-z_]+)$/.exec(path);
  if (!match) return false;
  const running = Object.values(RUNNING_STEPS).find((step) => step.run.id === match[1]);
  const session = world.sessions.find((one) => one.run?.id === match[1]);
  if (!running || !session) return false;
  const steps = Array.from({length: running.of}, (_, index) => {
    const number = index + 1;
    const state = number < running.number ? 'done' : number === running.number ? 'running' : 'pending';
    return {id: number === running.number ? running.id : `${match[1]}_step_${number}`, number, name: number === running.number ? running.name : `Step ${number}`, state, depends_on: number > 1 ? [number - 1] : [], needs_recheck: false, version: 1};
  });
  const run = {
    id: running.run.id,
    session: session.id,
    owner: running.run.goal.author,
    project: session.project?.id ?? null,
    goal: running.run.goal,
    mode: 'auto',
    state: 'running',
    headline: runHeadline(running.run.id),
    progress: {done: running.number - 1, counted: running.of, skipped: 0, running: [running.number], active_minutes: 30},
    started_at: at(-40),
    ended_at: null,
    ended_by: null,
    end_reason: null,
    version: 1,
    playbook_withdrawn_by: null,
    steps,
  } as unknown as Run;
  json(200, run);
  return true;
};

export default sessionRuns;
