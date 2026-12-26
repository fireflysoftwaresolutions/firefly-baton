import {describe, expect, it} from 'vitest';
import {ana, ben, finding, lea, run, step} from '../../../testing';
import type {Run, Step} from '../api';
import {approvalLines, closesAs, endedLine, moveLabel, resultTitle, expandedByDefault, factOf, foldOf, leftOpenFold, markLines, nowWords, producedHeading, runFacts, statusCounts, stepControls, toClose, toStart, waitsFor, whoWords, type StepAsk} from './run-view-model';

const now = new Date('2026-12-21T09:42:05Z');
const zone = 'Europe/Madrid';
const numbered = (run: Run, number: number): Step => run.steps.find((one) => one.number === number)!;
const at = (iso: string) => iso;

describe('run view model', () => {
  it('says how far the run is as the contract counts it: done of counted, skipped apart, and the open steps by number and name', () => {
    const running = run();
    expect(statusCounts(running)).toBe('3 of 6 steps done · 2 skipped');
    expect(nowWords(running)).toBe('Now 6. Fact check');
    expect(nowWords(run({state: 'blocked', steps: running.steps.map((one) => (one.number === 6 ? {...one, state: 'blocked'} : one))}))).toBe('Now 6. Fact check, blocked');
    expect(nowWords(run({state: 'done', progress: {...running.progress, running: []}}))).toBeNull();
  });

  it('folds the closed steps before the first open one into one row, named by their numbers and counts', () => {
    const fold = foldOf(run());
    expect(fold?.label).toBe('Steps 1 to 5 · 3 done, 2 skipped');
    expect(fold?.steps.map((one) => one.number)).toEqual([1, 2, 3, 4, 5]);
  });

  it('never folds a step that needs attention: unverified, to recheck, or marked', () => {
    const running = run();
    const steps = running.steps.map((one) =>
      one.number === 3 ? {...one, needs_recheck: true} : one.number === 5 ? {...one, marks: [{mark: 'input_changed' as const, because: 'res_01jfb0q4z6x8n2m4k6h8g0f2v1', since: '2026-12-21T09:40:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2v2', kind: 'analysis' as const, title: 'EU fee volumes'}}]} : one,
    );
    const fold = foldOf(run({steps}));
    expect(fold?.steps.map((one) => one.number)).toEqual([1, 2, 4]);
    expect(fold?.label).toBe('Steps 1, 2 and 4 · 1 done, 2 skipped');
  });

  it('with every step closed, folds all but the last', () => {
    const done = run({state: 'done', steps: run().steps.map((one) => (one.state === 'skipped' ? one : {...one, state: 'done', marks: []}))});
    expect(foldOf(done)?.steps.map((one) => one.number)).toEqual([1, 2, 3, 4, 5, 6, 7]);
  });

  it('expands running, blocked and unverified steps, steps ready for a person, and the step the address names', () => {
    const running = run();
    expect(running.steps.filter((one) => expandedByDefault(one, running, null)).map((one) => one.number)).toEqual([6]);
    expect(running.steps.filter((one) => expandedByDefault(one, running, 3)).map((one) => one.number)).toEqual([3, 6]);
    const ready = run({steps: running.steps.map((one) => (one.number === 6 ? {...one, state: 'done'} : one))});
    expect(ready.steps.filter((one) => expandedByDefault(one, ready, null)).map((one) => one.number)).toEqual([7]);
  });

  it('names who does a step person first, then the agent and the capability it asked for, or the requester role', () => {
    const running = run();
    expect(whoWords(numbered(running, 6))).toBe('Ben Okafor · Claude Cowork (review)');
    expect(whoWords(numbered(running, 7))).toBe('Ana Ruiz · Claude Code (writing)');
    expect(whoWords(numbered(running, 8))).toBe('Lea Park, who asked for it');
    expect(whoWords(step(9, 'Proof', {performer: {capability: 'writing'}}))).toBe('Nobody yet (writing)');
    expect(whoWords(step(9, 'Proof', {assignee: {kind: 'team', team: {id: 'tem_payments', name: 'Payments'}, member: null, agent: null}}))).toBe('Payments team, anyone in it');
  });

  it('gives each row one fact by its state: when a running step started, when a done one closed and how, a skip reason, what a pending step waits for', () => {
    const running = run();
    expect(factOf(numbered(running, 6), running, now, zone)).toBe('Since 10:05');
    expect(factOf(numbered(running, 5), running, now, zone)).toBe('Closed today at 09:40');
    expect(factOf(numbered(running, 3), running, now, zone)).toBe('Closed Dec 19');
    expect(factOf(numbered(running, 1), running, now, zone)).toBe('Closed Dec 18, approved by Omar Haddad');
    expect(factOf(numbered(running, 4), running, now, zone)).toBe('“Every corpus entry was screened when it was added.” Ana Ruiz');
    expect(factOf(numbered(running, 7), running, now, zone)).toBe('Starts when 6 closes');
  });

  it('adds an outcome other than done to when a step closed, and says when an unverified step’s session ended', () => {
    const running = run();
    const requested = {...numbered(running, 6), state: 'done' as const, outcome: 'changes_requested', ended_at: '2026-12-21T09:30:00Z'};
    expect(factOf(requested, running, now, zone)).toBe('Closed today at 10:30, changes requested');
    const unverified = {...numbered(running, 6), state: 'unverified' as const, ended_at: '2026-12-21T09:31:00Z'};
    expect(factOf(unverified, running, now, zone)).toBe('Session ended at 10:31');
  });

  it('falls back to what a step’s record says when the server sends no times: the approval, the results, the last checkpoint', () => {
    const running = run();
    const bare = (number: number) => ({...numbered(running, number), started_at: undefined, ended_at: undefined});
    expect(factOf(bare(1), running, now, zone)).toBe('Approved by Omar Haddad');
    expect(factOf(bare(5), running, now, zone)).toBe('3 results');
    expect(factOf(bare(6), running, now, zone)).toBe('Last saved 10:20');
  });

  it('reads baton’s own words for a step the run never reached without quotes or an author, and no fact when the reason is absent', () => {
    const running = run();
    expect(factOf(step(9, 'Proof', {state: 'skipped', skip_reason: {text: 'Not reached: the run followed end.', author: null}}), running, now, zone)).toBe('Not reached: the run followed end.');
    expect(factOf(step(9, 'Proof', {state: 'skipped'}), running, now, zone)).toBeNull();
  });

  it('lists what a step needs to start: each step it depends on, closed or not, and a skipped one with its reason', () => {
    const running = run();
    expect(toStart(numbered(running, 6), running)).toEqual([{met: true, text: '5. Extract findings with citations is closed'}]);
    expect(toStart(numbered(running, 7), running)).toEqual([{met: false, text: '6. Fact check is not closed yet'}]);
    expect(toStart(step(5, 'Extract', {depends_on: [4]}), running)).toEqual([{met: true, text: '4. Screen sources was skipped: “Every corpus entry was screened when it was added.” Ana Ruiz'}]);
  });

  it('lists what a step still needs to close, as the contract’s needs say', () => {
    const running = run();
    expect(toClose(numbered(running, 6))).toEqual([{met: false, text: 'A passed fact check of every finding, by someone other than its author: 1 of 3'}]);
    expect(toClose(numbered(running, 1))).toEqual([]);
  });

  it('lists each approval with who gave it, when, and the reason of a rejection', () => {
    const running = run();
    const one = numbered(running, 1);
    expect(approvalLines(one, now, zone)).toEqual([{text: 'Approved by Omar Haddad, Dec 18, 16:02', reason: null, wrote: null}]);
    const approval = one.approvals![0];
    const rejected = {...one, approvals: [{...approval, verdict: 'rejected' as const, approver: {...approval.approver, member: lea}, reason: {text: 'The DE figure must be checked against the new fee table.', author: lea}}]};
    expect(approvalLines(rejected, now, zone)[0]).toEqual({text: 'Changes requested by Lea Park, Dec 18, 16:02', reason: '“The DE figure must be checked against the new fee table.”', wrote: null});
  });

  it('names the inputs an approver had written when they approved, and nothing when they wrote none (D869)', () => {
    const one = numbered(run(), 1);
    const approval = one.approvals![0];
    const nl = {result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding' as const, title: 'NL fees'}, version: 2};
    const es = {result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2e5', kind: 'finding' as const, title: 'ES fees'}, version: 1};
    const wrote = (approver_wrote: typeof approval.approver_wrote) => approvalLines({...one, approvals: [{...approval, approver_wrote}]}, now, zone)[0].wrote;
    expect(wrote({count: 1, inputs: [nl]})).toBe('Omar Haddad wrote 1 of its inputs: NL fees.');
    expect(wrote({count: 2, inputs: [nl, es]})).toBe('Omar Haddad wrote 2 of its inputs: NL fees and ES fees.');
    expect(wrote({count: 0, inputs: []})).toBeNull();
    expect(wrote(null)).toBeNull();
  });

  it('names each mark’s record, and a finding without a topic as such', () => {
    const marked = step(7, 'Write the report', {
      marks: [
        {mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: at('2026-12-21T09:20:00Z'), result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}},
        {mark: 'source_missing', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2fr', since: at('2026-12-21T09:20:00Z'), result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr', kind: 'finding', title: null}},
        {mark: 'input_changed', because: 'res_01jfb0q4z6x8n2m4k6h8g0f2v1', since: at('2026-12-21T09:40:00Z'), result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2v2', kind: 'analysis', title: 'EU fee volumes'}},
      ],
    });
    expect(markLines(marked)).toEqual([
      {state: 'sourceChanged', name: 'DE fees', result: 'res_01jfb0q4z6x8n2m4k6h8g0f2de'},
      {state: 'sourceMissing', name: 'a finding without a topic', result: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr'},
      {state: 'inputChanged', name: 'EU fee volumes', result: 'res_01jfb0q4z6x8n2m4k6h8g0f2v2'},
    ]);
  });

  it('says to the approver that the step waits for their approval, with the inbox; to everyone else whose approval it waits for', () => {
    const approval = run({approvals_missing: ['stp_01jfb0q4z6x8n2m4k6h8g0s008'], steps: run().steps.map((one) => (one.number >= 6 && one.number <= 7 ? {...one, state: 'done'} : one.number === 8 ? {...one, state: 'running'} : one))});
    const asks: StepAsk[] = [{step: 'stp_01jfb0q4z6x8n2m4k6h8g0s008', kind: 'approval', inbox: 'inb_01jfb0q4z6x8n2m4k6h8g0ap08', askedAt: '2026-12-21T09:31:00Z'}];
    const eight = numbered(approval, 8);
    expect(waitsFor(eight, approval, {reader: lea.id, asks, past: false, now, zone})).toEqual({line: 'Waits for your approval.', action: {kind: 'inbox', link: ['/inbox', 'inb_01jfb0q4z6x8n2m4k6h8g0ap08'], label: 'Open it in your inbox'}});
    expect(waitsFor(eight, approval, {reader: ben.id, asks: [], past: false, now, zone})).toEqual({line: 'Waits for Lea Park’s approval.', action: null});
    // A past moment offers no action, even to the approver.
    expect(waitsFor(eight, approval, {reader: lea.id, asks, past: true, now, zone})?.action).toBeNull();
  });

  it('tells the person a running step is theirs, and everyone else who is on it with which agent, since when', () => {
    const running = run();
    expect(waitsFor(numbered(running, 6), running, {reader: ben.id, asks: [], past: false, now, zone})?.line).toBe('Yours, with Claude Cowork, since 10:05.');
    expect(waitsFor(numbered(running, 6), running, {reader: lea.id, asks: [], past: false, now, zone})?.line).toBe('Ben Okafor is on it with Claude Cowork, since 10:05.');
    const earlier = {...numbered(running, 6), started_at: '2026-12-19T15:40:00Z'};
    expect(waitsFor(earlier, running, {reader: lea.id, asks: [], past: false, now, zone})?.line).toBe('Ben Okafor is on it with Claude Cowork, since Dec 19 at 16:40.');
    expect(waitsFor({...earlier, started_at: null}, running, {reader: lea.id, asks: [], past: false, now, zone})?.line).toBe('Ben Okafor is on it with Claude Cowork.');
  });

  it('offers the command to start a ready step only to its person, and to others says whose agent it waits for', () => {
    const ready = run({steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'done'} : one))});
    const seven = numbered(ready, 7);
    expect(waitsFor(seven, ready, {reader: ana.id, asks: [], past: false, now, zone})).toEqual({
      line: 'Ready for you. Ask your agent to start step 7, or run:',
      action: {kind: 'command', command: 'baton step start stp_01jfb0q4z6x8n2m4k6h8g0s007'},
    });
    expect(waitsFor(seven, ready, {reader: lea.id, asks: [], past: false, now, zone})).toEqual({line: 'Ready for Ana Ruiz’s Claude Code agent to start.', action: null});
    expect(waitsFor(seven, ready, {reader: ana.id, asks: [], past: true, now, zone})?.action).toBeNull();
  });

  it('offers resuming an unverified step to its person, and Give to… to the owner', () => {
    const unverified = run({
      steps: run().steps.map((one) =>
        one.number === 6 ? {...one, state: 'unverified', last_checkpoint: {...one.last_checkpoint!, cause: 'session_ended', recorded_at: '2026-12-21T09:31:00Z'}} : one,
      ),
    });
    const six = numbered(unverified, 6);
    expect(waitsFor(six, unverified, {reader: ben.id, asks: [], past: false, now, zone})).toEqual({
      line: 'Your session ended at 10:31 before the step closed. Your next session names it in its briefing. Or resume it now:',
      action: {kind: 'command', command: 'baton step resume stp_01jfb0q4z6x8n2m4k6h8g0s006'},
    });
    expect(waitsFor(six, unverified, {reader: ana.id, asks: [], past: false, now, zone})).toEqual({
      line: 'Ben Okafor’s Claude chat ended at 10:31 before the step closed.',
      action: {kind: 'give', link: ['/plans', 'P-ii8w0plan01'], query: {unit: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s006'}, label: 'Give to… in Who does what'},
    });
    // Any other host keeps its agent and session, with where it ran.
    const codex = {id: 'agt_ben_codex', host_kind: 'codex', label: 'Codex', device: {id: null, name: 'ben-xps', kind: 'local' as const}};
    const onLaptop = {...six, assignee: {...six.assignee!, agent: codex}};
    expect(waitsFor(onLaptop, unverified, {reader: ana.id, asks: [], past: false, now, zone})?.line).toBe('Ben Okafor’s Codex session on ben-xps ended at 10:31 before the step closed.');
    expect(waitsFor(six, unverified, {reader: lea.id, asks: [], past: false, now, zone})?.action).toBeNull();
  });

  it('says a step nobody could take when the run started, with Give to… for the owner', () => {
    const nobody = run({unassigned_steps: ['write-report'], steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'done'} : one.number === 7 ? {...one, assignee: null, definition_key: 'write-report'} : one))});
    expect(waitsFor(numbered(nobody, 7), nobody, {reader: ana.id, asks: [], past: false, now, zone})).toEqual({
      line: 'Nobody who can do writing could take it when the run started.',
      action: {kind: 'give', link: ['/plans', 'P-ii8w0plan01'], query: {unit: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s007'}, label: 'Give to… in Who does what'},
    });
  });

  it('says nobody is on an open step of a run that ended early', () => {
    const ended = run({state: 'ended', ended_by: lea});
    expect(waitsFor(numbered(ended, 6), ended, {reader: lea.id, asks: [], past: false, now, zone})).toBeNull();
  });

  it('folds every step an ended run left open under one row, a marked step too, and the marked closed steps before them', () => {
    const marked = run().steps.map((one) => (one.number === 3 ? {...one, needs_recheck: true} : one));
    const ended = run({state: 'ended', ended_by: ana, steps: marked});
    expect(leftOpenFold(ended)?.label).toBe('Steps 6 to 8, left open');
    expect(leftOpenFold(ended)?.steps.map((one) => one.number)).toEqual([6, 7, 8]);
    expect(foldOf(ended)?.steps.map((one) => one.number)).toEqual([1, 2, 3, 4, 5]);
    // A run that goes on keeps a step that needs a look out of its folds.
    expect(foldOf(run({steps: marked}))?.steps.map((one) => one.number)).toEqual([1, 2, 4, 5]);
    expect(leftOpenFold(run())).toBeNull();
  });

  it('opens no step of an ended run unless the address names it, and says of each open step that it was left open', () => {
    const ended = run({state: 'ended', ended_by: ana});
    expect(ended.steps.filter((one) => expandedByDefault(one, ended, null)).map((one) => one.number)).toEqual([]);
    expect(ended.steps.filter((one) => expandedByDefault(one, ended, 7)).map((one) => one.number)).toEqual([7]);
    expect([6, 7, 8].map((number) => factOf(numbered(ended, number), ended, now, zone))).toEqual(['Left open when the run ended', 'Left open when the run ended', 'Left open when the run ended']);
    expect(factOf(numbered(ended, 4), ended, now, zone)).toBe('“Every corpus entry was screened when it was added.” Ana Ruiz');
  });

  it('says where each outcome of a step leads, as the step’s transitions say: a later step, an earlier one, the end', () => {
    const running = run();
    expect(closesAs(numbered(running, 6), running)).toEqual(['Done, then 7. Write the report', 'Changes requested, back to 5. Extract findings with citations']);
    expect(closesAs(numbered(running, 8), running)).toEqual(['Approved, and the run is done', 'Changes requested, back to 7. Write the report']);
  });

  it('names the step an outcome lands on past a skipped one, and the run’s end when the steps after it were skipped', () => {
    const running = run();
    const past = {...numbered(running, 6), transitions: [{outcome: 'done', to: {number: 8, name: 'Review and approve'}}, {outcome: 'changes_requested', to: null}]};
    expect(closesAs(past, running)).toEqual(['Done, then 8. Review and approve', 'Changes requested, and the run is done']);
  });

  it('names a step’s outcomes on one line without transitions, and says nothing for one outcome, a closed step or an ended run', () => {
    const running = run();
    expect(closesAs({...numbered(running, 6), transitions: undefined}, running)).toEqual(['Done or changes requested']);
    expect(closesAs({...numbered(running, 6), transitions: []}, running)).toEqual(['Done or changes requested']);
    expect(closesAs(numbered(running, 7), running)).toEqual([]);
    expect(closesAs(numbered(running, 1), running)).toEqual([]);
    const ended = run({state: 'ended', ended_by: ana});
    expect(closesAs(numbered(ended, 6), ended)).toEqual([]);
  });

  it('says who started the run and when, with the agent when one did, and who owns it now', () => {
    expect(runFacts(run(), now, zone)).toBe('started by Lea Park on Dec 18 · owned by Ana Ruiz');
    const agent = {id: 'agt_ana_code', host_kind: 'claude-code', label: 'Claude Code'};
    const byAgent = run({started_at: '2026-12-21T07:58:00Z', started_by: {member: ana, agent, device: null, session: null, trust: 'mcp_device', at: '2026-12-21T07:58:00Z'}});
    expect(runFacts(byAgent, now, zone)).toBe('started by Ana Ruiz with Claude Code today at 08:58 · owned by Ana Ruiz');
    expect(runFacts(run({started_by: null}), now, zone)).toBe('started on Dec 18 · owned by Ana Ruiz');
  });

  it('says who ended a run and why, before its steps closed; without who, the line leaves the name out', () => {
    const ended = run({state: 'ended', ended_at: '2027-01-05T10:20:00Z', ended_by: lea, end_reason: {text: 'The client paused the study until February.', author: lea}});
    expect(endedLine(ended, now, zone)).toBe('Ended on Jan 5 at 11:20 by Lea Park before its steps closed: “The client paused the study until February.”');
    expect(endedLine({...ended, ended_by: null}, now, zone)).toBe('Ended on Jan 5 at 11:20 before its steps closed: “The client paused the study until February.”');
    expect(endedLine(run(), now, zone)).toBeNull();
  });

  it('names a result from its details, never its statement: a finding by its topic, a report by its file name', () => {
    expect(resultTitle(finding('res_01jfb0q4z6x8n2m4k6h8g0f2de', 'DE fees'))).toBe('DE fees');
    const report = {...finding('res_01jfb0q4z6x8n2m4k6h8g0f2r6', 'x'), kind: 'report' as const, details: {uri: 'https://acme.sharepoint.com/sites/pricing/EU%20fee%20report.docx', statement: 'Never shown'}} as unknown as Parameters<typeof resultTitle>[0];
    expect(resultTitle(report)).toBe('EU fee report.docx');
    const bare = {...finding('res_01jfb0q4z6x8n2m4k6h8g0f2zz', 'x'), details: {statement: 'Never shown'}} as unknown as Parameters<typeof resultTitle>[0];
    expect(resultTitle(bare)).toBe(bare.natural_key);
  });

  it('names a result by its file name without a link’s query or fragment, so a signed link never shows its signature', () => {
    const of = (kind: string, uri: string) => ({...finding('res_01jfb0q4z6x8n2m4k6h8g0f2r7', 'x'), kind, details: {uri, statement: 'Never shown'}}) as unknown as Parameters<typeof resultTitle>[0];
    expect(resultTitle(of('report', 'https://bucket.example.com/q3/report.pdf?X-Amz-Signature=abc123#page=2'))).toBe('report.pdf');
    // An encoded ? in the path is part of the name, not a query.
    expect(resultTitle(of('report', 'https://h.example.com/a/what%3Fnot.pdf?sig=s#f'))).toBe('what?not.pdf');
    // A local file name keeps a # that is part of it.
    expect(resultTitle(of('document_version', 'C:\\notes\\plan#2.docx'))).toBe('plan#2.docx');
  });

  it('names a result by its raw file name when a bare percent sign makes it no encoded name', () => {
    // A local path is a plain string in the contract: "100%" is no escape, so the name stays as the agent wrote it.
    const report = {...finding('res_01jfb0q4z6x8n2m4k6h8g0f2g1', 'x'), kind: 'report' as const, details: {uri: '/Users/lea/reports/growth 100%.docx'}} as unknown as Parameters<typeof resultTitle>[0];
    expect(resultTitle(report)).toBe('growth 100%.docx');
    const analysis = {...finding('res_01jfb0q4z6x8n2m4k6h8g0f2g2', 'x'), kind: 'analysis' as const, details: {method_uri: 'C:\\Users\\lea\\methods\\margin 5%.ipynb'}} as unknown as Parameters<typeof resultTitle>[0];
    expect(resultTitle(analysis)).toBe('margin 5%.ipynb');
  });

  it('counts what the run produced by kind, findings so far while it runs', () => {
    const results = [finding('res_01jfb0q4z6x8n2m4k6h8g0f2de', 'DE fees'), finding('res_01jfb0q4z6x8n2m4k6h8g0f2fr', 'FR fees'), finding('res_01jfb0q4z6x8n2m4k6h8g0f2n1', 'NL fees')];
    expect(producedHeading(results, run())).toBe('What it produced · 3 findings so far');
    expect(producedHeading([...results, {...results[0], id: 'res_01jfb0q4z6x8n2m4k6h8g0f2r6', kind: 'report'}], run({state: 'done'}))).toBe('What it produced · 1 report and 3 findings');
    expect(producedHeading([], run())).toBe('What it produced');
  });
});

