import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {beforeEach, describe, expect, it} from 'vitest';
import {ana, ben, expectNoAxeViolations, finding, lea, run, visibleText} from '../../../testing';
import type {Result, Run} from '../api';
import {provideFixedClock} from '../time/clock';
import {RunView, type RunPlaybook} from './run-view';
import type {StepAsk} from './run-view-model';

@Component({
  imports: [RunView],
  template: `<bt-run-view [run]="run()" [reader]="reader()" [asks]="asks()" [results]="results()" [playbook]="playbook()" [past]="past()" [focus]="focus()" [traceLink]="['/history']" />`,
})
class Host {
  readonly run = signal<Run>(run());
  readonly playbook = signal<RunPlaybook | null>(null);
  readonly reader = signal<string | null>(lea.id);
  readonly asks = signal<readonly StepAsk[]>([]);
  readonly results = signal<readonly Result[]>([]);
  readonly past = signal(false);
  readonly focus = signal<number | null>(null);
}

/** EU fee benchmarks on January 7: steps 6 and 7 closed, step 8 waits for Lea's approval. */
const awaitingApproval = () =>
  run({
    approvals_missing: ['stp_01jfb0q4z6x8n2m4k6h8g0s008'],
    progress: {done: 5, counted: 6, skipped: 2, running: [8], active_minutes: 300},
    steps: run().steps.map((one) => (one.number === 6 || one.number === 7 ? {...one, state: 'done' as const, marks: [], last_checkpoint: null} : one.number === 8 ? {...one, state: 'running' as const, needs: [{type: 'approval', detail: '1 approval by Lea Park'}]} : one)),
  });
/** The same run after step 6 closed: step 7 is the first open step. */
const sixClosed = () => run({steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'done' as const, outcome: 'done', ended_at: '2026-12-21T09:44:00Z', marks: [], needs: []} : one))});
const leasAsk: StepAsk = {step: 'stp_01jfb0q4z6x8n2m4k6h8g0s008', kind: 'approval', inbox: 'inb_01jfb0q4z6x8n2m4k6h8g0ap08', askedAt: '2026-12-21T09:31:00Z'};

async function render(setup?: (host: Host) => void) {
  const fixture = TestBed.createComponent(Host);
  setup?.(fixture.componentInstance);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const step = (number: number) => element.querySelector<HTMLElement>(`#step-${number}`)!;
  return {fixture, element, step};
}

