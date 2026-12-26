import {Component, signal, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {beforeEach, describe, expect, it, vi} from 'vitest';
import {userEvent} from 'vitest/browser';
import {RunView, Toasts, type Result, type Run, type Session, type Step} from 'baton-ui';
import {finding, lea, openAfterEscapes, run, session, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {RunControls} from './run-controls';

// The run controls as the Run tab wires them (docs/design/run-view.md, Run controls; D1122): each control is one call
// of the person's console sign-in session (transitionStep, carryRun), with its busy words, its toast, and its refusal
// said where the person looks.

@Component({
  imports: [RunView, RunControls],
  template: `
    <!-- The controls first, so their inputs are set before the view reads their state. -->
    <bt-run-controls #controls [run]="run()" [results]="results()" projectName="EU fee launch" [view]="view" (changed)="changes = changes + 1" />
    <bt-run-view #view [run]="run()" [reader]="'mbr_lea'" [asks]="[]" [results]="results()" [focus]="focus()" [controls]="controls.state()" [carry]="controls.banner()" (act)="controls.act($event)" (carryRun)="controls.openCarry($event)" />
  `,
})
class Host {
  readonly run = signal<Run>(run());
  readonly results = signal<readonly Result[]>([]);
  /** The step the address names (?step=). */
  readonly focus = signal<number | null>(null);
  readonly controls = viewChild.required<RunControls>('controls');
  changes = 0;
}

const RUN = 'run_01jfb0q4z6x8n2m4k6h8g0f2b1';
const SIX = 'stp_01jfb0q4z6x8n2m4k6h8g0s006';
const leaCode = {id: 'agt_lea_code', host_kind: 'claude-code', label: 'Claude Code'};
const withSix = (fields: Partial<Step>, more: Partial<Run> = {}): Run => run({...more, steps: run().steps.map((one) => (one.number === 6 ? {...one, needs: [], ...fields} : one)) as Run['steps']});
/** AC-453's moment: step 6 is Lea's with Claude Code and pending, step 5 closed. */
const ready = () => withSix({state: 'pending', marks: [], last_checkpoint: null, started_at: null, assignee: {kind: 'agent', member: {id: 'mbr_lea', display_name: 'Lea Park'}, agent: leaCode, team: null}});
const running = () => withSix({state: 'running', started_at: '2026-12-21T09:43:00Z', assignee: {kind: 'agent', member: {id: 'mbr_lea', display_name: 'Lea Park'}, agent: leaCode, team: null}});

/** baton failed with an error the console has no sentence of its own for: an admin needs the details. */
const UNAVAILABLE = {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-8d2c4e6a0b1f3957'};
const FAILED = {status: 500, statusText: 'Internal Server Error'};

/** The generic sentence as the alert of `place`, and Copy details after it, outside the alert, copying what an admin needs. */
async function expectCopyDetails(place: HTMLElement, look: 'quiet' | 'secondary', settle: () => Promise<void>): Promise<void> {
  const writes: string[] = [];
  vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
  const alert = place.querySelector<HTMLElement>('[role="alert"]')!;
  expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
  const copy = [...place.querySelectorAll('button')].find((one) => visibleText(one) === 'Copy details');
  expect(copy, 'Copy details beside the sentence').toBeDefined();
  expect(alert.contains(copy!)).toBe(false);
  expect(copy!.classList.contains('quiet')).toBe(look === 'quiet');
  copy!.click();
  await settle();
  expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-8d2c4e6a0b1f3957$/);
}

async function render(of: Run, results: readonly Result[] = []) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.run.set(of);
  fixture.componentInstance.results.set(results);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  };
  const button = (name: string) => [...element.querySelectorAll<HTMLButtonElement>('button')].find((one) => (one.getAttribute('aria-label') ?? one.textContent!.replace(/\s+/g, ' ').trim()) === name) ?? null;
  const transitions = () => http().match((request) => request.method === 'POST' && request.url === `/v1/runs/${RUN}/steps/${SIX}/transitions`);
  return {fixture, element, settle, button, transitions, host: fixture.componentInstance};
}

