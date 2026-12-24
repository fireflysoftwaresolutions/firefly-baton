import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {ana, ben, claim, expectNoAxeViolations, holder, lea, spokenText, visibleText} from '../../../testing';
import type {Claim} from '../api';
import {provideFixedClock} from '../time/clock';
import {ClaimBar} from './claim-bar';

@Component({
  imports: [ClaimBar],
  template: `<bt-claim-bar [claim]="claim()" [showHolder]="showHolder()" [holders]="holders()" [holderNames]="holderNames()" [handoff]="handoff()" (open)="opened.set($event.id)" />`,
})
class Host {
  readonly handoff = signal<{to: string; until: string} | null>(null);
  readonly claim = signal<Claim>(claim());
  readonly showHolder = signal(false);
  readonly holders = signal<number | undefined>(undefined);
  readonly holderNames = signal<readonly string[] | undefined>(undefined);
  readonly opened = signal<string | null>(null);
}

async function render(value: Claim, options: {showHolder?: boolean; holders?: number; holderNames?: readonly string[]; handoff?: {to: string; until: string}} = {}) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.claim.set(value);
  fixture.componentInstance.handoff.set(options.handoff ?? null);
  fixture.componentInstance.showHolder.set(options.showHolder ?? false);
  fixture.componentInstance.holders.set(options.holders);
  fixture.componentInstance.holderNames.set(options.holderNames);
  await fixture.whenStable();
  const button: HTMLButtonElement = fixture.nativeElement.querySelector('button');
  const text = (selector: string) => visibleText(fixture.nativeElement.querySelector(selector));
  return {fixture, button, text};
}

