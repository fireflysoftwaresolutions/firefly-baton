import type {Approval, Result, ResultMark, Run, Step} from '../api';
import {agentName, agentSessionName} from '../attribution/agents';
import {count, listOf, possessive} from '../text/words';
import {absoluteTime, dayWords, timePhrase} from '../time/format';

// The words of the Run view (docs/design/run-view.md): where a run stands and who or what it waits for now. Every
// line comes from the contract's Run and Step; a member the contract leaves out leaves its line or its part out,
// never a guess.

/** A request of the reader's on one of the run's steps: an approval or a decision waiting in their inbox. */
export interface StepAsk {
  readonly step: string;
  readonly kind: 'approval' | 'decision';
  /** The inbox item, for "Open it in your inbox". */
  readonly inbox: string;
  readonly askedAt?: string | null;
}

/** What the open step's first line says, and the one thing the reader can do about it. */
export interface WaitsFor {
  readonly line: string;
  readonly action: WaitAction | null;
}

export type WaitAction =
  | {readonly kind: 'inbox'; readonly link: readonly string[]; readonly label: string}
  | {readonly kind: 'command'; readonly command: string}
  | {readonly kind: 'give'; readonly link: readonly string[]; readonly query: Record<string, string>; readonly label: string};

export interface ReaderContext {
  /** The reader's member id. */
  readonly reader: string | null;
  readonly asks: readonly StepAsk[];
  /** A past moment: nothing can be changed, so no command and no amber button (AC-265). */
  readonly past: boolean;
  /** The reader owns the run or maintains its project: Give to… is theirs. Defaults to the run's owner. */
  readonly steers?: boolean;
  /** The view offers the run controls (D1122): the reader acts here, so the line says so instead of the command. */
  readonly controls?: boolean;
  readonly now: Date;
  readonly zone: string;
}

export interface NeedLine {
  readonly met: boolean;
  readonly text: string;
}

export interface MarkLine {
  readonly state: 'sourceChanged' | 'sourceMissing' | 'inputChanged';
  /** The record the mark is on; null when the contract names none. */
  readonly name: string | null;
  readonly result: string | null;
}

export interface ApprovalLine {
  readonly text: string;
  readonly reason: string | null;
  /** The inputs of what was approved that the approver had written then (Approval.approver_wrote, D78); null for none. */
  readonly wrote: string | null;
}

export interface Fold {
  readonly steps: readonly Step[];
  readonly label: string;
}

const CLOSED = new Set<Step['state']>(['done', 'skipped']);
const OPEN = new Set<Step['state']>(['running', 'blocked', 'unverified']);
const MARK_STATE: Record<ResultMark['mark'], MarkLine['state']> = {source_changed: 'sourceChanged', source_missing: 'sourceMissing', input_changed: 'inputChanged'};

const OUTCOME_WORDS: Record<string, string> = {done: 'Done', approved: 'Approved', changes_requested: 'Changes requested', rejected: 'Rejected'};

const stepOf = (run: Run, number: number) => run.steps.find((one) => one.number === number) ?? null;
const named = (step: Step) => `${step.number}. ${step.name}`;
const isClosed = (step: Step) => CLOSED.has(step.state);
/** An outcome as people say it: "Done", "Changes requested"; a playbook's own outcome with its first letter raised. */
export const outcomeWord = (outcome: string) => OUTCOME_WORDS[outcome] ?? outcome.replace(/_/g, ' ').replace(/^\w/, (letter) => letter.toUpperCase());

/** A step that needs a look never folds: unverified, to recheck, or carrying a mark (D422). */
export function needsAttention(step: Step): boolean {
  return step.state === 'unverified' || step.needs_recheck || (step.marks?.length ?? 0) > 0;
}

/** Only a run that goes on keeps a step that needs a look out of its folds: nobody acts on an ended run's steps. */
const staysOut = (step: Step, run: Run) => run.state !== 'ended' && needsAttention(step);

