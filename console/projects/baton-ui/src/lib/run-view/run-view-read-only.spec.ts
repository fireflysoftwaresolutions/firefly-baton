import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {beforeEach, describe, expect, it} from 'vitest';
import {ben, lea, run, visibleText} from '../../../testing';
import type {Run} from '../api';
import {provideFixedClock} from '../time/clock';
import {RunView, type RunPlaybook} from './run-view';

// The Run view shows a run and changes nothing (R16.13, D94; docs/design/run-view.md): each step with its state and
// who does it, what it needs, its last checkpoint; the commands to copy go to whoever may run them, and the view
// itself has no control that starts, closes, skips, resumes or reassigns a step.

@Component({
  imports: [RunView],
  template: `<bt-run-view [run]="run()" [reader]="reader()" [asks]="[]" [results]="[]" [playbook]="playbook" [past]="past()" [traceLink]="['/history']" />`,
})
class Host {
  readonly run = signal<Run>(run());
  readonly reader = signal<string | null>(lea.id);
  readonly past = signal(false);
  readonly playbook: RunPlaybook = {title: 'market research', version: 3, latest: 3, link: null};
}

/**
 * Run U-8 of market research, version 3, owned by Lea and in no plan: Fact check is unverified with a checkpoint at
 * 10:10 and the note "two findings left"; Write the report waits for it.
 */
const u8 = (): Run => {
  const base = run();
  return run({
    owner: lea,
    plan: null,
    playbook: 'baton:playbook/market-research@3',
    progress: {done: 3, counted: 6, skipped: 2, running: [], active_minutes: 140},
    headline: 'now 6. Fact check',
    steps: base.steps.map((one) =>
      one.number === 6
        ? {...one, state: 'unverified' as const, marks: [], needs: [], last_checkpoint: {id: 'scp_u8_fact', cause: 'session_ended' as const, note: {text: 'two findings left', author: ben}, results: [], claims: [], recorded_at: '2026-12-21T09:10:00Z'}}
        : one,
    ) as Run['steps'],
  });
};

async function render(reader: string, past = false) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.run.set(u8());
  fixture.componentInstance.reader.set(reader);
  fixture.componentInstance.past.set(past);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const step = (number: number) => element.querySelector<HTMLElement>(`#step-${number}`)!;
  const commands = () => [...element.querySelectorAll('bt-command code')].map((code) => code.textContent?.replace(/\s+/g, ' ').trim());
  /** The view's controls a reader can use, by name; the copy buttons of the commands apart. */
  const controls = () => [...element.querySelectorAll('button, a')].filter((one) => !one.closest('bt-command')).map((one) => visibleText(one as HTMLElement));
  return {element, step, commands, controls};
}

describe('RunView, read-only', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: [provideRouter([]), ...provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))]}));

  it('shows the run’s playbook version, each step’s state and assignee, what a step needs and the last checkpoint, with the commands to copy and no step control (AC-264)', async () => {
    const owner = await render(lea.id);
    expect(visibleText(owner.element.querySelector('.run-facts') as HTMLElement)).toContain('Follows market research, version 3');
    const six = visibleText(owner.step(6));
    expect(six).toContain('6 Fact check Unverified Ben Okafor · Claude Cowork (review)');
    expect(six).toContain('Last saved 10:10 · Ben Okafor wrote: “two findings left”');
    const seven = owner.step(7);
    expect(seven.querySelector('summary')!.textContent!.replace(/\s+/g, ' ')).toContain('Write the report, Pending, Ana Ruiz · Claude Code (writing), Starts when 6 closes');
    // Its entry criterion, marked missing in words.
    expect([...seven.querySelectorAll('.needs li')].map((li) => [li.classList.contains('met'), li.textContent!.replace(/\s+/g, ' ').trim()])).toEqual([[false, 'Missing: 6. Fact check is not closed yet']]);
    // The owner copies the command that reassigns the unverified step; the step's person copies the one that resumes it.
    expect(owner.commands()).toEqual(['baton step reassign stp_01jfb0q4z6x8n2m4k6h8g0s006 --to <member or agent> --reason "…"']);
    const person = await render(ben.id);
    expect(person.commands()).toEqual(['baton step resume stp_01jfb0q4z6x8n2m4k6h8g0s006']);
    const other = await render('mbr_cara');
    expect(other.commands()).toEqual([]);
    // No reader gets a control that starts, closes, skips, resumes or reassigns a step: the view acts on nothing.
    expect([owner, person, other].map((view) => view.controls())).toEqual([[], [], []]);
  });

  it('shows the run as it was at a past moment, with no command to copy until the reader is back to now (AC-265 (in part: the journal position))', async () => {
    // As of 10:05, Fact check was running: the past answer's state, and nobody copies a command for it then.
    const running = (): Run => ({...u8(), steps: u8().steps.map((one) => (one.number === 6 ? {...one, state: 'running' as const, last_checkpoint: null, started_at: '2026-12-21T09:05:00Z'} : one)) as Run['steps']});
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.run.set(running());
    fixture.componentInstance.reader.set(lea.id);
    fixture.componentInstance.past.set(true);
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    expect(visibleText(element.querySelector<HTMLElement>('#step-6')!)).toContain('6 Fact check Running Ben Okafor · Claude Cowork (review)');
    // Back to now, the unverified step offers its owner the command again.
    fixture.componentInstance.run.set(u8());
    await fixture.whenStable();
    expect(element.querySelector('bt-command')).toBeNull();
    fixture.componentInstance.reader.set(ben.id);
    await fixture.whenStable();
    expect(element.querySelector('bt-command')).toBeNull();
    fixture.componentInstance.reader.set(lea.id);
    fixture.componentInstance.past.set(false);
    await fixture.whenStable();
    expect([...element.querySelectorAll('bt-command code')].map((code) => code.textContent?.replace(/\s+/g, ' ').trim())).toEqual(['baton step reassign stp_01jfb0q4z6x8n2m4k6h8g0s006 --to <member or agent> --reason "…"']);
  });
});
