// The market research run of EU fee benchmarks (docs/design/run-view.md, "For the builders") at three moments: running
// at 10:42 on December 21 (step 6 Fact check with Ben Okafor's Claude Cowork), its last step waiting for Lea's
// approval with the reviewed report recorded under the review step (AC-276), and ended by its owner before its steps
// closed (D423). Who has each step comes from the plan's units (worlds/plan-work.ts), so Who does what and the Run
// view show the same work. Test data only.
import type {AssigneeRef, InboxItem, Request, Result, ResultMark, Run, Step} from '../../../projects/baton-ui/src/lib/api/index.ts';
import type {Scenario} from '../server.ts';
import {agentRef, at, ref} from '../world.ts';

export const BENCHMARKS_RUN = 'run_01jfb0q4z6x8n2m4k6h8g0f2b1';
export const BENCHMARKS_ITEM = 'RS-ii8vx2k4m9pq';
const PROJECT = 'prj_eu_fee_launch';
export const stepId = (number: number) => `stp_01jfb0q4z6x8n2m4k6h8g0s00${number}`;
export const STEP_APPROVAL_REQUEST = 'req_01jfb0q4z6x8n2m4k6h8g0ap08';
export const STEP_APPROVAL_ITEM = 'inb_01jfb0q4z6x8n2m4k6h8g0ap08';

/**
 * Which moment of the run a scenario shows. ready is AC-453's: step 6 is Lea's with Claude Code and pending, step 5
 * closed, for the run controls' scenarios (routes/run-controls.ts).
 */
export type RunMoment = 'running' | 'approval' | 'ended' | 'ready';
export const momentOf = (scenario: Scenario): RunMoment =>
  scenario === 'run-approval' ? 'approval' : scenario === 'run-ended' ? 'ended' : scenario.startsWith('run-controls') ? 'ready' : 'running';

const anaCode = agentRef('ana-code');
const leaCode = agentRef('lea-code');
const benCowork = agentRef('ben-cowork');
const by = (person: 'ana' | 'ben' | 'lea' | 'omar', agent: typeof anaCode | null, minutes: number) => ({member: ref(person), agent, device: null, session: null, trust: agent ? ('mcp_device' as const) : ('console' as const), at: at(minutes)});

