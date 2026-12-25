import type {Lane, Run, Session} from 'baton-ui';

/** The step a lane runs, as its run names it: its number, its name and the run's number of steps. */
export interface StepFacts {
  readonly number: number;
  readonly name: string;
  readonly of: number;
}

/**
 * The running steps of a run, by step id, for the lines that name a sub-agent's step. Only a run of the project the
 * reader looks at names a step: a session of another project never stands for this project's step (R54.12).
 */
export function runStepFacts(run: Run, projectId: string | null): ReadonlyMap<string, StepFacts> {
  const facts = new Map<string, StepFacts>();
  if (projectId && run.project !== projectId) return facts;
  for (const step of run.steps) {
    if (step.state === 'running') facts.set(step.id, {number: step.number, name: step.name, of: run.steps.length});
  }
  return facts;
}

const ENDED: Record<NonNullable<Lane['outcome']>, string> = {done: 'Finished', unverified: 'Ended unverified', stopped: 'Stopped', lost: 'Lost'};

/** A session's sub-agents in its sheet: each live one whole, then the ended ones with how each ended (D932). */
export interface SheetSubAgents {
  readonly live: readonly {readonly id: string; readonly label: string; readonly doing: string; readonly scope: string | null; readonly since: string}[];
  readonly ended: readonly {readonly id: string; readonly label: string; readonly ended: string}[];
}

/**
 * The live sub-agents in the order they started, each with its step words ("Write tests, step 3 of 5"), the session's
 * activity when it belongs to the lane, or "No step named", and its scope in words; then the ended ones, the latest
 * first, "Finished at 10:40". Never a step or lane id.
 */
export function sheetSubAgents(session: Session, steps: ReadonlyMap<string, StepFacts>, clock: (at: Date) => string): SheetSubAgents {
  const lanes = session.lanes ?? [];
  const live = lanes
    .filter((lane) => !lane.ended_at)
    .sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at))
    .map((lane) => {
      const step = lane.step ? steps.get(lane.step) : undefined;
      const doing = step ? `${step.name}, step ${step.number} of ${step.of}` : session.current_activity?.lane === lane.id ? session.current_activity.title : 'No step named';
      const patterns = lane.scope_patterns ?? [];
      const scope = patterns.length ? patterns.join(', ') : null;
      return {id: lane.id, label: lane.label, doing, scope, since: `since ${clock(new Date(lane.started_at))}`};
    });
  const ended = lanes
    .filter((lane): lane is Lane & {ended_at: string} => !!lane.ended_at)
    .sort((a, b) => Date.parse(b.ended_at) - Date.parse(a.ended_at))
    .map((lane) => ({id: lane.id, label: lane.label, ended: `${ENDED[lane.outcome ?? 'stopped']} at ${clock(new Date(lane.ended_at))}`}));
  return {live, ended};
}