/** "3 of 6 steps done · 2 skipped": the contract's progress, done of counted, skipped apart. */
export function statusCounts(run: Run): string {
  const {done, counted, skipped} = run.progress;
  const base = `${done} of ${count(counted, 'step')} done`;
  return skipped ? `${base} · ${skipped} skipped` : base;
}

/** "Now 6. Fact check", "Now 6. Fact check, blocked", at most two open steps then "+1"; null once nothing is open. */
export function nowWords(run: Run): string | null {
  if (run.state === 'done' || run.state === 'ended') return null;
  const open = run.steps.filter((one) => OPEN.has(one.state));
  const numbers = open.length ? open : run.progress.running.map((number) => stepOf(run, number)).filter((one): one is Step => !!one);
  if (!numbers.length) return null;
  const shown = numbers.slice(0, 2).map((one) => (one.state === 'blocked' ? `${named(one)}, blocked` : named(one)));
  const more = numbers.length > 2 ? ` +${numbers.length - 2}` : '';
  return `Now ${shown.join(' and ')}${more}`;
}

function stepNumbers(steps: readonly Step[]): string {
  const numbers = steps.map((one) => one.number);
  const contiguous = numbers.every((number, index) => index === 0 || number === numbers[index - 1] + 1);
  if (numbers.length === 1) return `Step ${numbers[0]}`;
  if (contiguous && numbers.length > 2) return `Steps ${numbers[0]} to ${numbers[numbers.length - 1]}`;
  return `Steps ${listOf(numbers.map(String))}`;
}

function closedCounts(steps: readonly Step[]): string {
  const done = steps.filter((one) => one.state === 'done').length;
  const skipped = steps.filter((one) => one.state === 'skipped').length;
  return [done ? `${done} done` : null, skipped ? `${skipped} skipped` : null].filter(Boolean).join(', ');
}

/**
 * The fold (D422): the closed steps before the first open one, in one row; with every step closed, all but the
 * last. A step that needs attention stays out of it. Null when nothing folds. `within`, the ids the fold held when the
 * visit began, keeps a step that closed since in its place: the fold grows only on the next visit.
 */
export function foldOf(run: Run, within?: ReadonlySet<string>): Fold | null {
  const firstOpen = run.steps.findIndex((one) => !isClosed(one));
  const before = firstOpen < 0 ? run.steps.slice(0, -1) : run.steps.slice(0, firstOpen);
  const steps = before.filter((one) => isClosed(one) && !staysOut(one, run) && (!within || within.has(one.id)));
  if (!steps.length) return null;
  return {steps, label: `${stepNumbers(steps)} · ${closedCounts(steps)}`};
}

/** Every step an ended run left open keeps its state and folds under "Steps 6 to 8, left open", marked ones too (D423). */
export function leftOpenFold(run: Run): Fold | null {
  if (run.state !== 'ended') return null;
  const steps = run.steps.filter((one) => !isClosed(one));
  return steps.length ? {steps, label: `${stepNumbers(steps)}, left open`} : null;
}

/** A pending step whose steps before it are all closed: it waits for a person to start it. */
function isReady(step: Step, run: Run): boolean {
  return step.state === 'pending' && step.depends_on.every((number) => {
    const before = stepOf(run, number);
    return !before || isClosed(before);
  });
}

/** Expanded by default: running, blocked and unverified steps, a step ready for a person, the addressed step, and a finished run's last step. */
export function expandedByDefault(step: Step, run: Run, focus: number | null): boolean {
  if (focus === step.number) return true;
  // An ended run waits for nobody: what it left open stays folded until the reader opens it.
  if (run.state === 'ended') return false;
  if (OPEN.has(step.state)) return true;
  if (run.state === 'done') return step === run.steps[run.steps.length - 1];
  return isReady(step, run);
}

const capability = (step: Step) => step.performer?.capability ?? null;

