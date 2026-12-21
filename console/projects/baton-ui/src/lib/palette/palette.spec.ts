import {Component, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {Palette, type PaletteEntry} from './palette';

const opened: string[] = [];
const entry = (id: string, group: string, label: string, hint?: string): PaletteEntry => ({id, group, label, hint, icon: 'list-checks', run: () => opened.push(id)});

@Component({
  imports: [Palette],
  template: `<button id="opener" type="button" (click)="palette().open()">Search or jump to</button><bt-palette [entries]="entries" />`,
})
class Host {
  readonly palette = viewChild.required(Palette);
  readonly entries: PaletteEntry[] = [
    entry('board', 'Go to', 'Board'),
    entry('inbox', 'Go to', 'Inbox'),
    entry('report', 'Documents and data', 'EU fee report.docx · Pricing library'),
    entry('benchmarks', 'Work', 'EU fee benchmarks · research item, Ana Ruiz', 'RS-ii8vx2k4m9pq'),
    entry('handback', 'Actions', 'Hand back a claim'),
  ];
}

function key(target: Element, name: string, extra: KeyboardEventInit = {}): void {
  target.dispatchEvent(new KeyboardEvent('keydown', {key: name, bubbles: true, cancelable: true, ...extra}));
}

async function render() {
  opened.length = 0;
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const element = fixture.nativeElement as HTMLElement;
  const dialog = element.querySelector('dialog.palette') as HTMLDialogElement;
  const field = dialog.querySelector('input') as HTMLInputElement;
  const type = async (text: string) => {
    field.value = text;
    field.dispatchEvent(new Event('input'));
    await fixture.whenStable();
  };
  const options = () => [...dialog.querySelectorAll('[role=option]')].map((one) => one.querySelector('.trunc')!.textContent);
  return {fixture, element, dialog, field, type, options};
}

describe('Palette', () => {
  it('opens on Cmd or Ctrl and K with the field focused, as a combobox over grouped results', async () => {
    const {fixture, dialog, field, options} = await render();
    key(document.body, 'k', {ctrlKey: true});
    await fixture.whenStable();
    expect(dialog.open).toBe(true);
    expect(document.activeElement).toBe(field);
    expect(field.getAttribute('role')).toBe('combobox');
    expect([...dialog.querySelectorAll('.pal-group')].map((group) => group.textContent)).toEqual(['Go to', 'Work', 'Documents and data', 'Actions']);
    expect(options()[0]).toBe('Board');
    await expectNoAxeViolations(dialog);
    dialog.close();
  });

  it('opens on / but not while the reader types in a field', async () => {
    const {element, dialog} = await render();
    const input = document.createElement('input');
    element.append(input);
    input.focus();
    key(input, '/');
    expect(dialog.open).toBe(false);
    input.blur();
    key(document.body, '/');
    expect(dialog.open).toBe(true);
    dialog.close();
  });

  it('filters by what the reader types, the arrows move and Enter opens the chosen result', async () => {
    const {fixture, dialog, field, type, options} = await render();
    fixture.componentInstance.palette().open();
    await type('fee');
    expect(options()).toEqual(['EU fee benchmarks · research item, Ana Ruiz', 'EU fee report.docx · Pricing library']);
    key(field, 'ArrowDown');
    await fixture.whenStable();
    const active = dialog.querySelector('[aria-selected=true]')!;
    expect(field.getAttribute('aria-activedescendant')).toBe(active.id);
    expect(active.textContent).toContain('EU fee report.docx');
    key(field, 'Enter');
    expect(opened).toEqual(['report']);
    expect(dialog.open).toBe(false);
  });

  it('finds an item by its id and says when nothing matches', async () => {
    const {fixture, dialog, type, options} = await render();
    fixture.componentInstance.palette().open();
    await type('RS-ii8v');
    expect(options()).toEqual(['EU fee benchmarks · research item, Ana Ruiz']);
    await type('zzz');
    expect(dialog.querySelector('.pal-empty')?.textContent).toContain('Nothing matches “zzz”');
    dialog.close();
  });

  it('closes on Escape and gives focus back to what opened it', async () => {
    const {fixture, element, dialog} = await render();
    const opener = element.querySelector('#opener') as HTMLButtonElement;
    opener.focus();
    opener.click();
    await fixture.whenStable();
    expect(dialog.open).toBe(true);
    dialog.requestClose();
    await new Promise((resolve) => setTimeout(resolve));
    expect(dialog.open).toBe(false);
    expect(document.activeElement).toBe(opener);
  });
});
