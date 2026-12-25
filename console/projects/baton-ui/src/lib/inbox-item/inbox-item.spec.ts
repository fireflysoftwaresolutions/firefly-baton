import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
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
  template: `<div class="row-list lined inbox-list"><bt-inbox-item [item]="item()" href="/inbox/inb_1" [current]="current()" [who]="who()" [due]="due()" dueWord="expires" [label]="label()" [project]="project()" [line]="line()" /></div>`,
})
class Host {
  readonly item = signal(handoff);
  readonly who = signal('Ana Ruiz');
  readonly current = signal(false);
  readonly due = signal<string | null>('2026-12-22T01:00:00Z');
  readonly label = signal<string | null>(null);
  readonly project = signal<string | null>(null);
  readonly line = signal<string | null>(null);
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
    // The time column says when each item came, on every row; a deadline follows who sent it, in warning ink.
    expect([...row.querySelectorAll('.cell')].map((cell) => visibleText(cell))).toEqual(['Refunds API, 2 claims, 1 run', 'Ana Ruiz, Handoff · expires Dec 22, 02:00', '10:10']);
    expect(row.querySelector('.deadline')?.classList).toContain('warn-text');
    expect(getComputedStyle(row.querySelector('.cell.end')!).fontVariantNumeric).toBe('tabular-nums');
    expect(row.querySelector('.kind-tile')?.classList).toContain('asks');
    const box = row.getBoundingClientRect();
    expect(document.elementFromPoint(box.right - 4, box.top + box.height / 2)).toBe(link);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('shows a step approval’s first mark after its ask, and no mark on a row without one', async () => {
    const fixture = TestBed.createComponent(Host);
    const marks: InboxItemRecord['marks'] = [
      {mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}},
      {mark: 'source_missing', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2fr', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2fr', kind: 'finding', title: 'FR fees'}},
    ];
    fixture.componentInstance.item.set({...handoff, kind: 'approval', ref: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008', summary: 'Approve step 8 of EU fee benchmarks: Review and approve', marks});
    await fixture.whenStable();
    const first: HTMLElement = fixture.nativeElement.querySelector('bt-inbox-item .cell');
    expect([...first.querySelectorAll('bt-state-chip')].map((chip) => visibleText(chip as HTMLElement))).toEqual(['Source changed']);
    expect(first.querySelector('bt-state-chip')!.compareDocumentPosition(first.querySelector('a.row-link')!) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    fixture.componentInstance.item.set(handoff);
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelector('bt-inbox-item bt-state-chip')).toBeNull();
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('lays a row out as on a phone when its list is narrower than 48rem, as beside an open sheet', async () => {
    const fixture = TestBed.createComponent(Host);
    // The inbox list's width at 1440 px while an item's sheet is open beside it.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:694px';
    fixture.componentInstance.item.set({...handoff, summary: 'Ben Okafor waits for 3 Fees by country of EU fee report.docx'});
    fixture.componentInstance.project.set('EU fee launch');
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    const link = element.querySelector('a.row-link') as HTMLElement;
    const meta = element.querySelector('.cell.quiet') as HTMLElement;
    // The ask takes the row's width and shows whole; who sent it and the deadline go under it.
    expect(link.scrollWidth).toBeLessThanOrEqual(link.clientWidth);
    expect(meta.getBoundingClientRect().top).toBeGreaterThanOrEqual(link.getBoundingClientRect().bottom - 1);
  });

  it('keeps a step approval’s ask readable in a narrow list: the mark goes under the ask when both do not fit', async () => {
    const fixture = TestBed.createComponent(Host);
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:420px';
    fixture.componentInstance.item.set({
      ...handoff,
      kind: 'approval',
      ref: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008',
      summary: 'Approve step 8 of EU fee benchmarks: Review and approve',
      marks: [{mark: 'source_changed', because: 'cit_01jfb0q4z6x8n2m4k6h8g0f2de', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}}],
    });
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;
    const ask = element.querySelector('.ask')!.getBoundingClientRect();
    const link = element.querySelector('a.row-link')!.getBoundingClientRect();
    const chip = element.querySelector('bt-state-chip')!.getBoundingClientRect();
    // The ask keeps the whole width it has, and the mark takes the line under it.
    expect(link.width).toBeGreaterThan(100);
    expect(link.width).toBeGreaterThanOrEqual(ask.width - 1);
    expect(chip.top).toBeGreaterThanOrEqual(link.bottom - 1);
    expect(chip.left).toBe(link.left);
  });

  it('gives the ask the list’s free width at 1440 px, so the first message shows whole', async () => {
    const fixture = TestBed.createComponent(Host);
    // The inbox list's width at 1440 px, beside the sidebar and inside the page margins.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:1136px';
    fixture.componentInstance.item.set({...handoff, summary: 'Ben Okafor waits for 3 Fees by country of EU fee report.docx, first in line since 10:31.'});
    await fixture.whenStable();
    const link = fixture.nativeElement.querySelector('a.row-link') as HTMLElement;
    expect(link.scrollWidth).toBeLessThanOrEqual(link.clientWidth);
    expect(visibleText(fixture.nativeElement.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Handoff · expires Dec 22, 02:00');
  });

  it('names who sent it whole at 1440 px beside a long kind, the project and a deadline on another day', async () => {
    const fixture = TestBed.createComponent(Host);
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:1136px';
    fixture.componentInstance.who.set('Ben Okafor');
    fixture.componentInstance.label.set('Handoff request');
    fixture.componentInstance.project.set('EU fee launch');
    fixture.componentInstance.due.set('2026-12-25T22:14:00Z');
    await fixture.whenStable();
    const meta = fixture.nativeElement.querySelector('.cell.quiet') as HTMLElement;
    expect(visibleText(meta)).toBe('Ben Okafor, Handoff request · EU fee launch · expires Dec 25, 23:14');
    // Each part's own text against its box, in fractions of a pixel, and against the column's end: none is cut.
    const cut = [...meta.querySelectorAll<HTMLElement>('.sender, .kindword, .project, .deadline')]
      .filter((part) => {
        const text = document.createRange();
        text.selectNodeContents(part);
        const box = part.getBoundingClientRect();
        return text.getBoundingClientRect().width > box.width + 0.01 || box.right > meta.getBoundingClientRect().right + 0.01;
      })
      .map((part) => visibleText(part));
    expect(cut).toEqual([]);
  });

  it('puts the comma right after who sent it, and cuts a long name with an ellipsis', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.who.set('Ben Okafor');
    fixture.componentInstance.label.set('Handoff request');
    await fixture.whenStable();
    const sender = fixture.nativeElement.querySelector('.cell.quiet .sender') as HTMLElement;
    const name = sender.querySelector('bdi')!.getBoundingClientRect();
    const comma = document.createRange();
    comma.selectNodeContents(sender.lastChild!);
    // The comma sits on the name, not a flex gap away from it.
    expect(Math.abs(comma.getBoundingClientRect().left - name.right)).toBeLessThan(1);
    expect(getComputedStyle(sender).textOverflow).toBe('ellipsis');
    expect(getComputedStyle(sender).display).not.toContain('flex');
  });

  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('wraps the meta line rather than cut it: who sent it first, then the kind, the project and the deadline, each whole', async () => {
      await page.viewport(390, 844);
      const fixture = TestBed.createComponent(Host);
      fixture.componentInstance.who.set('Benedikt Okafor-Lindqvist');
      fixture.componentInstance.label.set('Handoff request');
      fixture.componentInstance.project.set('EU fee launch');
      await fixture.whenStable();
      const meta = fixture.nativeElement.querySelector('.cell.quiet') as HTMLElement;
      const part = (selector: string) => meta.querySelector(selector) as HTMLElement;
      const whole = (selector: string) => part(selector).scrollWidth <= part(selector).clientWidth;
      expect(visibleText(part('.kindword'))).toBe('Handoff request');
      for (const selector of ['.sender', '.kindword', '.project', '.deadline']) expect(whole(selector), selector).toBe(true);
      // The deadline goes to the next line whole, under who sent it.
      expect(part('.deadline').getBoundingClientRect().top).toBeGreaterThan(part('.sender').getBoundingClientRect().top);
    });

    it('wraps a long ask to two lines, its kind tile beside the first, and cuts it only after the second', async () => {
      await page.viewport(390, 844);
      const fixture = TestBed.createComponent(Host);
      fixture.componentInstance.item.set({...handoff, summary: 'Handoff request: Ben Okafor waits for 3 Fees by country of EU fee report.docx, first in line since 10:31.'});
      await fixture.whenStable();
      const row: HTMLElement = fixture.nativeElement.querySelector('bt-inbox-item');
      const link = row.querySelector('a.row-link') as HTMLElement;
      expect(link.getBoundingClientRect().height).toBe(40);
      expect(link.scrollHeight).toBeGreaterThan(link.clientHeight);
      expect(Math.round(row.querySelector('.kind-tile')!.getBoundingClientRect().top)).toBe(Math.round(link.getBoundingClientRect().top - 2));
      fixture.componentInstance.item.set({...handoff, summary: 'Ben Okafor waits for 3 Fees by country of EU fee report.docx'});
      await fixture.whenStable();
      expect(link.getBoundingClientRect().height).toBe(40);
      expect(link.scrollHeight).toBeLessThanOrEqual(link.clientHeight);
    });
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
    expect(visibleText(fixture.nativeElement.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Handoff request · expires Dec 22, 02:00');
  });

  it('says the kind once in the link’s name: never again when the summary starts with it', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.item.set({...handoff, kind: 'request', summary: 'Review request'});
    fixture.componentInstance.label.set('Review request');
    await fixture.whenStable();
    expect(spokenText(fixture.nativeElement.querySelector('a.row-link'))).toBe('Review request');
  });

  it('says since when someone waits, or when it ends, after who sent it, from the server’s times', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.due.set(null);
    fixture.componentInstance.item.set({...handoff, waiting_since: '2026-12-21T09:31:00Z', ends_at: '2026-12-22T01:00:00Z'});
    await fixture.whenStable();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Handoff · waits since 10:31');
    expect(element.querySelector('.deadline')).toBeNull();
    expect(visibleText(element.querySelector('.cell.end'))).toBe('10:10');
    fixture.componentInstance.item.set({...handoff, ends_at: '2026-12-21T17:00:00Z'});
    await fixture.whenStable();
    expect(visibleText(element.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Handoff · ends 18:00');
    expect(element.querySelector('.deadline')?.classList).toContain('warn-text');
    expect(visibleText(element.querySelector('.cell.end'))).toBe('10:10');
  });

  // AC-356 (in part: agent's inbox, erasure hides it): a teammate's reason shows as their own words
  it('quotes a teammate’s reason as their words, with its author for screen readers (D258)', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.item.set({...handoff, kind: 'notice', summary: 'Ben handed back Fee elasticity notes', reason: {text: 'Out of scope for the Jan 15 proposal.', author: {id: 'mbr_ben', display_name: 'Ben Okafor'}} as never});
    await fixture.whenStable();
    const quote = fixture.nativeElement.querySelector('.cell.quiet');
    expect(visibleText(quote)).toBe('“Out of scope for the Jan 15 proposal.” · expires Dec 22, 02:00');
    expect(spokenText(quote)).toBe('Ben Okafor wrote: “Out of scope for the Jan 15 proposal.” · expires Dec 22, 02:00');
    expect(quote.querySelector('[dir="auto"]')).not.toBeNull();
  });

  it('names the project after who sent it, and cuts who it is from before the project or the deadline', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.project.set('EU fee launch');
    fixture.componentInstance.label.set('Handoff request');
    await fixture.whenStable();
    const meta: HTMLElement = fixture.nativeElement.querySelector('.cell.quiet');
    expect(visibleText(meta)).toBe('Ana Ruiz, Handoff request · EU fee launch · expires Dec 22, 02:00');
    // Narrow enough that the line cannot show whole: it wraps, and the project and the deadline stay whole.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:360px';
    await fixture.whenStable();
    const project = meta.querySelector<HTMLElement>('.project')!;
    expect(project.scrollWidth).toBeLessThanOrEqual(project.clientWidth);
    expect(visibleText(project)).toBe('· EU fee launch');
    // Only a name longer than the whole line is cut, and it is the only part cut.
    fixture.componentInstance.who.set('Benedikt Okafor-Lindqvist von Hohenberg of the Northern Office');
    await fixture.whenStable();
    const who = meta.querySelector<HTMLElement>('.trunc')!;
    expect(who.scrollWidth).toBeGreaterThan(who.clientWidth);
    expect(project.scrollWidth).toBeLessThanOrEqual(project.clientWidth);
  });

