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
});