/** "Ben Okafor · Claude Cowork (review)", "Lea Park, who asked for it", "Payments team, anyone in it", "Nobody yet (writing)". */
export function whoWords(step: Step): string {
  const assignee = step.assignee;
  const can = capability(step);
  if (assignee?.team && !assignee.member) return `${assignee.team.name} team, anyone in it`;
  if (assignee?.member && assignee.agent) return `${assignee.member.display_name} · ${assignee.agent.label ?? 'an agent'}${can ? ` (${can})` : ''}`;
  if (assignee?.member) return step.performer?.role === 'requester' ? `${assignee.member.display_name}, who asked for it` : assignee.member.display_name;
  return can ? `Nobody yet (${can})` : 'Nobody yet';
}

/** “The reason.” Ana Ruiz; baton's own words for a step the run never reached have no author and no quotes. */
function quoted(text: {readonly text: string; readonly author?: {readonly display_name: string} | null}): string {
  return text.author ? `“${text.text}” ${text.author.display_name}` : text.text;
}

function lastApproval(step: Step): Approval | null {
  const approvals = step.approvals ?? [];
  return approvals.length ? approvals[approvals.length - 1] : null;
}

const approverName = (approval: Approval) => approval.approver.member?.display_name ?? 'a former member';

function startsWhen(step: Step, run: Run): string {
  const waiting = step.depends_on.filter((number) => {
    const before = stepOf(run, number);
    return before && !isClosed(before);
  });
  if (!waiting.length) return 'Ready to start';
  return `Starts when ${listOf(waiting.map(String))} ${waiting.length === 1 ? 'closes' : 'close'}`;
}

/** "10:05" today, "yesterday at 16:40", "Dec 19 at 16:40" another day: when a running step started. */
function since(iso: string, now: Date, zone: string): string {
  return timePhrase(new Date(iso), now, zone).replace(/^today at /, '').replace(/^on /, '');
}

/** How a done step closed, when it is more than done: "approved by Omar Haddad", "changes requested". */
function closedHow(step: Step): string | null {
  const approval = lastApproval(step);
  if (approval) return approval.verdict === 'approved' ? `Approved by ${approverName(approval)}` : `Changes requested by ${approverName(approval)}`;
  return step.outcome && step.outcome !== 'done' ? outcomeWord(step.outcome) : null;
}

const lowerFirst = (text: string) => text.replace(/^\w/, (letter) => letter.toLowerCase());

/** The one fact of a step's row, by its state; null when the contract gives nothing to say. */
export function factOf(step: Step, run: Run, now: Date, zone: string): string | null {
  if (run.state === 'ended' && !isClosed(step)) return 'Left open when the run ended';
  switch (step.state) {
    case 'done': {
      const how = closedHow(step);
      if (step.ended_at) {
        const closed = `Closed ${dayWords(new Date(step.ended_at), now, zone)}`;
        return how ? `${closed}, ${lowerFirst(how)}` : closed;
      }
      if (how) return how;
      const results = step.results?.length ?? 0;
      return results ? count(results, 'result') : null;
    }
    case 'skipped':
      return step.skip_reason ? quoted(step.skip_reason) : null;
    case 'pending':
      return startsWhen(step, run);
    case 'running':
      if (step.started_at) return `Since ${since(step.started_at, now, zone)}`;
      return step.last_checkpoint ? `Last saved ${absoluteTime(new Date(step.last_checkpoint.recorded_at), now, zone)}` : null;
    case 'blocked':
      return run.decisions_waiting ? 'Waits for a decision' : (step.needs?.[0]?.detail ?? null);
    case 'unverified': {
      const ended = step.ended_at ?? (step.last_checkpoint?.cause === 'session_ended' ? step.last_checkpoint.recorded_at : null);
      return ended ? `Session ended at ${absoluteTime(new Date(ended), now, zone)}` : 'Session ended';
    }
  }
}