  it('says the line the screen words in place of who and the kind, as for lessons to confirm, which ask like a request', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.due.set(null);
    fixture.componentInstance.project.set('EU fee launch');
    fixture.componentInstance.line.set('Written by Ana’s, Ben’s and your agents');
    fixture.componentInstance.item.set({...handoff, kind: 'notice', ref: 'lessons:prj_eu_fee_launch', summary: 'Confirm 3 agent lessons for EU fee launch'});
    await fixture.whenStable();
    const row: HTMLElement = fixture.nativeElement.querySelector('bt-inbox-item');
    expect(visibleText(row.querySelector('.cell.quiet'))).toBe('Written by Ana’s, Ben’s and your agents · EU fee launch');
    expect(row.querySelector('.kind-tile')?.classList).toContain('asks');
    expect(spokenText(row.querySelector('a.row-link')!)).toBe('Lessons to confirm: Confirm 3 agent lessons for EU fee launch');
  });

  // AC-135 (the console's part): a decision asked in an initiative is marked with it where a project would be
  it('names the initiative where a project shows, for an item about a record of an initiative', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.who.set('Ben Okafor');
    fixture.componentInstance.label.set('Decision');
    fixture.componentInstance.item.set({...handoff, kind: 'decision', ref: 'dec_refunds_currency', project: null, initiative: {id: 'ini_refunds', slug: 'refunds-v2', name: 'Refunds v2'}, summary: 'Keep the original currency on partial refunds?'});
    await fixture.whenStable();
    const meta: HTMLElement = fixture.nativeElement.querySelector('.cell.quiet');
    expect(visibleText(meta)).toBe('Ben Okafor, Decision · Refunds v2 initiative · expires Dec 22, 02:00');
    // The name people gave it reads in its own direction; the word that says what it is stays outside it.
    expect(meta.querySelector('.project bdi')?.textContent).toBe('Refunds v2');
  });

  it('says initiative once when the initiative’s name already ends with the word', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.due.set(null);
    fixture.componentInstance.item.set({...handoff, kind: 'decision', project: null, initiative: {id: 'ini_refunds', slug: 'refunds', name: 'Refunds initiative'}});
    await fixture.whenStable();
    expect(visibleText(fixture.nativeElement.querySelector('.cell.quiet'))).toBe('Ana Ruiz, Decision · Refunds initiative');
  });
});
