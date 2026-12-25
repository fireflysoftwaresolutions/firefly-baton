import {canReceive, isCodingSession, listOf, outcomeWord, possessive, problemSlug, said, saidFor, sessionName, timePhrase, firstName, type CarryBanner, type FailureDetails, type Run, type Said, type Session, type Step, type StepMove} from 'baton-ui';
import type {ApiError} from '../../core/api';

// The words of the Run view's run controls (docs/design/run-view.md, Run controls; console.md, Errors): one sentence
// per refusal, a toast per done move, the orphaned run's banner and the sessions a carry may go to. Every sentence
// comes from the problem the API answered and the run as baton reads it again, never a guess. A refusal keeps its
// failure, so Copy details shows beside the generic sentence the console has for a problem it has no words for.

const STATE_WORDS: Record<Step['state'], string> = {pending: 'pending', running: 'running', blocked: 'blocked', done: 'done', skipped: 'skipped', unverified: 'unverified'};

const clock = (iso: string, now: Date, zone: string) => timePhrase(new Date(iso), now, zone).replace(/^today at /, '');

/**
 * "Step 6 is running now: Ana Ruiz has it, since 10:43.": the step as someone else moved it first; "it is yours" when
 * it is the reader's, whom her own agent may have beaten to it.
 */
function stepNow(step: Step, reader: string | null, now: Date, zone: string): string {
  const head = `Step ${step.number} is ${STATE_WORDS[step.state]} now`;
  if ((step.state === 'done' || step.state === 'skipped') && step.ended_at) return `${head}: it closed at ${clock(step.ended_at, now, zone)}.`;
  const holder = step.assignee?.member;
  const since = step.started_at ? `, since ${clock(step.started_at, now, zone)}` : '';
  if ((step.state === 'running' || step.state === 'blocked') && holder) return `${head}: ${holder.id === reader ? 'it is yours' : `${holder.display_name} has it`}${since}.`;
  return `${head}.`;
}

/** What failed when baton gave no answer at all, or an answer the controls have no sentence of their own for. */
function fallback(failure: ApiError): Said {
  return saidFor(failure, 'baton did not answer, so nothing changed. Try again in a moment.');
}

/**
 * The refusal of Start step n or of a move, said in place (Start) or in its dialog (a move): `step` is the step as
 * baton reads it after the refusal, `run` the run it belongs to, `reader` the member reading it.
 */
export function stepRefusal(act: 'start' | StepMove, failure: ApiError, step: Step, run: Run, context: {project: string | null; reader: string | null; now: Date; zone: string}): Said {
  const problem = failure.problem;
  if (!problem) return fallback(failure);
  const project = context.project ?? 'This project';
  const says = (text: string) => said(text, failure);
  switch (problemSlug(problem)) {
    case 'entry-criteria-unmet':
    case 'run-in-another-project':
      return problem.detail ? says(problem.detail) : fallback(failure);
    case 'transition-not-allowed':
      return says(stepNow(step, context.reader, context.now, context.zone));
    case 'reason-required':
      return says('Write a reason of at least 10 characters.');
    case 'forbidden': {
      const holder = step.assignee?.member?.display_name;
      const owner = run.owner.display_name;
      return says(
        holder
          ? `Step ${step.number} is ${possessive(holder)} now, so ${firstName(holder)} or ${owner}, the run’s owner, ${act === 'start' ? 'starts' : 'moves'} it.`
          : `Only the step’s assignee or ${owner}, the run’s owner, ${act === 'start' ? 'starts' : 'moves'} step ${step.number}.`,
      );
    }
    case 'archived-project':
      return says(`${project} is archived: its runs take no changes.`);
    case 'not-found':
      return says('This run no longer exists, or you cannot see it.');
    default:
      return fallback(failure);
  }
}

/** A refused close as its dialog says it: its lines, then a hint, and the failure behind them for Copy details. */
export interface CloseRefusal {
  readonly lines: readonly string[];
  readonly hint: string | null;
  readonly failure: FailureDetails | null;
}

/** A refused close: the server's sentence, what is still missing, and that changes requested needs no check. */
export function closeRefusal(failure: ApiError, step: Step): CloseRefusal {
  const problem = failure.problem;
  if (problem && problemSlug(problem) === 'exit-criteria-unmet') {
    const missing = problem.missing ?? [];
    const back = step.outcomes?.find((one) => one !== 'done' && one !== 'approved');
    return {
      lines: [problem.detail ?? `Step ${step.number} cannot close yet.`, ...(missing.length ? [`Still missing: ${listOf(missing)}.`] : [])],
      hint: back ? `Closing as ${outcomeWord(back)} needs no check.` : null,
      failure,
    };
  }
  return {lines: [fallback(failure).text], hint: null, failure};
}

/** "7. Write the report is ready for Ana Ruiz’s Claude Code agent": who a step goes to next. */
function readyFor(target: Step): string {
  const person = target.assignee?.member?.display_name;
  const agent = target.assignee?.agent?.label;
  const named = `${target.number}. ${target.name}`;
  if (person && agent) return `${named} is ready for ${possessive(person)} ${agent} agent`;
  if (person) return `${named} is ready for ${person}`;
  return `${named} is next`;
}

function leadsTo(step: Step, run: Run, outcome: string): Step | null {
  const to = step.transitions?.find((one) => one.outcome === outcome)?.to ?? null;
  return to ? (run.steps.find((one) => one.number === to.number) ?? null) : null;
}