describe('RunControls', () => {
  beforeEach(async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = me('member');
    const loaded = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', {...reader, principal: {...reader.principal, scopes: ['read', 'work'], session: {id: 'ses_lea_console'}}});
    await loaded;
  });

  it('starts step 6 with one call, keeps the button busy while it sends, then says it started and reads the run again (AC-453)', async () => {
    const {button, transitions, settle, host, element} = await render(ready());
    button('Start step 6, Fact check')!.click();
    await settle();
    const [sent] = transitions();
    expect(sent.request.body).toEqual({event: 'start'});
    expect(sent.request.headers.get('Idempotency-Key')).toBeTruthy();
    expect(button('Starting step 6…, Fact check')!.getAttribute('aria-disabled')).toBe('true');
    sent.flush({...ready().steps[5], state: 'running'});
    await settle();
    answer(`/v1/runs/${RUN}`, running());
    await settle();
    expect(TestBed.inject(Toasts).message()?.text).toBe('Started step 6, Fact check.');
    expect(host.changes).toBe(1);
    expect(element.querySelector('#step-6 [role="alert"]')).toBeNull();
  });

  it('says in place why baton refused the start, from the step as it reads it again', async () => {
    const {button, transitions, settle, element, host} = await render(ready());
    button('Start step 6, Fact check')!.click();
    await settle();
    transitions()[0].flush({type: 'https://baton.firefly.dev/problems/entry-criteria-unmet', title: 'Entry criteria unmet', status: 409, detail: 'Step 6 cannot start yet: it needs 5. Extract findings with citations closed.'}, {status: 409, statusText: 'Conflict'});
    await settle();
    answer(`/v1/runs/${RUN}`, ready());
    await settle();
    expect(visibleText(element.querySelector<HTMLElement>('#step-6 [role="alert"]')!)).toBe('Step 6 cannot start yet: it needs 5. Extract findings with citations closed.');
    expect(button('Start step 6, Fact check')!.getAttribute('aria-disabled')).toBeNull();
    expect(host.changes).toBe(1);
  });

  it('offers Copy details in the step’s place, a quiet button, when baton fails a start with an error the console has no sentence for', async () => {
    const {button, transitions, settle, element} = await render(ready());
    button('Start step 6, Fact check')!.click();
    await settle();
    transitions()[0].flush(UNAVAILABLE, FAILED);
    await settle();
    answer(`/v1/runs/${RUN}`, ready());
    await settle();
    await expectCopyDetails(element.querySelector<HTMLElement>('#step-6 .refusal')!, 'quiet', settle);
  });

  it('offers Copy details in the Block dialog when baton fails a move with an error the console has no sentence for', async () => {
    const {button, transitions, settle, element} = await render(running());
    button('Block step 6…')!.click();
    await settle();
    const block = element.querySelector<HTMLDialogElement>('bt-reason-dialog dialog')!;
    const reason = block.querySelector<HTMLTextAreaElement>('textarea')!;
    reason.value = 'Lea’s decision on Italy';
    reason.dispatchEvent(new Event('input'));
    await settle();
    block.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    transitions()[0].flush(UNAVAILABLE, FAILED);
    await settle();
    answer(`/v1/runs/${RUN}`, running());
    await settle();
    await expectCopyDetails(block, 'secondary', settle);
  });

  it('offers Copy details in the Close dialog when baton fails a close with an error the console has no sentence for', async () => {
    const {button, transitions, settle, element} = await render(running());
    button('Close step 6…')!.click();
    await settle();
    const close = element.querySelector<HTMLDialogElement>('bt-close-step-dialog dialog')!;
    close.querySelector<HTMLInputElement>('input[name="close-glyph"][value="✓"]')!.click();
    const text = close.querySelector<HTMLTextAreaElement>('textarea')!;
    text.value = 'Checked 3 findings against their sources: NL, DE and FR hold.';
    text.dispatchEvent(new Event('input'));
    close.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    transitions()[0].flush(UNAVAILABLE, FAILED);
    await settle();
    answer(`/v1/runs/${RUN}`, running());
    await settle();
    await expectCopyDetails(close, 'secondary', settle);
  });

  it('offers Copy details in the Carry dialog when baton fails a carry with an error the console has no sentence for', async () => {
    const orphaned = run({id: RUN, goal: {text: 'Fee table refresh', author: lea}, owner: {id: 'mbr_lea', display_name: 'Lea Park'}, state: 'orphaned', session: 'ses_lea_old', project: 'prj_eu_fee_launch'});
    const {button, settle, element} = await render(orphaned);
    answer('/v1/sessions/ses_lea_old', {type: 'https://baton.firefly.dev/problems/not-found', title: 'Not found', status: 404}, 404);
    await settle();
    button('Carry into a session…')!.click();
    await settle();
    answer('/v1/sessions', {items: [session({id: 'ses_lea_cc', member: lea, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}})], next_cursor: null});
    await settle();
    element.querySelector<HTMLButtonElement>('bt-carry-dialog button[type="submit"]')!.click();
    await settle();
    http().expectOne(`/v1/runs/${RUN}:carry`).flush(UNAVAILABLE, FAILED);
    await settle();
    await expectCopyDetails(element.querySelector<HTMLDialogElement>('bt-carry-dialog dialog')!, 'secondary', settle);
  });

  it('closes a running step only with how it went and what shows it, and keeps what was typed when baton refuses', async () => {
    const results = [finding('res_01jfb0q4z6x8n2m4k6h8g0f2de', 'DE fees')];
    const {button, transitions, settle, element} = await render(withSix({state: 'running', assignee: running().steps[5].assignee, results: ['res_01jfb0q4z6x8n2m4k6h8g0f2de']}), results);
    button('Close step 6…')!.click();
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-close-step-dialog dialog')!;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1')!)).toBe('Close step 6, Fact check?');
    expect([...dialog.querySelectorAll('input[name="close-outcome"]')].map((one) => [(one as HTMLInputElement).checked, visibleText(one.closest('label')!)])).toEqual([
      [true, 'Done, then 7. Write the report starts when it is ready'],
      [false, 'Changes requested, back to 5. Extract findings with citations'],
    ]);
    expect([...dialog.querySelectorAll<HTMLInputElement>('input[name="close-glyph"]')].some((one) => one.checked)).toBe(false);
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    expect(visibleText(dialog)).toContain('Choose how it went.');
    expect(visibleText(dialog)).toContain('Write what shows it, or choose a result.');
    expect(transitions()).toHaveLength(0);
    dialog.querySelector<HTMLInputElement>('input[name="close-glyph"][value="✓"]')!.click();
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    // How it went alone is not enough: what shows it is needed too.
    expect(visibleText(dialog)).not.toContain('Choose how it went.');
    expect(visibleText(dialog)).toContain('Write what shows it, or choose a result.');
    expect(transitions()).toHaveLength(0);
    const text = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    text.value = 'Checked 3 findings against their sources: NL, DE and FR hold.';
    text.dispatchEvent(new Event('input'));
    dialog.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    const [sent] = transitions();
    expect(sent.request.body).toEqual({event: 'close', outcome: 'done', glyph: '✓', text: 'Checked 3 findings against their sources: NL, DE and FR hold.', results: ['res_01jfb0q4z6x8n2m4k6h8g0f2de']});
    sent.flush(
      {type: 'https://baton.firefly.dev/problems/exit-criteria-unmet', title: 'Exit criteria unmet', status: 409, detail: 'Step 6 cannot close yet: it needs a passed fact check of every finding, by someone other than its author.', missing: ['a passed fact check of DE fees', 'a passed fact check of FR fees']},
      {status: 409, statusText: 'Conflict'},
    );
    await settle();
    answer(`/v1/runs/${RUN}`, withSix({state: 'running', assignee: running().steps[5].assignee}));
    await settle();
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector<HTMLElement>('[role="alert"]')!)).toBe(
      'Step 6 cannot close yet: it needs a passed fact check of every finding, by someone other than its author. Still missing: a passed fact check of DE fees and a passed fact check of FR fees. Closing as Changes requested needs no check.',
    );
    expect(text.value).toBe('Checked 3 findings against their sources: NL, DE and FR hold.');
  });

  it('blocks a step with what it waits for, and gives focus back to Move step 6 when the dialog closes', async () => {
    const {button, transitions, settle, element} = await render(running());
    const move = button('Move step 6, Fact check')!;
    button('Block step 6…')!.click();
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-reason-dialog dialog')!;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1')!)).toBe('Block step 6, Fact check?');
    expect(visibleText(dialog.querySelector('label')!)).toBe('What does it wait for?');
    const reason = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    reason.value = 'Lea’s decision on Italy';
    reason.dispatchEvent(new Event('input'));
    await settle();
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    const [sent] = transitions();
    expect(sent.request.body).toEqual({event: 'block', reason: 'Lea’s decision on Italy'});
    sent.flush({...running().steps[5], state: 'blocked'});
    await settle();
    answer(`/v1/runs/${RUN}`, withSix({state: 'blocked', assignee: running().steps[5].assignee}));
    await settle();
    expect(dialog.open).toBe(false);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Blocked step 6. Its row says what it waits for.');
    expect(document.activeElement).toBe(move);
  });

  // Someone moved step 6 first: its session ended (unverified, no moves), it was blocked (Unblock stays), or it was
  // closed (Reopen stays, and the row keeps its place out of the fold).
  it.each<{now: string; said: string; focus: 'its row' | 'Move step 6'; moved: Partial<Step>}>([
    {now: 'unverified', said: 'Step 6 is unverified now.', focus: 'its row', moved: {state: 'unverified'}},
    {now: 'done', said: 'Step 6 is done now: it closed at 10:44.', focus: 'Move step 6', moved: {state: 'done', outcome: 'done', ended_at: '2026-12-21T09:44:00Z', marks: []}},
    {now: 'blocked', said: 'Step 6 is blocked now: it is yours, since 10:43.', focus: 'Move step 6', moved: {state: 'blocked', started_at: '2026-12-21T09:43:00Z', needs: [{type: 'decision', detail: 'Lea’s decision on Italy'}]}},
  ])('gives focus to $focus when a refused close finds step 6 $now', async ({said, focus, moved}) => {
    const {button, transitions, settle, element, host} = await render(running());
    button('Close step 6…')!.click();
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-close-step-dialog dialog')!;
    dialog.querySelector<HTMLInputElement>('input[name="close-glyph"][value="✓"]')!.click();
    const text = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    text.value = 'Checked 3 findings against their sources: NL, DE and FR hold.';
    text.dispatchEvent(new Event('input'));
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    transitions()[0].flush({type: 'https://baton.firefly.dev/problems/transition-not-allowed', title: 'Transition not allowed', status: 409, allowed_transitions: []}, {status: 409, statusText: 'Conflict'});
    await settle();
    const after = withSix({...moved, assignee: running().steps[5].assignee});
    answer(`/v1/runs/${RUN}`, after);
    await settle();
    // The Run tab reads the run again after the dialog closed.
    host.run.set(after);
    await settle();
    expect(dialog.open).toBe(false);
    expect(visibleText(element.querySelector<HTMLElement>('#step-6 [role="alert"]')!)).toBe(said);
    expect(document.activeElement).toBe(focus === 'its row' ? element.querySelector('#step-6 > details > summary') : button('Move step 6, Fact check'));
  });

  it('keeps focus on Move step 6 after her own close on ?step=6, when the Run tab reads the run again', async () => {
    const {button, transitions, settle, element, host} = await render(running());
    // The address names step 6: the visit opens on its row.
    host.focus.set(6);
    await settle();
    expect(document.activeElement).toBe(element.querySelector('#step-6 > details > summary'));
    button('Close step 6…')!.click();
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-close-step-dialog dialog')!;
    dialog.querySelector<HTMLInputElement>('input[name="close-glyph"][value="✓"]')!.click();
    const text = dialog.querySelector<HTMLTextAreaElement>('textarea')!;
    text.value = 'Checked 3 findings against their sources: NL, DE and FR hold.';
    text.dispatchEvent(new Event('input'));
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    transitions()[0].flush({...running().steps[5], state: 'done'});
    await settle();
    const closed = withSix({state: 'done', outcome: 'done', ended_at: '2026-12-21T09:44:00Z', marks: [], assignee: running().steps[5].assignee});
    answer(`/v1/runs/${RUN}`, closed);
    await settle();
    expect(dialog.open).toBe(false);
    expect(document.activeElement).toBe(button('Move step 6, Fact check'));
    // The Run tab reads the run again after the close, and again on each live event: focus stays where she is.
    host.run.set(closed);
    await settle();
    host.run.set({...closed});
    await settle();
    expect(document.activeElement).toBe(button('Move step 6, Fact check'));
  });

  it('carries an orphaned run into a live session of hers in its project, listing her others apart, and says a refusal in the dialog (AC-456)', async () => {
    const orphaned = run({id: RUN, goal: {text: 'Fee table refresh', author: lea}, owner: {id: 'mbr_lea', display_name: 'Lea Park'}, state: 'orphaned', session: 'ses_lea_old', project: 'prj_eu_fee_launch'});
    const {button, settle, element, host} = await render(orphaned);
    answer('/v1/sessions/ses_lea_old', session({id: 'ses_lea_old', member: lea, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local', platform: 'macOS 15'}, state: 'ended', ended_at: '2026-12-19T16:05:00Z'}));
    await settle();
    expect(visibleText(element.querySelector<HTMLElement>('.run-carry .what')!)).toBe('Nothing runs Fee table refresh: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05. Carry it into a session of EU fee launch to go on.');
    button('Carry into a session…')!.click();
    await settle();
    const listed = http().expectOne((request) => request.url === '/v1/sessions' && request.params.get('member') === 'me' && request.params.get('live') === 'true');
    const mine = (id: string, fields: Partial<Session>) => session({id, member: lea, ...fields});
    const code = mine('ses_lea_cc', {project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local', platform: 'macOS 15'}, last_seen_at: '2026-12-21T09:42:00Z'});
    const chat = mine('ses_lea_chat', {host_kind: 'mcp:claude-ai', agent: {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: {id: null, name: 'Claude', kind: 'connector', platform: null}, project: {id: 'prj_payments', key: 'acme/payments'}});
    const signIn = mine('ses_lea_console', {host_kind: 'direct', device: {id: null, name: 'web console', kind: 'web_console', platform: null}, project: null});
    listed.flush({items: [signIn, chat, code], next_cursor: null});
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-carry-dialog dialog')!;
    expect(dialog.open).toBe(true);
    const options = [...dialog.querySelectorAll<HTMLInputElement>('input[name="carry-session"]')].map((one) => [one.value, one.checked, one.disabled]);
    expect(options).toEqual([
      ['ses_lea_cc', true, false],
      ['ses_lea_chat', false, true],
    ]);
    expect(visibleText(dialog)).toContain('Works in acme/payments.');
    dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await settle();
    const carry = http().expectOne(`/v1/runs/${RUN}:carry`);
    expect(carry.request.body).toEqual({session: 'ses_lea_cc'});
    carry.flush({...orphaned, state: 'running', session: 'ses_lea_cc'});
    await settle();
    answer(`/v1/runs/${RUN}`, {...orphaned, state: 'running', session: 'ses_lea_cc'});
    await settle();
    expect(dialog.open).toBe(false);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Carried Fee table refresh into Claude Code on lea-mbp.');
    expect(host.changes).toBe(1);
  });

  it('closes the Close step dialog on Escape, except while it closes the step', async () => {
    const {button, transitions, settle, element} = await render(running());
    const dialog = element.querySelector<HTMLDialogElement>('bt-close-step-dialog dialog')!;
    const ask = async () => {
      button('Close step 6…')!.click();
      await settle();
      await userEvent.click(dialog.querySelector<HTMLInputElement>('input[name="close-glyph"][value="✓"]')!);
      await userEvent.type(dialog.querySelector('textarea')!, 'Checked 3 findings against their sources.');
    };
    await ask();
    await userEvent.keyboard('{Escape}');
    expect(dialog.open).toBe(false);
    await ask();
    await userEvent.click(dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    await settle();
    // baton has not answered the close yet.
    expect(transitions()).toHaveLength(1);
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('closes the Carry dialog on Escape, except while it carries', async () => {
    const orphaned = run({id: RUN, goal: {text: 'Fee table refresh', author: lea}, owner: {id: 'mbr_lea', display_name: 'Lea Park'}, state: 'orphaned', session: 'ses_lea_old', project: 'prj_eu_fee_launch'});
    const {button, settle, element} = await render(orphaned);
    answer('/v1/sessions/ses_lea_old', session({id: 'ses_lea_old', member: lea, state: 'ended', ended_at: '2026-12-19T16:05:00Z'}));
    await settle();
    const ask = async () => {
      button('Carry into a session…')!.click();
      await settle();
      const live = session({id: 'ses_lea_cc', member: lea, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}});
      http().expectOne((request) => request.url === '/v1/sessions').flush({items: [live], next_cursor: null});
      await settle();
      const dialog = element.querySelector<HTMLDialogElement>('bt-carry-dialog dialog')!;
      await userEvent.click(dialog.querySelector<HTMLInputElement>('input[name="carry-session"]')!);
      return dialog;
    };
    const idle = await ask();
    await userEvent.keyboard('{Escape}');
    expect(idle.open).toBe(false);
    const dialog = await ask();
    await userEvent.click(dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!);
    await settle();
    // baton has not answered the carry yet.
    http().expectOne(`/v1/runs/${RUN}:carry`);
    expect(await openAfterEscapes(dialog)).toBe(true);
  });

  it('keeps the run orphaned and says why when baton refuses a carry into a session of another project (AC-453)', async () => {
    const orphaned = run({id: RUN, goal: {text: 'Fee table refresh', author: lea}, owner: {id: 'mbr_lea', display_name: 'Lea Park'}, state: 'orphaned', session: 'ses_lea_old', project: 'prj_eu_fee_launch'});
    const {button, settle, element} = await render(orphaned);
    answer('/v1/sessions/ses_lea_old', {type: 'https://baton.firefly.dev/problems/not-found', title: 'Not found', status: 404}, 404);
    await settle();
    button('Carry into a session…')!.click();
    await settle();
    // The list is older than the session's move to Payments, so the dialog still offers it.
    const code = session({id: 'ses_lea_cc', member: lea, project: {id: 'prj_eu_fee_launch', key: 'acme/eu-fee-launch'}, device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local', platform: 'macOS 15'}});
    answer('/v1/sessions', {items: [code], next_cursor: null});
    await settle();
    element.querySelector<HTMLButtonElement>('bt-carry-dialog button[type="submit"]')!.click();
    await settle();
    http()
      .expectOne(`/v1/runs/${RUN}:carry`)
      .flush({type: 'https://baton.firefly.dev/problems/run-in-another-project', title: 'Run in another project', status: 409, detail: 'Fee table refresh belongs to EU fee launch (acme/eu-fee-launch).'}, {status: 409, statusText: 'Conflict'});
    await settle();
    answer('/v1/sessions', {items: [{...code, project: {id: 'prj_payments', key: 'acme/payments'}}], next_cursor: null});
    await settle();
    const dialog = element.querySelector<HTMLDialogElement>('bt-carry-dialog dialog')!;
    expect(visibleText(dialog.querySelector<HTMLElement>('[role="alert"]')!)).toBe('Fee table refresh belongs to EU fee launch, and Claude Code on lea-mbp works in acme/payments. Carry it into a session of EU fee launch.');
    expect([...dialog.querySelectorAll<HTMLInputElement>('input[name="carry-session"]')].map((one) => [one.value, one.disabled])).toEqual([['ses_lea_cc', true]]);
    expect(dialog.querySelector('button[type="submit"]')).toBeNull();
  });
});
