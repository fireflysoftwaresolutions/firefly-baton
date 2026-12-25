import {Component, computed, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {SaveBar} from './save-bar';

/** A settings page in small: a search outside the page's region, then a choice and two fields, and the save bar. */
@Component({
  imports: [SaveBar],
  template: `
    <input class="search" aria-label="Search" />
    <section>
      <fieldset>
        <legend>When two agents want the same part</legend>
        <label><input type="radio" name="when" value="warn" [checked]="when() === 'warn'" (change)="when.set('warn')" />Warn</label>
        <label><input type="radio" name="when" value="stop" [checked]="when() === 'stop'" (change)="when.set('stop')" />Stop</label>
      </fieldset>
      <label>Lease <input class="lease" [value]="lease()" (input)="lease.set($any($event.target).value)" /></label>
      <label>Wait <input class="wait" [value]="wait()" (input)="wait.set($any($event.target).value)" /></label>
      @if (changed()) {
        <div class="savebar" btSaveBar role="region" aria-label="Unsaved changes">
          <button type="button" class="discard" (click)="discard()">Discard</button>
        </div>
      }
    </section>
  `,
})
class Page {
  readonly when = signal('warn');
  readonly lease = signal('10');
  readonly wait = signal('30');
  readonly changed = computed(() => this.when() !== 'warn' || this.lease() !== '10' || this.wait() !== '30');

  discard(): void {
    this.when.set('warn');
    this.lease.set('10');
    this.wait.set('30');
  }
}

async function render() {
  const fixture = TestBed.createComponent(Page);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const control = (selector: string) => element.querySelector<HTMLInputElement>(selector)!;
  /** Discard, by keyboard, as a person who tabbed to the bar presses it. */
  const discard = async () => {
    control('.savebar .discard').focus();
    await userEvent.keyboard('{Enter}');
    await fixture.whenStable();
  };
  return {fixture, element, control, discard};
}

describe('SaveBar', () => {
  it('puts focus on the first control changed while it showed, in the page’s order, when it leaves with focus in it', async () => {
    const {fixture, control, discard} = await render();
    await userEvent.type(control('.wait'), '5');
    await fixture.whenStable();
    await userEvent.type(control('.lease'), '5');
    await fixture.whenStable();
    await discard();
    expect(control('.savebar')).toBeNull();
    expect(document.activeElement).toBe(control('.lease'));
  });

  it('puts focus on a choice’s checked radio, not on the one the change left unchecked', async () => {
    const {fixture, control, discard} = await render();
    control('input[value="warn"]').focus();
    await userEvent.keyboard('{ArrowDown}');
    await fixture.whenStable();
    expect(control('.savebar')).not.toBeNull();
    await discard();
    expect(document.activeElement).toBe(control('input[value="warn"]'));
  });

  it('never moves focus to a control outside the region the bar sits in', async () => {
    const {fixture, control, discard} = await render();
    await userEvent.type(control('.wait'), '5');
    await fixture.whenStable();
    await userEvent.type(control('.search'), 'fees');
    await fixture.whenStable();
    await discard();
    expect(document.activeElement).toBe(control('.wait'));
  });

  it('leaves focus where it is when the bar leaves while focus is elsewhere', async () => {
    const {fixture, control} = await render();
    await userEvent.type(control('.wait'), '5');
    await fixture.whenStable();
    control('.search').focus();
    fixture.componentInstance.discard();
    await fixture.whenStable();
    expect(control('.savebar')).toBeNull();
    expect(document.activeElement).toBe(control('.search'));
  });
});
