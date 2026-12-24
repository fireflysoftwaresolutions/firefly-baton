import {Component, inject, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page, userEvent} from 'vitest/browser';
import {expectNoAxeViolations} from '../../../testing';
import {Sheet} from './sheet';
import {SheetHost} from './sheet-host';

@Component({
  imports: [Sheet],
  template: `
    <button type="button" id="row" (click)="open.set(true)">Claude Code on ana-mbp</button>
    <bt-sheet [open]="open()" (closed)="open.set(false); closes = closes + 1">
      <span sheet-title>Claude Code on ana-mbp</span>
      <p>Ana Ruiz · Claude Code on ana-mbp</p>
    </bt-sheet>
  `,
})
class Host {
  readonly open = signal(false);
  readonly host = inject(SheetHost);
  closes = 0;
}

@Component({
  imports: [Sheet],
  template: `
    <bt-sheet [open]="true">
      <span sheet-title>Connect Claude in your chats</span>
      @for (step of steps; track step) {
        <p>{{ step }}</p>
        <button type="button" class="btn">Copy step {{ step }}</button>
      }
      <button type="button" sheet-actions class="btn">Done</button>
    </bt-sheet>
  `,
})
class LongSheet {
  readonly steps = Array.from({length: 14}, (_, index) => index + 1);
}

async function openSheet() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const row: HTMLButtonElement = fixture.nativeElement.querySelector('#row');
  row.focus();
  row.click();
  await fixture.whenStable();
  const dialog: HTMLDialogElement = fixture.nativeElement.querySelector('dialog');
  return {fixture, dialog, row};
}

describe('Sheet', () => {
  afterEach(async () => page.viewport(1440, 900));

  it('opens beside the content on wide screens, non-modal, focused on its heading', async () => {
    const {fixture, dialog} = await openSheet();
    expect(dialog.open).toBe(true);
    expect(dialog.matches(':modal')).toBe(false);
    expect(fixture.componentInstance.host.besideContent()).toBe(true);
    expect(document.activeElement).toBe(dialog.querySelector('h2'));
    expect(dialog.getBoundingClientRect().width).toBe(440);
    await expectNoAxeViolations(dialog);
  });

  it('closes with Esc and gives focus back to the row that opened it', async () => {
    const {fixture, dialog, row} = await openSheet();
    await userEvent.keyboard('{Escape}');
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
    expect(fixture.componentInstance.closes).toBe(1);
    expect(fixture.componentInstance.host.besideContent()).toBe(false);
    expect(document.activeElement).toBe(row);
  });

  it('opens as a modal over the page on narrow screens', async () => {
    await page.viewport(900, 800);
    const {fixture, dialog} = await openSheet();
    expect(dialog.matches(':modal')).toBe(true);
    expect(fixture.componentInstance.host.besideContent()).toBe(false);
    (dialog.querySelector('button[aria-label=Close]') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
    expect(fixture.componentInstance.closes).toBe(1);
  });

  it('is closed from anywhere by the host, as the page-wide Esc does', async () => {
    const {fixture, dialog} = await openSheet();
    expect(fixture.componentInstance.host.closeTop()).toBe(true);
    await fixture.whenStable();
    expect(dialog.open).toBe(false);
    expect(fixture.componentInstance.host.closeTop()).toBe(false);
  });

  for (const [width, height] of [[1440, 900], [390, 844]] as const) {
    it(`scrolls the control Tab reaches clear of the sheet's footer at ${width} px (WCAG 2.4.11)`, async () => {
      await page.viewport(width, height);
      const fixture = TestBed.createComponent(LongSheet);
      await fixture.whenStable();
      const dialog: HTMLDialogElement = fixture.nativeElement.querySelector('dialog');
      const last = [...dialog.querySelectorAll<HTMLButtonElement>('.sheet-body button')].at(-1)!;
      const before = [...dialog.querySelectorAll<HTMLButtonElement>('.sheet-body button')].at(-2)!;
      // The sheet scrolled so that the last control sits under the footer, inside the scroll area: the browser counts it
      // as in view and scrolls nothing unless the sheet keeps the footer's height clear for focus.
      const foot = () => dialog.querySelector('.sheet-foot:not(.off)')!.getBoundingClientRect();
      dialog.scrollTop += last.getBoundingClientRect().bottom - (foot().bottom - 8);
      before.focus({preventScroll: true});
      expect(before.getBoundingClientRect().bottom).toBeLessThanOrEqual(foot().top);
      // Tab from the one before it, as a keyboard reader goes down the sheet.
      await userEvent.tab();
      expect(document.activeElement).toBe(last);
      expect(last.getBoundingClientRect().bottom).toBeLessThanOrEqual(foot().top);
    });
  }
});
