import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {beforeEach, describe, expect, it} from 'vitest';
import {userEvent} from 'vitest/browser';
import {ana, ben, expectNoAxeViolations, lea, run, visibleText} from '../../../testing';
import type {Run, Step} from '../api';
import {provideFixedClock} from '../time/clock';
import {RunView, type CarryBanner, type RunControlsState, type StepAct} from './run-view';

// The Run view's run controls (docs/design/run-view.md, Run controls; D1122, D1124): Start step n and the Move step n
// menu in the open step, for the step's assignee and the run's owner, and Carry into a session… on an orphaned run's
// banner. The view only asks: the console sends each call and says what came of it.

@Component({
  imports: [RunView],
  template: `<bt-run-view [run]="run()" [reader]="reader()" [asks]="[]" [results]="[]" [controls]="controls()" [carry]="carry()" (act)="acts.push($event)" (carryRun)="carried = carried + 1" />`,
})
class Host {
  readonly run = signal<Run>(run());
  readonly reader = signal<string | null>(lea.id);
  readonly controls = signal<RunControlsState | null>({});
  readonly carry = signal<CarryBanner | null>(null);
  readonly acts: StepAct[] = [];
  carried = 0;
}

const leaCode = {id: 'agt_lea_code', host_kind: 'claude_code', label: 'Claude Code'} as NonNullable<NonNullable<Step['assignee']>['agent']>;

/** AC-453's moment: step 6, Fact check, is Lea's with Claude Code and pending; step 5 is closed. */
const ready = (): Run =>
  run({
    progress: {done: 3, counted: 6, skipped: 2, running: [], active_minutes: 140},
    steps: run().steps.map((one) => (one.number === 6 ? {...one, state: 'pending' as const, needs: [], marks: [], last_checkpoint: null, started_at: null, assignee: {kind: 'agent' as const, member: lea, agent: leaCode, team: null}} : one)) as Run['steps'],
  });

async function render(setup?: (host: Host) => void) {
  const fixture = TestBed.createComponent(Host);
  setup?.(fixture.componentInstance);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const step = (number: number) => element.querySelector<HTMLElement>(`#step-${number}`)!;
  /** A control by its whole accessible text: "Start step 6, Fact check". */
  const button = (scope: HTMLElement, name: string) => [...scope.querySelectorAll<HTMLButtonElement>('button')].find((one) => (one.getAttribute('aria-label') ?? one.textContent!.replace(/\s+/g, ' ').trim()) === name) ?? null;
  return {fixture, element, step, button, host: fixture.componentInstance};
}