/** What the chosen outcome leads to, under the Close dialog's choices. */
export function closeConsequence(step: Step, run: Run, outcome: string): string {
  const target = leadsTo(step, run, outcome);
  const head = `Step ${step.number} closes as ${outcomeWord(outcome)}`;
  if (!target) return `${head}.`;
  if (target.number < step.number) {
    const who = target.assignee?.member?.display_name;
    return `${head}, and ${target.number}. ${target.name} runs again${who ? ` for ${who}` : ''}.`;
  }
  return `${head}, and ${readyFor(target)}.`;
}

/** The toast of a done start or move, from the step before and the run as baton reads it after. */
export function actToast(act: 'start' | StepMove, before: Step, after: Run, outcome?: string): string {
  const n = before.number;
  switch (act) {
    case 'start':
      return `Started step ${n}, ${before.name}.`;
    case 'block':
      return `Blocked step ${n}. Its row says what it waits for.`;
    case 'unblock':
      return `Step ${n} runs again.`;
    case 'skip': {
      const next = after.steps.find((one) => one.number > n && one.state !== 'done' && one.state !== 'skipped');
      return next ? `Skipped step ${n}. ${next.number}. ${next.name} is next.` : `Skipped step ${n}.`;
    }
    case 'reopen': {
      const recheck = after.steps.filter((one) => one.number !== n && one.needs_recheck).map((one) => `Step ${one.number}`);
      return recheck.length ? `Reopened step ${n}. ${listOf(recheck)} ${recheck.length === 1 ? 'needs' : 'need'} a recheck.` : `Reopened step ${n}.`;
    }
    case 'close': {
      const chosen = outcome ?? 'done';
      const closed = after.steps.find((one) => one.id === before.id);
      const approval = closed?.state === 'running' ? closed.needs?.find((need) => need.type === 'approval') : undefined;
      if (approval) return `Step ${n} waits for ${approval.detail}. baton asked for it in the inbox.`;
      const target = leadsTo(before, after, chosen);
      const head = `Closed step ${n} as ${outcomeWord(chosen)}.`;
      if (!target) return head;
      return target.number < n ? `${head} Step ${target.number} runs again.` : `${head} ${readyFor(target)}.`;
    }
  }
}

/**
 * The orphaned run's banner, for its owner at the present moment: an orphaned run names the session that ended;
 * a run in her console sign-in session says so, with a secondary button (docs/design/run-view.md, Carry). `owning`
 * is the run's session as baton reads it; null when it could not be read.
 */
export function carryBannerOf(run: Run, owning: Session | null, context: {reader: string | null; project: string | null; now: Date; zone: string; past: boolean}): CarryBanner | null {
  if (context.past || !context.reader || run.owner.id !== context.reader) return null;
  const name = run.goal.text;
  const project = context.project ?? 'its project';
  const command = `baton run carry ${run.id}`;
  const ended = owning?.id === run.session ? owning : null;
  if (run.state === 'orphaned') {
    const when = ended?.ended_at ? ` ${timePhrase(new Date(ended.ended_at), context.now, context.zone)}` : '';
    const lead = ended ? `Nothing runs ${name}: its session, ${sessionName(ended)}, ended${when}.` : `Nothing runs ${name}: its session ended.`;
    return {lead, next: `Carry it into a session of ${project} to go on.`, command, primary: true};
  }
  if (run.state === 'running' && ended?.device.kind === 'web_console' && ended.member?.id === context.reader) {
    return {lead: `${name} runs in your console session.`, next: `Carry it into a session of ${project} so your agent works on it.`, command, primary: false};
  }
  return null;
}

/**
 * The owner's live sessions a carry lists (D1125): those in the run's project, coding sessions first, then the most
 * recently active, the first one chosen; then her sessions in other projects, which the dialog shows disabled. Never
 * a console sign-in or the person herself in a terminal: neither is an agent that can run the run's steps.
 */
export function carryChoices(sessions: readonly Session[], project: string | null): {here: Session[]; elsewhere: Session[]; chosen: string | null} {
  const agents = sessions.filter((one) => canReceive(one) && one.state !== 'ended');
  const order = (a: Session, b: Session) => Number(isCodingSession(b)) - Number(isCodingSession(a)) || b.last_seen_at.localeCompare(a.last_seen_at) || a.id.localeCompare(b.id);
  const here = agents.filter((one) => !!project && one.project?.id === project).sort(order);
  const elsewhere = agents.filter((one) => !project || one.project?.id !== project).sort(order);
  return {here, elsewhere, chosen: here[0]?.id ?? null};
}

/** A refused carry, in the dialog's danger banner. */
export function carryRefusal(failure: ApiError, words: {run: string; owner: string; session: string; sessionProject: string | null; project: string; carriedInto?: {session: string; at: string}}): Said {
  const problem = failure.problem;
  if (!problem) return fallback(failure);
  const says = (text: string) => said(text, failure);
  switch (problemSlug(problem)) {
    case 'run-in-another-project':
      return says(`${words.run} belongs to ${words.project}, and ${words.session} works in ${words.sessionProject ?? 'another project'}. Carry it into a session of ${words.project}.`);
    case 'not-found':
      return says(`${words.session} ended before you carried the run. Nothing changed; choose a session again.`);
    case 'transition-not-allowed':
      return says(words.carriedInto ? `${words.run} runs again: your ${words.carriedInto.session} carried it at ${words.carriedInto.at}.` : `${words.run} runs again: it was carried first, so nothing changed.`);
    case 'forbidden':
      return says(`Only ${words.owner}, its owner, carries ${words.run}.`);
    default:
      return fallback(failure);
  }
}