/** What a step needs to start: each step it depends on, closed or not; a skipped one says so with its reason (AC-412). */
export function toStart(step: Step, run: Run): NeedLine[] {
  const lines: NeedLine[] = [];
  for (const number of step.depends_on) {
    const before = stepOf(run, number);
    if (!before) continue;
    if (before.state === 'skipped') lines.push({met: true, text: before.skip_reason ? `${named(before)} was skipped: ${quoted(before.skip_reason)}` : `${named(before)} was skipped`});
    else if (before.state === 'done') lines.push({met: true, text: `${named(before)} is closed`});
    else lines.push({met: false, text: `${named(before)} is not closed yet`});
  }
  if (step.state === 'pending') for (const need of step.needs ?? []) lines.push({met: false, text: need.detail});
  return lines;
}

/** What an open step still needs to close: the contract's needs, each missing. */
export function toClose(step: Step): NeedLine[] {
  if (!OPEN.has(step.state)) return [];
  return (step.needs ?? []).map((need) => ({met: false, text: need.detail}));
}

/**
 * "Closes as": one line per outcome and where it leads, as the step's transitions say ("Done, then 7. Write the
 * report", "Changes requested, back to 5. Extract findings with citations", "Approved, and the run is done"). The
 * server names the step each one lands on, past the steps the run skipped, and none when it ends the run. Without
 * transitions, the outcomes on one line ("Done or changes requested"). Nothing for a step that closes one way, a
 * closed step, or a step of a finished run.
 */
export function closesAs(step: Step, run: Run): string[] {
  const outcomes = step.outcomes ?? [];
  if (outcomes.length < 2 || isClosed(step) || run.state === 'ended' || run.state === 'done') return [];
  const leads = step.transitions ?? [];
  if (!leads.length) {
    const words = outcomes.map(outcomeWord);
    return [words.length === 2 ? `${words[0]} or ${words[1].toLowerCase()}` : words.join(', ')];
  }
  return outcomes.map((outcome) => {
    const word = outcomeWord(outcome);
    const lead = leads.find((one) => one.outcome === outcome);
    if (!lead) return word;
    if (!lead.to) return `${word}, and the run is done`;
    const target = `${lead.to.number}. ${lead.to.name}`;
    return lead.to.number > step.number ? `${word}, then ${target}` : `${word}, back to ${target}`;
  });
}

/** Each mark with the record it is on: "DE fees"; a finding without a topic as such; no name when the contract gives no record. */
export function markLines(step: Step): MarkLine[] {
  return (step.marks ?? []).map((mark) => ({
    state: MARK_STATE[mark.mark],
    name: mark.result ? (mark.result.title ?? (mark.result.kind === 'finding' ? 'a finding without a topic' : `a ${mark.result.kind.replace(/_/g, ' ')}`)) : null,
    result: mark.result?.id ?? null,
  }));
}

/** The step's approvals, oldest first, each with who, when and the reason of a rejection. */
export function approvalLines(step: Step, now: Date, zone: string): ApprovalLine[] {
  return (step.approvals ?? []).map((approval) => ({
    text: `${approval.verdict === 'approved' ? 'Approved' : 'Changes requested'} by ${approverName(approval)}, ${absoluteTime(new Date(approval.created_at), now, zone)}`,
    reason: approval.reason?.text ? `“${approval.reason.text}”` : null,
    wrote: approval.approver_wrote?.count ? approverWrote(approverName(approval), approval.approver_wrote) : null,
  }));
}

/** "Lea Park wrote 1 of its inputs: NL fees.", worded as the step approval request's line (D869). */
function approverWrote(who: string, wrote: NonNullable<Approval['approver_wrote']>): string {
  const named = wrote.inputs.map((one) => one.result.title ?? 'a finding without a topic');
  const more = wrote.count - named.length;
  return `${who} wrote ${wrote.count} of its inputs: ${more > 0 ? `${named.join(', ')} and ${more} more` : listOf(named)}.`;
}