describe('ClaimBar', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('shows the pattern on the baton and the mode, lease and queue after it', async () => {
    const {text} = await render(claim());
    expect(text('.baton')).toBe('src/api/**');
    expect(text('.meta')).toBe('Exclusive · until 10:52 (in 10 min) · 1 waiting');
  });

  it('names a question in plain words in the body face, and keeps the code face for a git path (D266)', async () => {
    const question = await render(claim({resource: {kind: 'named', branches: '**', named: 'question:eu-fees-de'}}));
    expect(question.text('.baton')).toBe('Question: eu-fees-de');
    const plain = getComputedStyle(question.fixture.nativeElement.querySelector('.baton')).fontFamily;
    // The words after the pill are in the body face; a question's pill matches them, a path's does not.
    const body = getComputedStyle(question.fixture.nativeElement.querySelector('.meta')).fontFamily;
    const path = await render(claim());
    const code = getComputedStyle(path.fixture.nativeElement.querySelector('.baton')).fontFamily;
    expect(plain).toBe(body);
    expect(code).not.toBe(plain);
  });

  it('sets the pill in the scale’s sizes: a key in the code style, words in the label style, on the spacing scale', async () => {
    const path = await render(claim());
    const key = getComputedStyle(path.fixture.nativeElement.querySelector('.baton'));
    // DESIGN.md's five sizes: a key is code (13 px), words are a label (12 px); gap and padding are --space-* steps.
    expect([key.fontSize, key.columnGap, key.padding]).toEqual(['13px', '8px', '0px 12px 0px 8px']);
    const question = await render(claim({resource: {kind: 'named', branches: '**', named: 'question:eu-fees-de'}}));
    expect(getComputedStyle(question.fixture.nativeElement.querySelector('.baton')).fontSize).toBe('12px');
  });

  it('reads the whole line to screen readers with the holder, keeping the visible words in the name', async () => {
    const {button} = await render(claim());
    expect(spokenText(button)).toBe('src/api/**, held by Ana Ruiz, Exclusive, until 10:52 (in 10 min), 1 waiting');
  });

  it('adds the holder first name when the row is not already the holder', async () => {
    const {text} = await render(claim({mode: 'intent', queue_length: 0, holder: holder(ben)}), {showHolder: true});
    expect(text('.meta')).toBe('Intent · Ben · until 10:52 (in 10 min)');
  });

  it('counts shared holders', async () => {
    const {text} = await render(claim({mode: 'shared', queue_length: 0}), {holders: 3});
    expect(text('.meta')).toBe('Shared · 3 holders · until 10:52 (in 10 min)');
    const named = await render(claim({mode: 'shared', queue_length: 0}), {holders: 2, holderNames: ['Ben', 'Lea']});
    expect(named.text('.meta')).toBe('Shared · Ben, Lea · until 10:52 (in 10 min)');
  });

  it('shows a waiting request with its place in the queue and since when', async () => {
    const waiting = claim({state: 'waiting', queue_position: 1, granted_at: null, lease_end: null, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    const {text, button} = await render({...waiting, wait_until: null}, {});
    expect(text('.meta')).toMatch(/^Waiting · 1st/);
    expect(spokenText(button)).toBe('src/api/users.py, Ben Okafor’s request, Waiting, 1st');
  });

  it('warns when less than 2 minutes of the lease are left', async () => {
    const {fixture, text} = await render(claim({lease_end: {at: '2026-12-21T09:43:00Z', seconds_remaining: 60}}));
    expect(text('.meta')).toBe('Exclusive · lapses in 1 min · 1 waiting');
    expect(fixture.nativeElement.querySelector('.soon bt-icon')).not.toBeNull();
  });

  it('follows a pending handoff instead of the holder’s lease', async () => {
    const carried = claim({carried_by: 'hof_refunds'});
    const {text, button} = await render(carried, {handoff: {to: 'Lea Park', until: '2026-12-22T01:00:00Z'}});
    expect(text('.meta')).toBe('Exclusive · in a handoff to Lea Park until Dec 22, 02:00 · 1 waiting');
    expect(spokenText(button)).toBe('src/api/**, held by Ana Ruiz, Exclusive, in a handoff to Lea Park until Dec 22, 02:00, 1 waiting');
  });

  it('draws a parked claim as reserved for the person it waits for', async () => {
    const parked = claim({lease_class: 'parked', fencing_token: null, holder: holder(lea, {session: null}), hold_until: {at: '2026-12-21T17:42:00Z', seconds_remaining: 28_800}});
    const {fixture, text, button} = await render(parked);
    expect(text('.meta')).toBe('Parked for Lea Park · until 18:42 · 1 waiting');
    expect(spokenText(button)).toBe('src/api/**, parked for Lea Park, Parked for Lea Park, until 18:42, 1 waiting');
    const baton = fixture.nativeElement.querySelector('.baton') as HTMLElement;
    expect(getComputedStyle(baton).borderTopStyle).toBe('dashed');
    expect(getComputedStyle(baton).backgroundColor).toBe('rgba(0, 0, 0, 0)');
  });

  it('emits the claim when pressed', async () => {
    const {fixture, button} = await render(claim());
    button.click();
    expect(fixture.componentInstance.opened()).toBe('clm_1');
  });

  it('draws the exclusive baton in amber with its gold edge, intent dashed and unfilled', async () => {
    const exclusive = (await render(claim())).fixture.nativeElement.querySelector('.baton') as HTMLElement;
    expect(getComputedStyle(exclusive).backgroundColor).toBe('rgb(255, 179, 74)');
    expect(getComputedStyle(exclusive).borderTopColor).toBe('rgb(157, 103, 31)');
    const intent = (await render(claim({mode: 'intent'}))).fixture.nativeElement.querySelector('.baton') as HTMLElement;
    expect(getComputedStyle(intent).borderTopStyle).toBe('dashed');
    expect(getComputedStyle(intent).backgroundColor).toBe('rgba(0, 0, 0, 0)');
  });

  // AC-75 (in part: keyboard, People, In use): the claim bar passes the automated accessibility scan
  it('passes the automated accessibility checks', async () => {
    const {fixture} = await render(claim({holder: holder(ana)}));
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('wraps its text under the pill in a narrow column instead of running past it', async () => {
    const {fixture, button} = await render(claim({}), {showHolder: true, handoff: {to: 'you', until: '2026-12-22T01:00:00Z'}});
    const host: HTMLElement = fixture.nativeElement;
    host.style.display = 'block';
    host.style.width = '220px';
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const edge = host.getBoundingClientRect().right + 0.5;
    for (const part of button.querySelectorAll('.baton, .meta')) expect(part.getBoundingClientRect().right).toBeLessThanOrEqual(edge);
  });

  it('wraps its state line under the key on the spacing scale’s first step, 4 px', async () => {
    const {fixture} = await render(claim(), {handoff: {to: 'you', until: 'Dec 22, 02:00'}});
    // The handoff sheet's width on a phone, where the state line goes under the key.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:342px';
    const key = (fixture.nativeElement as HTMLElement).querySelector('.baton')!.getBoundingClientRect();
    const state = (fixture.nativeElement as HTMLElement).querySelector('.meta')!.getBoundingClientRect();
    expect(state.top).toBeGreaterThan(key.top);
    expect(state.top - key.bottom).toBeCloseTo(4, 1);
  });
});
