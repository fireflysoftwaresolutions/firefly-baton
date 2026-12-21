import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, spokenText, visibleText} from '../../../testing';
import type {InboxItem as InboxItemRecord} from '../api';
import {provideFixedClock} from '../time/clock';
import {InboxItemRow} from './inbox-item';

const handoff: InboxItemRecord = {
  id: 'inb_1',
  kind: 'handoff',
  ref: 'hof_1',
  project: {id: 'prj_payments', key: 'acme/payments'},
  summary: 'Refunds API, 2 claims, 1 run',
  created_at: '2026-12-21T09:10:00Z',
  actions: ['open', 'accept', 'decline'],
};

@Component({
  imports: [InboxItemRow],
  template: `<div class="row-list lined inbox-list"><bt-inbox-item [item]="item()" href="/inbox/inb_1" [current]="current()" who="Ana Ruiz" [due]="due()" dueWord="expires" [label]="label()" /></div>`,
})
class Host {
  readonly item = signal(handoff);
  readonly current = signal(false);
  readonly due = signal<string | null>('2026-12-22T01:00:00Z');
  readonly label = signal<string | null>(null);
}

describe('InboxItem', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('is one row of the list: the ask as its link, who sent it and when it ends, on the list’s columns', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const row: HTMLElement = fixture.nativeElement.querySelector('bt-inbox-item');
    const link: HTMLAnchorElement = row.querySelector('a.row-link')!;
    expect(link.getAttribute('href')).toBe('/inbox/inb_1');
    expect(visibleText(link)).toBe('Refunds API, 2 claims, 1 run');
    expect(spokenText(link)).toBe('Handoff: Refunds API, 2 claims, 1 run');
    expect([...row.querySelectorAll('.cell')].map((cell) => visibleText(cell))).toEqual(['Refunds API, 2 claims, 1 run', 'Ana Ruiz, Handoff', 'expires Dec 22, 02:00']);
    expect(row.querySelector('.kind-tile')?.classList).toContain('asks');
    const box = row.getBoundingClientRect();
    expect(document.elementFromPoint(box.right - 4, box.top + box.height / 2)).toBe(link);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('marks the open item as current and falls back to when it came', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.current.set(true);
    fixture.componentInstance.due.set(null);
    await fixture.whenStable();
    const row: HTMLElement = fixture.nativeElement.querySelector('bt-inbox-item');
    expect(row.querySelector('a')?.getAttribute('aria-current')).toBe('true');
    expect(row.classList).toContain('is-selected');
    expect(visibleText(row.querySelector('.cell.end'))).toBe('10:10');
  });

  it('names the kind as the screen read it, when it gives a label', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.label.set('Handoff request');
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Handoff request');
  });
});
