import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {STATES, type StateGroup, type StateToken} from '../../brand/states';
import {StateChip} from './state-chip';
import {chipFor} from './state-map';

@Component({
  imports: [StateChip],
  template: `<bt-state-chip [group]="group()" [state]="state()" [label]="label()" />`,
})
class Host {
  readonly group = signal<StateGroup>('claims');
  readonly state = signal('exclusive');
  readonly label = signal<string | undefined>(undefined);
}

async function render(group: StateGroup, state: string, label?: string) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.group.set(group);
  fixture.componentInstance.state.set(state);
  fixture.componentInstance.label.set(label);
  await fixture.whenStable();
  const chip: HTMLElement = fixture.nativeElement.querySelector('.chip');
  return {fixture, chip};
}

describe('StateChip', () => {
  it('gives Seen, Observed and a requested data request icons of their own: Watch keeps the eye and the Inbox its tray (D854)', () => {
    const states: readonly StateToken[] = Object.values(STATES).flatMap((group) => Object.values(group) as StateToken[]);
    expect(states.filter((one) => one.icon === 'eye').map((one) => one.label)).toEqual([]);
    expect(states.filter((one) => one.icon === 'inbox').map((one) => one.label)).toEqual([]);
    expect(STATES.handoffs.acknowledged.icon).not.toBe(STATES.sources.observed.icon);
  });

  it('shows the state as a word with its icon and border, never by color alone', async () => {
    const {chip} = await render('handoffs', 'acknowledged');
    expect(chip.textContent?.trim()).toBe('Seen');
    expect(chip.querySelector('bt-icon svg')).not.toBeNull();
    const style = getComputedStyle(chip);
    expect(style.borderTopStyle).toBe('solid');
    expect(style.borderTopWidth).toBe('1px');
  });

  it('draws the border style the token names: dashed, dotted and a 3 px double', async () => {
    expect(getComputedStyle((await render('claims', 'intent')).chip).borderTopStyle).toBe('dashed');
    expect(getComputedStyle((await render('plans', 'superseded')).chip).borderTopStyle).toBe('dotted');
    const shared = getComputedStyle((await render('claims', 'shared')).chip);
    expect(shared.borderTopStyle).toBe('double');
    expect(shared.borderTopWidth).toBe('3px');
  });

  it('colors the chip with the state tokens of the theme', async () => {
    const {chip} = await render('claims', 'exclusive');
    // Light theme: --claim-exclusive-ink #855414 on --claim-exclusive-bg #fbedd8.
    expect(getComputedStyle(chip).color).toBe('rgb(133, 84, 20)');
    expect(getComputedStyle(chip).backgroundColor).toBe('rgb(251, 237, 216)');
  });

  it('strikes through an expired claim', async () => {
    const {chip} = await render('claims', 'expired');
    expect(getComputedStyle(chip.querySelector('.label')!).textDecorationLine).toBe('line-through');
  });

  it('shows a failed data request as Failed, in the red tone of every failed state', async () => {
    const state = chipFor('data-request', 'failed');
    expect(state).toEqual({group: 'dataRequests', state: 'failed'});
    const {chip} = await render(state!.group, state!.state);
    expect(chip.textContent?.trim()).toBe('Failed');
    expect(getComputedStyle(chip).borderTopStyle).toBe('solid');
    // Light theme: --data-request-failed-ink #a33325 on --data-request-failed-bg #fbe5e1, as a failed result.
    expect(getComputedStyle(chip).color).toBe('rgb(163, 51, 37)');
    expect(getComputedStyle(chip).backgroundColor).toBe('rgb(251, 229, 225)');
  });

  it('takes a label for a state that borrows a group hue', async () => {
    const {chip} = await render('items', 'done', 'Succeeded');
    expect(chip.textContent?.trim()).toBe('Succeeded');
  });

  it('passes the automated accessibility checks in both themes', async () => {
    const {fixture} = await render('results', 'passed');
    await expectNoAxeViolations(fixture.nativeElement);
    document.documentElement.dataset['theme'] = 'dark';
    try {
      await expectNoAxeViolations(fixture.nativeElement);
    } finally {
      delete document.documentElement.dataset['theme'];
    }
  });

  it('keeps a failed data request readable in both themes', async () => {
    const {fixture} = await render('dataRequests', 'failed');
    await expectNoAxeViolations(fixture.nativeElement);
    document.documentElement.dataset['theme'] = 'dark';
    try {
      // Dark theme: --data-request-failed-ink #f0938a on --data-request-failed-bg #33231f.
      const chip: HTMLElement = fixture.nativeElement.querySelector('.chip');
      expect(getComputedStyle(chip).color).toBe('rgb(240, 147, 138)');
      await expectNoAxeViolations(fixture.nativeElement);
    } finally {
      delete document.documentElement.dataset['theme'];
    }
  });
});
