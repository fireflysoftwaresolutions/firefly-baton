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

/**
 * Buttons whose label turns into the working label: one shorter (Archive the project, Archiving…), one longer that
 * names its working label (Approve, Approving…), and a full-width one in a column that a phone makes narrower.
 * Each row sizes itself to its content, as a page header's actions do, so a percentage of it follows the label.
 */
@Component({
  imports: [BusyButton],
  template: `
    <div style="display: inline-flex"><button type="button" class="btn archive" [btBusy]="busy()">{{ busy() ? 'Archiving…' : 'Archive the project' }}</button></div>
    <div style="display: inline-flex"><button type="button" class="btn approve" [btBusy]="busy()" btWorking="Approving…">{{ busy() ? 'Approving…' : 'Approve' }}</button></div>
    <div [style.inline-size.px]="column()"><button type="button" class="btn ask" style="inline-size: 100%" [btBusy]="busy()" btWorking="Asking…">{{ busy() ? 'Asking…' : 'Ask' }}</button></div>
    <div class="row" style="display: flex; inline-size: 160px"><button type="button" class="cut" [btBusy]="busy()">{{ busy() ? 'Opening ' + organization + '…' : organization }}</button></div>
  `,
  // A list row's link, as the organization chooser's: its row gives it a width, and a longer name is cut.
  styles: '.cut { min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }',
})
class Labels {
  readonly busy = signal(false);
  readonly column = signal(320);
  readonly organization = 'Fundación Europea para la Investigación de Mercados Financieros';
}

describe('BusyButton width', () => {
  async function renderLabels() {
    const fixture = TestBed.createComponent(Labels);
    document.body.append(fixture.nativeElement);
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    const width = (selector: string) => element.querySelector<HTMLButtonElement>(selector)!.getBoundingClientRect().width;
    // A second pass lets the button measure its labels after the first render and the page apply what it found.
    const settle = async () => {
      await fixture.whenStable();
      await new Promise(requestAnimationFrame);
      await fixture.whenStable();
    };
    await settle();
    return {page: fixture.componentInstance, width, settle};
  }

  it('keeps its width while it works, whether its working label is shorter or longer', async () => {
    const {page, width, settle} = await renderLabels();
    const idle = [width('.archive'), width('.approve')];
    page.busy.set(true);
    await settle();
    const working = [width('.archive'), width('.approve')];
    page.busy.set(false);
    await settle();
    const again = [width('.archive'), width('.approve')];
    // Moved: at least half a pixel off its width before the press; text measures to a few hundredths of a pixel.
    const moved = (widths: number[]) => widths.map((one, index) => Math.abs(one - idle[index]) >= 0.5);
    expect({working: moved(working), again: moved(again)}).toEqual({working: [false, false], again: [false, false]});
  });

  it('keeps a label that its row cuts at the width the row gives it while it works', async () => {
    const {page, width, settle} = await renderLabels();
    const idle = width('.cut');
    page.busy.set(true);
    await settle();
    expect([idle, width('.cut')]).toEqual([160, 160]);
  });

  it('fills its column while it works after a phone makes the column narrower', async () => {
    const {page, width, settle} = await renderLabels();
    page.column.set(160);
    await settle();
    page.busy.set(true);
    await settle();
    expect(width('.ask')).toBe(160);
  });
});
