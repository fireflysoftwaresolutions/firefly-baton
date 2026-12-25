import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {BusyButton} from './busy-button';

/** A page in small: a button that saves, and a form whose button sends it; both work while `busy` is true. */
@Component({
  imports: [BusyButton],
  template: `
    <button type="button" class="btn primary save" [btBusy]="busy()" (click)="save()">{{ busy() ? 'Saving…' : 'Save changes' }}</button>
    <form (submit)="$event.preventDefault(); sent.set(sent() + 1)">
      <label>Why <input class="why" /></label>
      <button type="submit" class="btn send" [btBusy]="busy()">Send the request</button>
    </form>
  `,
})
class Page {
  readonly busy = signal(false);
  readonly saves = signal(0);
  readonly sent = signal(0);

  save(): void {
    this.saves.update((count) => count + 1);
    this.busy.set(true);
  }
}

async function render() {
  const fixture = TestBed.createComponent(Page);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const page = fixture.componentInstance;
  const find = <T extends HTMLElement>(selector: string) => element.querySelector<T>(selector)!;
  /** Lets the page render what changed. */
  const settle = () => fixture.whenStable();
  return {page, find, settle};
}

/**
 * A press of the pointer on the button, down then up: a raw mouse press. A one-step click waits for the button to be
 * enabled first, and the test tool counts aria-disabled as not enabled.
 */
async function press(button: HTMLElement): Promise<void> {
  await userEvent.pointer({target: button, keys: '[MouseLeft>]'});
  await userEvent.pointer({keys: '[/MouseLeft]'});
}

describe('BusyButton', () => {
  it('keeps keyboard focus on the button while it works and after the request fails', async () => {
    const {page, find, settle} = await render();
    const save = find<HTMLButtonElement>('.save');
    save.focus();
    await userEvent.keyboard('{Enter}');
    await settle();
    expect(page.saves()).toBe(1);
    expect([document.activeElement === save, save.disabled, save.getAttribute('aria-disabled'), save.getAttribute('aria-busy')]).toEqual([true, false, 'true', 'true']);
    // The request failed: the page is ready for another try, and the person is still on the button.
    page.busy.set(false);
    await settle();
    expect([document.activeElement === save, save.getAttribute('aria-disabled'), save.getAttribute('aria-busy')]).toEqual([true, null, null]);
  });

  it('sends nothing when pressed while it works, by Enter, Space or the pointer, and works again after', async () => {
    const {page, find, settle} = await render();
    page.busy.set(true);
    await settle();
    const save = find<HTMLButtonElement>('.save');
    save.focus();
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard(' ');
    await press(save);
    await settle();
    expect(page.saves()).toBe(0);
    page.busy.set(false);
    await settle();
    await press(save);
    expect(page.saves()).toBe(1);
  });

  it('submits nothing while it works, from its own press or by Enter in a field of its form', async () => {
    const {page, find, settle} = await render();
    page.busy.set(true);
    await settle();
    find<HTMLInputElement>('.why').focus();
    await userEvent.keyboard('{Enter}');
    await press(find('.send'));
    await settle();
    expect(page.sent()).toBe(0);
    page.busy.set(false);
    await settle();
    find<HTMLInputElement>('.why').focus();
    await userEvent.keyboard('{Enter}');
    expect(page.sent()).toBe(1);
  });
});