/** "at 10:31" today, "on Dec 19 at 16:40" another day. */
function when(iso: string, now: Date, zone: string): string {
  const phrase = timePhrase(new Date(iso), now, zone);
  return phrase.startsWith('today at ') ? phrase.slice('today '.length) : phrase;
}

const agentLabel = (step: Step) => step.assignee?.agent?.label ?? null;

function giveTo(step: Step, run: Run): WaitAction {
  if (run.plan) return {kind: 'give', link: ['/plans', run.plan], query: {unit: `step:${step.id}`}, label: 'Give to… in Who does what'};
  return {kind: 'command', command: `baton step reassign ${step.id} --to <member or agent> --reason "…"`};
}

/** The open step's first line, per reader (docs/design/run-view.md, "The waits-for line, per reader"); null for a step nobody waits on. */
export function waitsFor(step: Step, run: Run, context: ReaderContext): WaitsFor | null {
  const {reader, past, now, zone} = context;
  // A finished run waits for nobody: its open steps keep their state, and nobody is on them now (D423).
  if (run.state === 'done' || run.state === 'ended') return null;
  const steers = (context.steers ?? reader === run.owner.id) && !past;
  const person = step.assignee?.member ?? null;
  const mine = !!reader && person?.id === reader;
  const agent = agentLabel(step);
  const ask = context.asks.find((one) => one.step === step.id);
  const act = (action: WaitAction | null) => (past ? null : action);

  if (step.state === 'running' || step.state === 'blocked') {
    if (ask?.kind === 'approval' || (run.approvals_missing ?? []).includes(step.id)) {
      if (ask?.kind === 'approval') return {line: 'Waits for your approval.', action: act({kind: 'inbox', link: ['/inbox', ask.inbox], label: 'Open it in your inbox'})};
      const asked = ask?.askedAt ? `, asked ${when(ask.askedAt, now, zone)}` : '';
      return {line: person ? `Waits for ${possessive(person.display_name)} approval${asked}.` : 'Waits for an approval.', action: null};
    }
    if (step.state === 'blocked') {
      if (ask?.kind === 'decision') return {line: 'Waits for your decision.', action: act({kind: 'inbox', link: ['/inbox', ask.inbox], label: 'Open it in your inbox'})};
      return {line: run.decisions_waiting ? 'Waits for a decision.' : `Blocked: ${step.needs?.[0]?.detail ?? 'it waits on something outside the run'}.`, action: null};
    }
    const from = step.started_at ? `, since ${since(step.started_at, now, zone)}` : '';
    if (mine && context.controls && !past) return {line: `Yours${from}. Ask your agent to work on it, or close it here with Move step ${step.number} when it is done.`, action: null};
    if (mine) return {line: agent ? `Yours, with ${agent}${from}.` : `Yours${from}.`, action: null};
    if (person) return {line: agent ? `${person.display_name} is on it with ${agent}${from}.` : `${person.display_name} is on it${from}.`, action: null};
    return {line: `Someone outside baton is on it${from}.`, action: null};
  }

  if (step.state === 'unverified') {
    const at = step.last_checkpoint?.cause === 'session_ended' ? ` ${when(step.last_checkpoint.recorded_at, now, zone)}` : '';
    if (mine) return {line: `Your session ended${at} before the step closed. Your next session names it in its briefing. Or resume it now:`, action: act({kind: 'command', command: `baton step resume ${step.id}`})};
    const ran = step.assignee?.agent;
    const whose = person ? `${possessive(person.display_name)} ${ran ? agentSessionName(ran) : 'session'}` : 'Its session';
    return {line: `${whose} ended${at} before the step closed.`, action: steers ? giveTo(step, run) : null};
  }

  if (isReady(step, run)) {
    if (!step.assignee) {
      const can = capability(step);
      const unassigned = !!step.definition_key && (run.unassigned_steps ?? []).includes(step.definition_key);
      const line = unassigned ? `Nobody who can do ${can ?? 'this work'} could take it when the run started.` : 'Nobody has it yet.';
      return {line, action: steers ? giveTo(step, run) : null};
    }
    if (mine && context.controls && !past) return {line: `Ready for you. Start it here, or ask your agent to start step ${step.number}.`, action: null};
    if (mine) return {line: `Ready for you. Ask your agent to start step ${step.number}, or run:`, action: act({kind: 'command', command: `baton step start ${step.id}`})};
    if (person && agent) return {line: `Ready for ${possessive(person.display_name)} ${agent} agent to start.`, action: null};
    if (person) return {line: `Ready for ${person.display_name} to start.`, action: null};
    return {line: `Ready for anyone in the ${step.assignee.team?.name ?? 'team'} team to start.`, action: null};
  }
  return null;
}