describe('RunView, run controls', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: [provideRouter([]), ...provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))]}));

  it('gives the step’s assignee Start step 6 as the view’s one amber button, with the command beside it, and asks to start it', async () => {
    const {step, button, host, element} = await render((one) => one.run.set(ready()));
    const six = step(6);
    expect(six.querySelector('details')!.open).toBe(true);
    expect(visibleText(six.querySelector('.waits') as HTMLElement)).toBe('Ready for you. Start it here, or ask your agent to start step 6.');
    const start = button(six, 'Start step 6, Fact check')!;
    expect(start.classList.contains('primary')).toBe(true);
    expect(element.querySelectorAll('.btn.primary')).toHaveLength(1);
    expect([...six.querySelectorAll('bt-command code')].map((code) => code.textContent!.trim())).toEqual(['baton step start stp_01jfb0q4z6x8n2m4k6h8g0s006']);
    start.click();
    expect(host.acts.map((one) => [one.step.number, one.act])).toEqual([[6, 'start']]);
    await expectNoAxeViolations(element);
  });

  it('gives the run’s owner a secondary Start under the line that names whose agent the step is ready for', async () => {
    const {step, button} = await render((one) => {
      one.run.set(ready());
      one.reader.set(ana.id);
    });
    expect(visibleText(step(6).querySelector('.waits') as HTMLElement)).toBe('Ready for Lea Park’s Claude Code agent to start.');
    expect(button(step(6), 'Start step 6, Fact check')!.classList.contains('primary')).toBe(false);
    expect(step(6).querySelector('bt-command')).toBeNull();
  });

  it('keeps the button in place while it sends, says it is slow after 10 seconds, and says a refusal in place', async () => {
    const id = 'stp_01jfb0q4z6x8n2m4k6h8g0s006';
    const {step, button, host, fixture} = await render((one) => {
      one.run.set(ready());
      one.controls.set({busy: {step: id, words: 'Starting step 6…', slow: true}});
    });
    const busy = button(step(6), 'Starting step 6…, Fact check')!;
    expect(busy.getAttribute('aria-disabled')).toBe('true');
    expect(visibleText(step(6).querySelector('.slow') as HTMLElement)).toBe('Still starting. baton answers slowly right now.');
    busy.click();
    expect(host.acts).toEqual([]);
    host.controls.set({refusal: {step: id, text: 'Step 6 cannot start yet: it needs 5. Extract findings with citations closed.'}});
    await fixture.whenStable();
    const alert = step(6).querySelector<HTMLElement>('[role="alert"]')!;
    expect(visibleText(alert)).toBe('Step 6 cannot start yet: it needs 5. Extract findings with citations closed.');
    expect(button(step(6), 'Start step 6, Fact check')!.getAttribute('aria-disabled')).toBeNull();
  });

  it('opens Move step 6 from the keyboard on its first move, lists only the moves its state allows, and asks for the one chosen', async () => {
    const {step, button, host, element} = await render((one) => one.reader.set(ben.id));
    const six = step(6);
    const trigger = button(six, 'Move step 6, Fact check')!;
    expect(trigger.getAttribute('aria-haspopup')).toBe('menu');
    const menu = six.querySelector<HTMLElement>('[popover]')!;
    expect([...menu.querySelectorAll('button')].map((one) => one.textContent!.trim())).toEqual(['Close step 6…', 'Block step 6…']);
    trigger.focus();
    await userEvent.keyboard('{ArrowDown}');
    await expect.poll(() => menu.matches(':popover-open')).toBe(true);
    await expect.poll(() => document.activeElement?.textContent?.trim()).toBe('Close step 6…');
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    // Arrow keys move within the menu and wrap from the last move to the first; End goes to the last.
    await userEvent.keyboard('{ArrowDown}');
    expect(document.activeElement?.textContent?.trim()).toBe('Block step 6…');
    await userEvent.keyboard('{ArrowDown}');
    expect(document.activeElement?.textContent?.trim()).toBe('Close step 6…');
    await userEvent.keyboard('{End}');
    (document.activeElement as HTMLButtonElement).click();
    expect(host.acts.map((one) => [one.step.number, one.act, one.trigger === trigger])).toEqual([[6, 'block', true]]);
    await expect.poll(() => menu.matches(':popover-open')).toBe(false);
    // Nobody else on the run gets a control: Lea neither owns the run nor has a step of it now.
    expect(element.querySelectorAll('#step-7 button, #step-8 button')).toHaveLength(0);
  });

  it('puts Carry into a session… on the orphaned run’s banner as the one amber button, and Start becomes secondary', async () => {
    const carry: CarryBanner = {
      lead: 'Nothing runs EU fee benchmarks: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05.',
      next: 'Carry it into a session of EU fee launch to go on.',
      command: 'baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1',
      primary: true,
    };
    const {element, step, button, host} = await render((one) => {
      one.run.set({...ready(), state: 'orphaned', owner: lea});
      one.carry.set(carry);
    });
    const banner = element.querySelector<HTMLElement>('.run-carry')!;
    expect(visibleText(banner)).toContain('Nothing runs EU fee benchmarks: its session, Claude Code on lea-mbp, ended on Dec 19 at 17:05. Carry it into a session of EU fee launch to go on.');
    expect([...banner.querySelectorAll('bt-command code')].map((code) => code.textContent!.trim())).toEqual(['baton run carry run_01jfb0q4z6x8n2m4k6h8g0f2b1']);
    const carryButton = button(banner, 'Carry into a session…')!;
    expect(carryButton.classList.contains('primary')).toBe(true);
    expect(button(step(6), 'Start step 6, Fact check')!.classList.contains('primary')).toBe(false);
    carryButton.click();
    expect(host.carried).toBe(1);
  });

  it('offers no control at all where the host offers none', async () => {
    const {element} = await render((one) => {
      one.run.set(ready());
      one.controls.set(null);
    });
    expect(element.querySelectorAll('button:not(bt-command button)')).toHaveLength(0);
    expect(visibleText(element.querySelector('#step-6 .waits') as HTMLElement)).toBe('Ready for you. Ask your agent to start step 6, or run:');
  });
});