describe('RunView', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: [provideRouter([]), ...provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))]}));

  it('answers where the run stands in its status line: its state, the steps done of those that count, and the open step', async () => {
    const {element} = await render();
    const line = element.querySelector('.status-line')!;
    expect(visibleText(line.querySelector('bt-state-chip') as HTMLElement)).toBe('Running');
    expect(visibleText(line.querySelector('.counts') as HTMLElement)).toBe('3 of 6 steps done · 2 skipped');
    expect(visibleText(line.querySelector('.now') as HTMLElement)).toBe('Now 6. Fact check');
    expect(line.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('3 of 6 steps done');
  });

  it('says under the status line which playbook version the run follows, who started it and when, and who owns it', async () => {
    const {element} = await render((host) => host.playbook.set({title: 'Market and desk research', version: 1, latest: 1, link: null}));
    expect(visibleText(element.querySelector('.run-facts') as HTMLElement)).toBe('Follows Market and desk research, version 1, the latest · started by Lea Park on Dec 18 · owned by Ana Ruiz');
  });

  it('says when the run’s playbook version was withdrawn and which version fixed it, that the run stays on it, and why (D114)', async () => {
    const omar = {id: 'mbr_omar', display_name: 'Omar Haddad'};
    const {element} = await render((host) => {
      host.run.set(run({playbook: 'org:playbook/vendor-due-diligence@2', playbook_withdrawn_by: 'org:playbook/vendor-due-diligence@3'}));
      host.playbook.set({title: 'Vendor due diligence', version: 2, latest: 3, link: ['/org/work-types/playbooks', 'org', 'vendor-due-diligence'], withdrawn: {on: '2026-12-21T09:12:00Z', reason: {text: 'Step 4 asked for no independent check.', author: omar}}});
    });
    // AC-281 (D874): the facts line says the version is withdrawn and links the version that fixed it.
    const facts = element.querySelector('.run-facts') as HTMLElement;
    expect(visibleText(facts)).toMatch(/^Follows Vendor due diligence, version 2, which is withdrawn and fixed by version 3 · /);
    const fix = [...facts.querySelectorAll('a')].find((one) => visibleText(one) === 'version 3') as HTMLAnchorElement;
    expect(fix.getAttribute('href')).toBe('/org/work-types/playbooks/org/vendor-due-diligence');
    // The info line under it says when and why, without saying the fix again.
    const line = element.querySelector('.run-withdrawn') as HTMLElement;
    expect(visibleText(line.querySelector('.what'))).toBe('Withdrawn on Dec 21; this run stays on version 2, as its steps say.');
    expect(visibleText(line.querySelector('bt-authored-text'))).toContain('Step 4 asked for no independent check.');
    // Its info icon centers on the line's first row of text.
    const icon = line.querySelector('bt-icon')!.getBoundingClientRect();
    const what = line.querySelector('.what') as HTMLElement;
    const first = what.getBoundingClientRect().top + parseFloat(getComputedStyle(what).lineHeight) / 2;
    expect(Math.abs(icon.top + icon.height / 2 - first)).toBeLessThan(1);
    // A safe state: an info line, never a warning.
    expect(line.querySelector('bt-icon')?.getAttribute('name') ?? line.querySelector('bt-icon')?.getAttribute('ng-reflect-name')).not.toBe('triangle-alert');
    await expectNoAxeViolations(element);
  });

  it('names under an approval line the inputs its approver had written (D869)', async () => {
    const {element, step} = await render((host) => {
      const one = run();
      const first = one.steps[0];
      const approval = first.approvals![0];
      host.run.set({...one, steps: [{...first, approvals: [{...approval, approver_wrote: {count: 1, inputs: [{result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2n1', kind: 'finding', title: 'NL fees'}, version: 2}]}}]}, ...one.steps.slice(1)]});
      host.focus.set(1);
    });
    const wrote = step(1).querySelector('.approval-wrote') as HTMLElement;
    expect(visibleText(wrote)).toBe('Omar Haddad wrote 1 of its inputs: NL fees.');
    const approval = step(1).querySelector('.approval') as HTMLElement;
    expect(approval.compareDocumentPosition(wrote) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(element.querySelectorAll('.approval-wrote').length).toBe(1);
  });

  it('says nothing of a withdrawn version while the run’s version stands', async () => {
    const {element} = await render((host) => host.playbook.set({title: 'Market and desk research', version: 1, latest: 1, link: null}));
    expect(element.querySelector('.run-withdrawn')).toBeNull();
  });

  it('folds the closed steps before the open one into one row and opens the running step with who is on it', async () => {
    const {element, step} = await render();
    const fold = element.querySelector('.fold > details') as HTMLDetailsElement;
    expect(visibleText(fold.querySelector('summary') as HTMLElement)).toContain('Steps 1 to 5 · 3 done, 2 skipped');
    expect(fold.open).toBe(false);
    const six = step(6).querySelector('details') as HTMLDetailsElement;
    expect(six.open).toBe(true);
    expect(visibleText(six.querySelector('.waits') as HTMLElement)).toBe('Ben Okafor is on it with Claude Cowork, since 10:05.');
    expect(visibleText(six.querySelector('summary .fact') as HTMLElement)).toBe('Since 10:05');
    expect([...six.querySelectorAll('.needs li')].map((li) => visibleText(li as HTMLElement))).toEqual([
      'Extract findings with citations is closed'.replace(/^/, '5. '),
      'A passed fact check of every finding, by someone other than its author: 1 of 3',
    ]);
    expect([...six.querySelectorAll('.marks li')].map((li) => visibleText(li as HTMLElement))).toEqual(['Source changed DE fees', 'Source missing FR fees']);
    expect((step(7).querySelector('details') as HTMLDetailsElement).open).toBe(false);
    await expectNoAxeViolations(element);
  });

  it('keeps a step that closes during the visit in its place, and folds it on the next visit', async () => {
    const {fixture, element, step} = await render();
    const six = step(6);
    // A live update reads step 6 closed: step 7 is the first open step now.
    fixture.componentInstance.run.set(sixClosed());
    await fixture.whenStable();
    expect(step(6)).toBe(six);
    expect(element.querySelector('.fold')!.contains(six)).toBe(false);
    expect(visibleText(element.querySelector('.fold-label') as HTMLElement)).toBe('Steps 1 to 5 · 3 done, 2 skipped');
    const next = await render((host) => host.run.set(sixClosed()));
    expect(next.element.querySelector('.fold')!.contains(next.step(6))).toBe(true);
    expect(visibleText(next.element.querySelector('.fold-label') as HTMLElement)).toBe('Steps 1 to 6 · 4 done, 2 skipped');
  });

  it('keeps a step open that closes while the reader sees it open, and shows it closed on the next visit', async () => {
    const {fixture, step} = await render();
    const opened = (number: number, of = step) => (of(number).querySelector('details') as HTMLDetailsElement).open;
    expect(opened(6)).toBe(true);
    fixture.componentInstance.run.set(sixClosed());
    await fixture.whenStable();
    expect(opened(6)).toBe(true);
    const next = await render((host) => host.run.set(sixClosed()));
    expect(opened(6, next.step)).toBe(false);
  });

  it.each([
    {when: 'another run', change: (host: Host) => host.run.set({...sixClosed(), id: 'run_01jfb0q4z6x8n2m4k6h8g0f2b2'})},
    {when: 'a past moment', change: (host: Host) => (host.past.set(true), host.run.set(sixClosed()))},
  ])('folds and opens steps afresh for $when', async ({change}) => {
    const {fixture, element, step} = await render();
    change(fixture.componentInstance);
    await fixture.whenStable();
    expect(visibleText(element.querySelector('.fold-label') as HTMLElement)).toBe('Steps 1 to 6 · 4 done, 2 skipped');
    expect((step(6).querySelector('details') as HTMLDetailsElement).open).toBe(false);
  });

  it('says met and missing in words for screen readers, never by the icon alone', async () => {
    const {step} = await render();
    const needs = [...step(6).querySelectorAll('.needs li .vh')].map((one) => one.textContent?.trim());
    expect(needs).toEqual(['Met:', 'Missing:']);
  });

  it('underlines the folded row’s Show, so it reads as the link it is in both themes', async () => {
    const {element} = await render();
    const show = element.querySelector('.fold > details > summary .show') as HTMLElement;
    expect(visibleText(show)).toBe('Show');
    expect(getComputedStyle(show).textDecorationLine).toBe('underline');
    expect(getComputedStyle(show).textUnderlineOffset).toBe('3px');
  });

  it('never folds a step that needs attention: an unverified step stays in the list', async () => {
    const {element, step} = await render((host) => host.run.set(run({steps: run().steps.map((one) => (one.number === 3 ? {...one, state: 'unverified' as const} : one))})));
    expect(element.querySelector('.fold')?.contains(step(3))).toBe(false);
    expect(visibleText(element.querySelector('.fold > details > summary') as HTMLElement)).toContain('Steps 1 and 2 · 1 done, 1 skipped');
  });

  it('shows a skipped step’s reason quoted with its author on its row', async () => {
    const {step} = await render();
    expect(visibleText(step(4).querySelector('.fact') as HTMLElement)).toBe('“Every corpus entry was screened when it was added.” Ana Ruiz');
  });

  // AC-287 (in part: no test reads that the board's card offers no Approve button or that a member who may not approve
  // sees no link there): the Run view leads the approver to the request, as the work item's Done needs line does.
  it('tells the approver the step waits for their approval, with the view’s one amber button to their inbox', async () => {
    const {element, step} = await render((host) => {
      host.run.set(awaitingApproval());
      host.asks.set([leasAsk]);
    });
    const eight = step(8);
    expect(visibleText(eight.querySelector('.waits') as HTMLElement)).toBe('Waits for your approval.');
    const button = eight.querySelector<HTMLAnchorElement>('a.btn.primary')!;
    expect(visibleText(button)).toBe('Open it in your inbox');
    expect(button.getAttribute('href')).toBe('/inbox/inb_01jfb0q4z6x8n2m4k6h8g0ap08');
    expect(element.querySelectorAll('.btn.primary').length).toBe(1);
    expect(visibleText(element.querySelector('.now') as HTMLElement)).toBe('Now 8. Review and approve');
  });

  it('tells everyone else whose approval the step waits for, with no button', async () => {
    const {element, step} = await render((host) => {
      host.run.set(awaitingApproval());
      host.reader.set(ben.id);
    });
    expect(visibleText(step(8).querySelector('.waits') as HTMLElement)).toBe('Waits for Lea Park’s approval.');
    expect(element.querySelector('.btn.primary')).toBeNull();
  });

  it('shows no command and no amber button at a past moment, even to the person they are for', async () => {
    const {element} = await render((host) => {
      host.run.set(awaitingApproval());
      host.asks.set([leasAsk]);
      host.past.set(true);
    });
    expect(element.querySelector('.btn.primary')).toBeNull();
    const ready = await render((host) => {
      host.run.set(run({steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'done' as const, marks: []} : one))}));
      host.reader.set(ana.id);
      host.past.set(true);
    });
    expect(ready.element.querySelector('bt-command')).toBeNull();
  });

  it('offers the person a ready step is theirs the command to start it, and nobody else', async () => {
    const ready = run({steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'done' as const, marks: []} : one))});
    const mine = await render((host) => {
      host.run.set(ready);
      host.reader.set(ana.id);
    });
    expect(visibleText(mine.step(7).querySelector('.waits') as HTMLElement)).toBe('Ready for you. Ask your agent to start step 7, or run:');
    expect(mine.step(7).querySelector('bt-command code')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('baton step start stp_01jfb0q4z6x8n2m4k6h8g0s007');
    const theirs = await render((host) => host.run.set(ready));
    expect(visibleText(theirs.step(7).querySelector('.waits') as HTMLElement)).toBe('Ready for Ana Ruiz’s Claude Code agent to start.');
    expect(theirs.element.querySelector('bt-command')).toBeNull();
  });

  it('opens the step the address names, the fold that holds it, and moves focus to its row', async () => {
    const {element, step} = await render((host) => host.focus.set(3));
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect((element.querySelector('.fold > details') as HTMLDetailsElement).open).toBe(true);
    expect((step(3).querySelector('details') as HTMLDetailsElement).open).toBe(true);
    expect(document.activeElement).toBe(step(3).querySelector('summary'));
  });

  it('moves focus to the step’s row again when the address names the step anew, after it named none', async () => {
    const {fixture, step} = await render((host) => host.focus.set(6));
    const settle = async () => {
      await fixture.whenStable();
      await new Promise((resolve) => requestAnimationFrame(resolve));
    };
    await settle();
    const elsewhere = step(7).querySelector('summary') as HTMLElement;
    elsewhere.focus();
    fixture.componentInstance.focus.set(null);
    await settle();
    expect(document.activeElement).toBe(elsewhere);
    fixture.componentInstance.focus.set(6);
    await settle();
    expect(document.activeElement).toBe(step(6).querySelector('summary'));
  });

  it('offers Show the whole note only when three lines cut the last checkpoint’s note', async () => {
    const short = await render();
    expect(short.step(6).querySelector('.whole-note')).toBeNull();
    const long = 'Checked 3 findings: NL unchanged, the DE passage changed, the FR page is gone. Asked Ana to recheck DE and FR. '.repeat(6);
    const {fixture, step} = await render((host) =>
      host.run.set(run({steps: run().steps.map((one) => (one.number === 6 ? {...one, last_checkpoint: {...one.last_checkpoint!, note: {text: long, author: ben}}} : one))})),
    );
    await fixture.whenStable();
    const button = step(6).querySelector<HTMLButtonElement>('.whole-note')!;
    expect(visibleText(button)).toBe('Show the whole note');
    button.click();
    await fixture.whenStable();
    expect(step(6).querySelector('.note')?.classList.contains('whole')).toBe(true);
    expect(visibleText(step(6).querySelector('.whole-note') as HTMLElement)).toBe('Show less');
  });

  it('shows an ended run with its Ended chip, who ended it and why', async () => {
    const {element} = await render((host) =>
      host.run.set(run({state: 'ended', ended_at: '2027-01-05T10:20:00Z', ended_by: lea, end_reason: {text: 'The client paused the study until February.', author: lea}, progress: {...run().progress, running: []}})),
    );
    expect(visibleText(element.querySelector('.status-line bt-state-chip') as HTMLElement)).toBe('Ended');
    expect(element.querySelector('.status-line .now')).toBeNull();
    expect(visibleText(element.querySelector('.run-ended') as HTMLElement)).toBe('Ended on Jan 5 at 11:20 by Lea Park before its steps closed: “The client paused the study until February.”');
  });

  it('folds what an ended run left open under one closed row, each step with its state, its marks and that it was left open', async () => {
    const {element, step} = await render((host) => {
      host.run.set(run({state: 'ended', ended_by: ana, progress: {...run().progress, running: []}}));
    });
    const folds = [...element.querySelectorAll<HTMLDetailsElement>('.fold > details')];
    expect(folds.map((one) => visibleText(one.querySelector('.fold-label') as HTMLElement))).toEqual(['Steps 1 to 5 · 3 done, 2 skipped', 'Steps 6 to 8, left open']);
    expect(folds.map((one) => one.open)).toEqual([false, false]);
    expect(folds[1].contains(step(6))).toBe(true);
    expect([...element.querySelectorAll<HTMLDetailsElement>('.step > details')].filter((one) => one.open)).toEqual([]);
    const six = step(6).querySelector('summary') as HTMLElement;
    expect([...six.querySelectorAll('.state bt-state-chip')].map((chip) => visibleText(chip as HTMLElement))).toEqual(['Running', 'Source changed']);
    expect(visibleText(six.querySelector('.fact') as HTMLElement)).toBe('Left open when the run ended');
    expect(element.textContent).not.toContain('Closes as');
  });

  it('says where each outcome of the open step leads, one line each, as the step’s transitions say', async () => {
    const {step} = await render();
    const terms = [...step(6).querySelectorAll('.parts dt')];
    const closes = terms.find((term) => term.textContent?.trim() === 'Closes as')!.nextElementSibling as HTMLElement;
    expect([...closes.querySelectorAll('p')].map((line) => visibleText(line))).toEqual(['Done, then 7. Write the report', 'Changes requested, back to 5. Extract findings with citations']);
  });

  it('shows on a step’s row its state and at most one mark, then how many more', async () => {
    const {step} = await render();
    const state = step(6).querySelector('summary .state') as HTMLElement;
    expect([...state.querySelectorAll('bt-state-chip')].map((chip) => visibleText(chip as HTMLElement))).toEqual(['Running', 'Source changed']);
    expect(visibleText(state.querySelector('.more') as HTMLElement)).toBe('+1');
    expect(state.querySelector('.more')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('+1 more mark');
  });

  it('lists what the run produced, newest first, each with its kind, the step and who, and its trace', async () => {
    const {element} = await render((host) =>
      host.results.set([
        finding('res_01jfb0q4z6x8n2m4k6h8g0f2de', 'DE fees', {recorded_at: '2026-12-21T08:40:00Z', marks: [{mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}}]}),
        finding('res_01jfb0q4z6x8n2m4k6h8g0f2n1', 'NL fees', {recorded_at: '2026-12-21T08:42:00Z'}),
      ]),
    );
    expect(visibleText(element.querySelector('#run-produced-title') as HTMLElement)).toBe('What it produced · 2 findings so far');
    const rows = [...element.querySelectorAll('.produced .row-item')];
    expect(rows.map((row) => visibleText(row.querySelector('.name') as HTMLElement))).toEqual(['NL fees', 'DE fees']);
    expect(visibleText(rows[1].querySelector('.by') as HTMLElement)).toBe('step 5 · Ana Ruiz · Claude Code');
    expect(rows[1].querySelector('a')?.getAttribute('href')).toBe('/history?from=result:res_01jfb0q4z6x8n2m4k6h8g0f2de');
  });
});