// The run controls (docs/design/run-view.md, Run controls; D1122, D1124): Start step n and the moves a step's state
// allows, for the step's assignee and the run's owner only, never at a past moment or on a finished run.
describe('run controls', () => {
  const as = (state: Step['state'], extra: Partial<Step> = {}) => {
    const base = run();
    // A pending step's needs are what it needs to start; the running step's own needs are what it needs to close.
    return run({steps: base.steps.map((one) => (one.number === 6 ? {...one, state, needs: [], ...extra} : one))});
  };
  const six = (of: Run) => numbered(of, 6);

  it('offers them to the step’s assignee and the run’s owner, and to nobody else, at a past moment or on a finished run', () => {
    const running = run();
    expect(stepControls(six(running), running, ben.id, false)?.moves).toEqual(['close', 'block']);
    expect(stepControls(six(running), running, ana.id, false)?.moves).toEqual(['close', 'block']);
    expect(stepControls(six(running), running, lea.id, false)).toBeNull();
    expect(stepControls(six(running), running, null, false)).toBeNull();
    expect(stepControls(six(running), running, ben.id, true)).toBeNull();
    expect(stepControls(six(running), run({state: 'ended'}), ana.id, false)).toBeNull();
    expect(stepControls(six(running), run({state: 'done'}), ana.id, false)).toBeNull();
  });

  it('starts a pending step only when every To start need is met', () => {
    const ready = as('pending');
    expect(stepControls(six(ready), ready, ben.id, false)?.start).toBe(true);
    const seven = numbered(ready, 7);
    expect(stepControls(seven, ready, ana.id, false)).toEqual({start: false, moves: []});
    const needing = as('pending', {needs: [{type: 'input', detail: 'The corpus EU fee benchmarks is screened'}]});
    expect(stepControls(six(needing), needing, ben.id, false)?.start).toBe(false);
    expect(stepControls(six(run()), run(), ben.id, false)?.start).toBe(false);
  });

  it('offers only the moves the step’s state allows, skip only for an optional step or a run with no playbook', () => {
    const moves = (state: Step['state'], extra: Partial<Step> = {}, overrides: Partial<Run> = {}) => {
      const of = {...as(state, extra), ...overrides};
      return stepControls(six(of), of, ben.id, false)?.moves;
    };
    expect(moves('pending')).toEqual([]);
    expect(moves('pending', {optional: true})).toEqual(['skip']);
    expect(moves('pending', {}, {playbook: null})).toEqual(['skip']);
    expect(moves('running', {optional: true})).toEqual(['close', 'block', 'skip']);
    expect(moves('blocked')).toEqual(['unblock']);
    expect(moves('blocked', {optional: true})).toEqual(['unblock', 'skip']);
    expect(moves('done')).toEqual(['reopen']);
    expect(moves('skipped')).toEqual(['reopen']);
    // An unverified step is resumed from the CLI or the agent, never here; its waits-for line says how (D1124).
    expect(moves('unverified')).toEqual([]);
  });

  it('names each move by its result, with an ellipsis when it asks for words first', () => {
    const step = six(run());
    expect((['close', 'block', 'unblock', 'skip', 'reopen'] as const).map((move) => moveLabel(move, step))).toEqual(['Close step 6…', 'Block step 6…', 'Unblock step 6', 'Skip step 6…', 'Reopen step 6…']);
  });

  it('tells the person who may act that she can act here, as the waits-for line', () => {
    const ready = as('pending', {assignee: {kind: 'agent', member: lea, agent: {id: 'agt_lea_code', host_kind: 'claude_code', label: 'Claude Code'}, team: null}});
    expect(waitsFor(six(ready), ready, {reader: lea.id, asks: [], past: false, controls: true, now, zone})).toEqual({line: 'Ready for you. Start it here, or ask your agent to start step 6.', action: null});
    // Without the controls (a past moment, or a view that offers none), the command to copy, as before.
    expect(waitsFor(six(ready), ready, {reader: lea.id, asks: [], past: false, now, zone})?.action).toEqual({kind: 'command', command: `baton step start ${six(ready).id}`});
    const started = as('running', {assignee: six(ready).assignee, started_at: '2026-12-21T09:43:00Z'});
    expect(waitsFor(six(started), started, {reader: lea.id, asks: [], past: false, controls: true, now, zone})?.line).toBe('Yours, since 10:43. Ask your agent to work on it, or close it here with Move step 6 when it is done.');
  });
});