/** A day in a sentence: "on Dec 18", "today at 08:58", "yesterday". */
function onDay(iso: string, now: Date, zone: string): string {
  const words = dayWords(new Date(iso), now, zone);
  return /^[A-Z]/.test(words) ? `on ${words}` : words;
}

/** The facts under the status line: "started by Lea Park on Dec 18 · owned by Ana Ruiz", with the agent when one started it. */
export function runFacts(run: Run, now: Date, zone: string): string {
  const by = run.started_by;
  const who = by?.member?.display_name ?? by?.service_account?.name ?? null;
  const agent = who && by?.agent ? ` with ${agentName(by.agent)}` : '';
  const started = who ? `started by ${who}${agent} ${onDay(run.started_at, now, zone)}` : `started ${onDay(run.started_at, now, zone)}`;
  return `${started} · owned by ${run.owner.display_name}`;
}

/** "Ended on Jan 5 at 11:20 by Lea Park before its steps closed: “…”"; null for a run that did not end early. */
export function endedLine(run: Run, now: Date, zone: string): string | null {
  if (run.state !== 'ended') return null;
  const at = run.ended_at ? ` ${timePhrase(new Date(run.ended_at), now, zone)}` : '';
  const by = run.ended_by ? ` by ${run.ended_by.display_name}` : '';
  const why = run.end_reason ? `: “${run.end_reason.text}”` : '.';
  return `Ended${at}${by} before its steps closed${why}`;
}

const KIND_WORDS: Partial<Record<Result['kind'], [string, string]>> = {
  report: ['report', 'reports'],
  finding: ['finding', 'findings'],
  analysis: ['analysis', 'analyses'],
  document_version: ['document version', 'document versions'],
  dataset_version: ['dataset version', 'dataset versions'],
  deck: ['deck', 'decks'],
  decision: ['decision', 'decisions'],
};
const KIND_ORDER: readonly Result['kind'][] = ['report', 'deck', 'document_version', 'analysis', 'dataset_version', 'finding', 'decision'];

/** "What it produced · 3 findings so far" while the run goes on; "… · 1 report and 3 findings" once it is done. */
export function producedHeading(results: readonly Result[], run: Run): string {
  if (!results.length) return 'What it produced';
  const kinds = [...new Set(results.map((one) => one.kind))].sort((a, b) => {
    const rank = (kind: Result['kind']) => (KIND_ORDER.includes(kind) ? KIND_ORDER.indexOf(kind) : KIND_ORDER.length);
    return rank(a) - rank(b);
  });
  const parts = kinds.map((kind) => {
    const amount = results.filter((one) => one.kind === kind).length;
    const [singular, plural] = KIND_WORDS[kind] ?? ['result', 'results'];
    return count(amount, singular, plural);
  });
  const finished = run.state === 'done' || run.state === 'ended';
  return `What it produced · ${listOf(parts)}${finished ? '' : ' so far'}`;
}

/** The last segment of a URL or a local path, decoded; raw when it holds no valid escape ("growth 100%.docx"). */
function fileName(uri: unknown): string | null {
  if (typeof uri !== 'string' || !uri) return null;
  // A URL's query and fragment are not its file name: a signed link would show its signature. A local file name
  // keeps a # that is part of it, and an encoded ? (%3F) stays in the name.
  const path = /^[a-z][a-z0-9+.-]*:\/\//i.test(uri) ? uri.replace(/[?#][\s\S]*$/, '') : uri;
  const last = path.split(/[/\\]/).filter(Boolean).pop() ?? path;
  try {
    return decodeURIComponent(last);
  } catch {
    return last;
  }
}

