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
  template: `<ul><li><bt-inbox-item [item]="item()" href="/inbox/inb_1" [current]="current()" who="Ana Ruiz" [due]="due()" dueWord="expires" [label]="label()" /></li></ul>`,
})
class Host {
  readonly item = signal(handoff);
  readonly current = signal(false);
  readonly due = signal<string | null>('2026-12-22T01:00:00Z');
  readonly label = signal<string | null>(null);
}

describe('InboxItem', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('is a link with the kind, who, when it expires and the summary', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('a');
    expect(link.getAttribute('href')).toBe('/inbox/inb_1');
    expect(visibleText(link)).toBe('Handoff · Ana Ruiz expires Dec 22, 02:00 Refunds API, 2 claims, 1 run');
    expect(spokenText(link)).toContain('expires Dec 22, 02:00, Refunds API');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('marks the open item as current and falls back to when it came', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.current.set(true);
    fixture.componentInstance.due.set(null);
    await fixture.whenStable();
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('a');
    expect(link.getAttribute('aria-current')).toBe('true');
    expect(visibleText(link.querySelector('.when'))).toBe('10:10');
  });

  it('names the kind as the screen read it, when it gives a label', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.label.set('Handoff request');
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.kind'))).toBe('Handoff request · Ana Ruiz');
  });
});