const RESULT = {
  de: 'res_01jfb0q4z6x8n2m4k6h8g0f2de',
  fr: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr',
  nl: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1',
  report: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6',
};
const sourceChanged: ResultMark = {mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: at(-22), result: {id: RESULT.de, kind: 'finding', title: 'DE fees'}};
const sourceMissing: ResultMark = {mark: 'source_missing', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2fr', since: at(-22), result: {id: RESULT.fr, kind: 'finding', title: 'FR fees'}};

/** The run's results: three findings of step 5 and, once step 7 wrote it, the report under review in step 8. */
export function runResults(moment: RunMoment): Result[] {
  const finding = (id: string, topic: string, marks: ResultMark[], minutes: number): Result =>
    ({
      id,
      kind: 'finding',
      natural_key: `${BENCHMARKS_ITEM}/${topic.toLowerCase().replace(/\s+/g, '-')}`,
      source: 'reported',
      state: 'recorded',
      details: {topic: `topic:${topic}`, statement: 'Never shown as a name.'},
      project: PROJECT,
      item: BENCHMARKS_ITEM,
      step: stepId(5),
      run: BENCHMARKS_RUN,
      attribution: by('ana', anaCode, minutes),
      unattributed: false,
      checks: [],
      approvals: [],
      marks,
      recorded_at: at(minutes),
      version: 1,
    }) as unknown as Result;
  const results = [finding(RESULT.de, 'DE fees', [sourceChanged], -64), finding(RESULT.fr, 'FR fees', [sourceMissing], -63), finding(RESULT.nl, 'NL fees', [], -62)];
  if (moment !== 'approval') return results;
  const report = {
    id: RESULT.report,
    kind: 'report',
    natural_key: `${BENCHMARKS_ITEM}/eu-fee-report`,
    source: 'reported',
    state: 'recorded',
    details: {uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx', statement: 'Never shown as a name.'},
    project: PROJECT,
    item: BENCHMARKS_ITEM,
    // The reviewed version is recorded under the review step, so the step's marks and inputs read it (Review Focus 1).
    step: stepId(8),
    run: BENCHMARKS_RUN,
    attribution: by('ana', anaCode, -20),
    unattributed: false,
    checks: [{id: 'chk_01jfb0q4z6x8n2m4k6h8g0f2pr', result: RESULT.report, kind: 'peer_review', outcome: 'passed', ran_by: by('ben', benCowork, -12), ran_at: at(-12), independent: true}],
    approvals: [],
    marks: [sourceChanged],
    recorded_at: at(-20),
    version: 1,
  } as unknown as Result;
  return [...results, report];
}

/** When Lea started the run (Dec 18, 14:10 in Madrid), when Omar approved its framing (16:02), and when Collect sources closed (Dec 19, 16:40). */
const RUN_STARTED = '2026-12-18T13:10:00Z';
const FRAMED_MINUTES = -3 * 24 * 60 + 320;
const FRAMED = at(FRAMED_MINUTES);
const COLLECTED = at(-2 * 24 * 60 + 358);
/** Where each outcome leads, as the server names the run's steps (Step.transitions): past skipped steps, null at the end. */
const FACT_CHECK_LEADS: Step['transitions'] = [
  {outcome: 'done', to: {number: 7, name: 'Write the report'}},
  {outcome: 'changes_requested', to: {number: 5, name: 'Extract findings with citations'}},
];
const REPORT_LEADS: Step['transitions'] = [{outcome: 'done', to: {number: 8, name: 'Review and approve'}}];
const REVIEW_LEADS: Step['transitions'] = [
  {outcome: 'approved', to: null},
  {outcome: 'changes_requested', to: {number: 7, name: 'Write the report'}},
];

const step = (number: number, name: string, fields: Partial<Step>): Step => ({id: stepId(number), number, name, state: 'pending', depends_on: number > 1 ? [number - 1] : [], needs_recheck: false, skip_reason: null, version: 2, ...fields});

/** The run at its moment; `responsible` gives who the plan says has a step now (Give to… changes it there). */
export function benchmarksRun(moment: RunMoment, responsible: (step: string) => AssigneeRef | null | undefined): Run {
  const who = (number: number, fallback: AssigneeRef | null): Step['assignee'] => {
    const planned = responsible(stepId(number));
    const holder = planned === undefined ? fallback : planned;
    return holder ? {kind: holder.kind, member: holder.member ?? null, agent: holder.agent ?? null, team: holder.team ?? null} : null;
  };
  const approval = moment === 'approval';
  const steps: Step[] = [
    step(1, 'Frame the question', {
      definition_key: 'frame',
      state: 'done',
      depends_on: [],
      assignee: who(1, {kind: 'person', member: ref('lea'), agent: null, team: null}),
      performer: {role: 'requester'},
      outcome: 'approved',
      outcomes: ['approved', 'changes_requested'],
      started_at: RUN_STARTED,
      ended_at: FRAMED,
      approvals: [{id: 'apr_01jfb0q4z6x8n2m4k6h8g0f2a1', target_kind: 'step', target: stepId(1), verdict: 'approved', evidence: [], approver: by('omar', null, FRAMED_MINUTES), self_approved_single_member: false, approver_wrote: {count: 0, inputs: []}, created_at: FRAMED}],
    }),
    step(2, 'Plan the sources', {definition_key: 'plan-sources', state: 'skipped', optional: true, performer: {capability: 'research'}, ended_at: FRAMED, skip_reason: {text: 'The corpus EU fee benchmarks was planned before the run.', author: ref('lea')}}),
    step(3, 'Collect sources', {definition_key: 'collect', state: 'done', assignee: {kind: 'agent', member: ref('ana'), agent: anaCode, team: null}, performer: {capability: 'research'}, outcome: 'done', started_at: FRAMED, ended_at: COLLECTED}),
    step(4, 'Screen sources', {definition_key: 'screen', state: 'skipped', optional: true, performer: {capability: 'research'}, ended_at: COLLECTED, skip_reason: {text: 'Every corpus entry was screened when it was added.', author: ref('ana')}}),
    step(5, 'Extract findings with citations', {definition_key: 'extract', state: 'done', assignee: {kind: 'agent', member: ref('ana'), agent: anaCode, team: null}, performer: {capability: 'research'}, outcome: 'done', started_at: COLLECTED, ended_at: at(-62), transitions: [{outcome: 'done', to: {number: 6, name: 'Fact check'}}], results: [RESULT.de, RESULT.fr, RESULT.nl]}),
    moment === 'ready'
      ? step(6, 'Fact check', {definition_key: 'fact-check', assignee: {kind: 'agent', member: ref('lea'), agent: leaCode, team: null}, performer: {capability: 'review'}, outcomes: ['done', 'changes_requested'], transitions: FACT_CHECK_LEADS})
      : approval
      ? step(6, 'Fact check', {definition_key: 'fact-check', state: 'done', assignee: who(6, null), performer: {capability: 'review'}, outcome: 'done', outcomes: ['done', 'changes_requested'], transitions: FACT_CHECK_LEADS, started_at: at(-37), ended_at: at(-30)})
      : step(6, 'Fact check', {definition_key: 'fact-check',
          state: 'running',
          assignee: who(6, null),
          performer: {capability: 'review'},
          outcomes: ['done', 'changes_requested'],
          transitions: FACT_CHECK_LEADS,
          started_at: at(-37),
          needs: [{type: 'check', detail: 'A passed fact check of every finding, by someone other than its author: 1 of 3'}],
          marks: [sourceChanged, sourceMissing],
          last_checkpoint: {id: 'scp_01jfb0q4z6x8n2m4k6h8g0f2c6', cause: 'note', note: {text: 'Checked 3 findings: NL unchanged, the DE passage changed, the FR page is gone. Asked Ana to recheck DE and FR.', author: ref('ben')}, results: [], claims: [], recorded_at: at(-22)},
        }),
    approval
      ? step(7, 'Write the report', {definition_key: 'synthesize', state: 'done', assignee: {kind: 'agent', member: ref('ana'), agent: anaCode, team: null}, performer: {capability: 'writing'}, outcome: 'done', transitions: REPORT_LEADS, started_at: at(-30), ended_at: at(-20)})
      : step(7, 'Write the report', {definition_key: 'synthesize', assignee: who(7, null), performer: {capability: 'writing'}, transitions: REPORT_LEADS}),
    approval
      ? step(8, 'Review and approve', {definition_key: 'review',
          state: 'running',
          assignee: who(8, {kind: 'person', member: ref('lea'), agent: null, team: null}),
          performer: {role: 'requester'},
          outcomes: ['approved', 'changes_requested'],
          transitions: REVIEW_LEADS,
          started_at: at(-20),
          needs: [{type: 'approval', detail: '1 approval by Lea Park, who asked for it'}],
          marks: [sourceChanged],
          results: [RESULT.report],
        })
      : step(8, 'Review and approve', {definition_key: 'review', assignee: who(8, {kind: 'person', member: ref('lea'), agent: null, team: null}), performer: {role: 'requester'}, outcomes: ['approved', 'changes_requested'], transitions: REVIEW_LEADS}),
  ];
  const ended = moment === 'ended';
  // What the console's run controls changed since the reset (routes/run-controls.ts), over the moment's steps.
  const moved = steps.map((one) => ({...one, ...runsState.moves[one.number]}));
  const runningNow = moved.filter((one) => one.state === 'running').map((one) => one.number);
  return {
    id: BENCHMARKS_RUN,
    session: 'ses_ana_claude',
    owner: ref('ana'),
    project: PROJECT,
    plan: 'P-ii8w0plan01',
    item: BENCHMARKS_ITEM,
    goal: {text: 'EU fee benchmarks', author: ref('lea')},
    mode: 'auto',
    kind_of_work: 'research',
    state: ended ? 'ended' : 'running',
    steps: moved,
    decisions_waiting: 0,
    approvals_missing: approval ? [stepId(8)] : [],
    headline: approval ? 'now 8. Review and approve' : 'now 6. Fact check',
    progress: {done: moved.filter((one) => one.state === 'done').length, counted: 6, skipped: 2, running: ended ? [] : runningNow, active_minutes: approval ? 310 : 140},
    started_at: RUN_STARTED,
    started_by: {member: ref('lea'), agent: null, device: null, session: null, trust: 'console', at: RUN_STARTED},
    ended_at: ended ? at(-22) : null,
    ended_by: ended ? ref('ana') : null,
    end_reason: ended ? {text: 'The client paused the study until February.', author: ref('ana')} : null,
    version: 9,
    playbook: runsState.withdrawn ? 'org:playbook/vendor-due-diligence@1' : 'baton:playbook/market-research@1',
    playbook_withdrawn_by: runsState.withdrawn ? 'org:playbook/vendor-due-diligence@2' : null,
    playbook_digest: '3e91c0b4'.padEnd(64, '0'),
    inputs: {},
    unassigned_steps: moment === 'running' && !responsible(stepId(7)) ? ['synthesize'] : [],
  } as Run;
}

/** Lea's approval of step 8, as the inbox lists it and as the request carries it (AC-276). */
export function stepApproval(): {item: InboxItem; request: Request} {
  const item: InboxItem = {
    id: STEP_APPROVAL_ITEM,
    kind: 'approval',
    ref: `step:${stepId(8)}`,
    project: {id: PROJECT, key: 'acme/eu-fee-launch'},
    summary: 'Approve step 8 of EU fee benchmarks: Review and approve',
    created_at: at(-11),
    ends_at: at(24 * 60 + 18),
    actions: ['open', 'approve', 'reject'],
    marks: [sourceChanged],
  };
  const request = {
    id: STEP_APPROVAL_REQUEST,
    kind: 'approval',
    project: PROJECT,
    subject: `step:${stepId(8)}`,
    run: BENCHMARKS_RUN,
    from: {member: ref('ana'), agent: null, device: null, session: null, trust: 'system', at: at(-11)},
    to: {member: ref('lea'), team: null, agent: null},
    text: {text: 'Step 8 of EU fee benchmarks waits for your approval.', author: null},
    due_at: at(24 * 60 + 18),
    state: 'open',
    created_at: at(-11),
    version: 1,
  } as unknown as Request;
  return {item, request};
}

/**
 * A request as getRequest reads it whole: an open step approval carries what its addressee wrote of the step's inputs
 * (D78), which a list omits. Lea wrote none of the four inputs of step 8.
 */
export function readWhole(request: Request): Request {
  const stepApproval = request.kind === 'approval' && !!request.subject?.startsWith('step:') && request.state === 'open';
  return stepApproval ? ({...request, approver_inputs: {member: request.to.member, inputs: 4, wrote_count: 0, wrote: [], produced: []}} as Request) : request;
}

/** The run world of the fixture: the moment and what an approval or a rejection changed since the reset. */
export const runsState: {moment: RunMoment; answered: 'approved' | 'rejected' | null; reason: string | null; long: boolean; withdrawn: boolean; moves: Record<number, Partial<Step>>} = {
  moment: 'running',
  answered: null,
  reason: null,
  long: false,
  withdrawn: false,
  moves: {},
};

const thrice = (text: string) => [text, text, text].join(' ');

/** The run with its step names and authored text three times their usual length (the run-long scenario). */
export function lengthened(run: Run): Run {
  if (!runsState.long) return run;
  return {
    ...run,
    steps: run.steps.map((one) => ({
      ...one,
      name: thrice(one.name),
      skip_reason: one.skip_reason ? {...one.skip_reason, text: thrice(one.skip_reason.text)} : one.skip_reason,
      needs: one.needs?.map((need) => ({...need, detail: thrice(need.detail)})),
      last_checkpoint: one.last_checkpoint?.note ? {...one.last_checkpoint, note: {...one.last_checkpoint.note, text: thrice(one.last_checkpoint.note.text)}} : one.last_checkpoint,
    })),
  };
}

/**
 * Answers Lea's step approval as answerRequest does (D115): approve true records the approval against the evidence
 * named and closes the step and the run; approve false needs a reason of 10 to 2,000 characters (422 reason-required)
 * and closes the step as changes requested. Returns the problem slug, or null when it was recorded.
 */
export function answerStepApproval(input: {approve?: unknown; text?: unknown; evidence?: unknown}): string | null {
  if (input.approve === false) {
    if (typeof input.text !== 'string' || input.text.trim().length < 10 || input.text.length > 2000) return 'reason-required';
    runsState.answered = 'rejected';
    runsState.reason = input.text;
    return null;
  }
  if (!Array.isArray(input.evidence) || !input.evidence.length) return 'validation';
  runsState.answered = 'approved';
  return null;
}

/** The run as the answer left it: approved, step 8 closes and the run is done; rejected, step 8 closes as changes requested. */
export function answered(run: Run): Run {
  if (!runsState.answered) return run;
  const approver = by('lea', null, 0);
  const approval = {id: 'apr_01jfb0q4z6x8n2m4k6h8g0f2a8', target_kind: 'step' as const, target: stepId(8), verdict: runsState.answered, evidence: ['chk_01jfb0q4z6x8n2m4k6h8g0f2pr'], approver, self_approved_single_member: false, approver_wrote: runsState.answered === 'approved' ? {count: 0, inputs: []} : null, reason: runsState.reason ? {text: runsState.reason, author: ref('lea')} : null, created_at: at(0)};
  const steps = run.steps.map((one) =>
    one.number === 8 ? {...one, state: 'done' as const, outcome: runsState.answered === 'approved' ? 'approved' : 'changes_requested', ended_at: at(0), needs: [], approvals: [approval]} : one,
  );
  return {...run, steps, approvals_missing: [], state: runsState.answered === 'approved' ? 'done' : run.state, progress: {...run.progress, done: runsState.answered === 'approved' ? 6 : run.progress.done, running: []}};
}