/**
 * A result as people name it, by the rule of the contract's ResultRef.title: a finding's topic without its topic: or
 * question: prefix, a document's, report's or deck's file name, an analysis's method file, a dataset's name, a commit's
 * first 12 characters; its natural key when its details name nothing.
 */
export function resultTitle(result: Result): string {
  const details = (result.details ?? {}) as Record<string, unknown>;
  const text = (key: string) => (typeof details[key] === 'string' && details[key] ? (details[key] as string) : null);
  let title: string | null = null;
  switch (result.kind) {
    case 'finding':
      title = text('topic')?.replace(/^(topic|question):/, '') ?? null;
      break;
    case 'decision':
      title = text('question');
      break;
    case 'analysis':
      title = fileName(details['method_uri']);
      break;
    case 'dataset_version':
      title = text('dataset');
      break;
    case 'document_version':
    case 'report':
    case 'deck':
      title = fileName(details['uri']) ?? text('title');
      break;
    case 'file':
      title = text('path');
      break;
    case 'commit':
      title = text('sha')?.slice(0, 12) ?? null;
      break;
    case 'pull_request':
      title = details['number'] !== undefined ? `#${String(details['number'])}` : null;
      break;
    case 'release_tag':
      title = text('tag');
      break;
    case 'deployment':
      title = [text('environment'), text('deploy_version')].filter(Boolean).join(' ') || null;
      break;
    case 'ci_run':
      title = [text('system'), text('run_id')].filter(Boolean).join(' ') || null;
      break;
    case 'test_report':
      title = text('format');
      break;
  }
  return (title ?? result.natural_key).slice(0, 200);
}

/** A move of a step the Move step n menu offers (D1124); never unverify or a review pass. */
export type StepMove = 'close' | 'block' | 'unblock' | 'skip' | 'reopen';

/** What the reader may do to a step here: start it, and the moves its state allows. */
export interface StepControls {
  readonly start: boolean;
  readonly moves: readonly StepMove[];
}

/**
 * The run controls a reader gets on a step (docs/design/run-view.md, Run controls; D1122, D1124): only the step's
 * assignee and the run's owner, as transitionStep allows, at the present moment, on a run that is still going. Start
 * only a pending step whose every To start need is met; then the moves its state allows, skip only for an optional
 * step or a step of a run with no playbook. An unverified step gets none: its line has the command that resumes it.
 */
export function stepControls(step: Step, run: Run, reader: string | null, past: boolean): StepControls | null {
  if (past || !reader || run.state === 'done' || run.state === 'ended') return null;
  if (step.assignee?.member?.id !== reader && run.owner.id !== reader) return null;
  const skip: StepMove[] = step.optional ? ['skip'] : [];
  switch (step.state) {
    case 'pending':
      return {start: toStart(step, run).every((line) => line.met), moves: step.optional || !run.playbook ? ['skip'] : []};
    case 'running':
      return {start: false, moves: ['close', 'block', ...skip]};
    case 'blocked':
      return {start: false, moves: ['unblock', ...skip]};
    case 'done':
    case 'skipped':
      return {start: false, moves: ['reopen']};
    default:
      return {start: false, moves: []};
  }
}

const MOVE_WORDS: Record<StepMove, string> = {close: 'Close', block: 'Block', unblock: 'Unblock', skip: 'Skip', reopen: 'Reopen'};

/** "Close step 6…": a move named by its result, with an ellipsis when a dialog asks for words first. */
export function moveLabel(move: StepMove, step: Step): string {
  return `${MOVE_WORDS[move]} step ${step.number}${move === 'unblock' ? '' : '…'}`;
}
