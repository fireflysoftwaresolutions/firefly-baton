import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {provideRouter} from '@angular/router';
import {page} from 'vitest/browser';
import {expectNoAxeViolations} from '../../../testing';
import {PageHeader, type Trail} from './page-header';

@Component({
  imports: [PageHeader],
  template: `
    <div [style.width.px]="width()">
      <header bt-page-header heading="Board" [context]="context()" [busy]="busy()" [trail]="trail()">
        <button class="btn" type="button">Filter</button>
      </header>
    </div>
  `,
})
class Host {
  readonly width = signal(1200);
  readonly context = signal<string | null>('4 people and 5 agent sessions in EU fee launch');
  readonly busy = signal(false);
  readonly trail = signal<Trail>([]);
}

async function render() {
  TestBed.configureTestingModule({providers: [provideRouter([])]});
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const header = fixture.nativeElement.querySelector('header') as HTMLElement;
  return {fixture, header};
}

describe('PageHeader', () => {
  it('shows the title in page type, one line of context and the controls on the right', async () => {
    const {fixture, header} = await render();
    const title = header.querySelector('h1')!;
    expect(title.textContent).toBe('Board');
    expect(getComputedStyle(title).fontSize).toBe('20px');
    expect(header.querySelector('.context')?.textContent).toBe('4 people and 5 agent sessions in EU fee launch');
    const button = header.querySelector('.page-actions button')!;
    expect(button.getBoundingClientRect().left).toBeGreaterThan(title.getBoundingClientRect().right);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('cuts a long context line instead of wrapping it while its column is 36rem or wider', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.context.set(
      '4 people and 5 agent sessions in EU fee launch, Fee pricing study and Payments, with 7 claims in 4 sources, 3 handoffs waiting, 2 requests to take work and 1 claim that lapses at 10:43 unless Ben keeps working on it',
    );
    await fixture.whenStable();
    const context = header.querySelector('.context') as HTMLElement;
    expect((header.querySelector('.titles') as HTMLElement).getBoundingClientRect().width).toBeGreaterThanOrEqual(576);
    expect(context.getBoundingClientRect().height).toBe(20);
    expect(context.scrollWidth).toBeGreaterThan(context.clientWidth);
  });

  it('wraps the context line to two whole lines on a wide screen when its column is narrower than 36rem, as a sheet beside the page makes it', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.width.set(420);
    fixture.componentInstance.context.set('Cara’s claim lapses at 10:43, and 1 more lapses; Ben waits for 3 Fees by country');
    await fixture.whenStable();
    const context = header.querySelector('.context') as HTMLElement;
    expect((header.querySelector('.titles') as HTMLElement).getBoundingClientRect().width).toBeLessThan(576);
    expect(context.getBoundingClientRect().height).toBe(40);
    expect(context.scrollWidth).toBeLessThanOrEqual(context.clientWidth);
    expect(context.scrollHeight).toBeLessThanOrEqual(context.clientHeight);
  });

  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('wraps the context line to two balanced lines and shows it whole', async () => {
      await page.viewport(390, 844);
      const {fixture, header} = await render();
      fixture.componentInstance.width.set(358);
      fixture.componentInstance.context.set('4 people and 5 agents in EU fee launch; Ben waits for 3 Fees by country');
      await fixture.whenStable();
      const context = header.querySelector('.context') as HTMLElement;
      expect(context.getBoundingClientRect().height).toBe(40);
      expect(context.scrollWidth).toBeLessThanOrEqual(context.clientWidth);
      expect(context.scrollHeight).toBeLessThanOrEqual(context.clientHeight);
      // Balanced: the first line is no wider than about half the text plus a word, not the full measure.
      const range = document.createRange();
      range.selectNodeContents(context);
      const lines = [...range.getClientRects()].map((rect) => Math.round(rect.width));
      expect(lines.length).toBe(2);
      expect(Math.abs(lines[0] - lines[1])).toBeLessThan(80);
    });

    it('stops a context line too long for two lines at the second, with an ellipsis', async () => {
      await page.viewport(390, 844);
      const {fixture, header} = await render();
      fixture.componentInstance.width.set(358);
      fixture.componentInstance.context.set('4 people and 5 agent sessions in EU fee launch, Fee pricing study and Payments, with 7 claims in 4 sources and 3 handoffs waiting');
      await fixture.whenStable();
      const context = header.querySelector('.context') as HTMLElement;
      expect(context.getBoundingClientRect().height).toBe(40);
      expect(context.scrollHeight).toBeGreaterThan(context.clientHeight);
    });
  });

  it('says it is loading as a polite status, and drops the line when there is none', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.busy.set(true);
    fixture.componentInstance.context.set('Loading the board…');
    await fixture.whenStable();
    expect(header.querySelector('.context')?.getAttribute('role')).toBe('status');
    fixture.componentInstance.context.set(null);
    await fixture.whenStable();
    expect(header.querySelector('.context')).toBeNull();
  });

  it('names the place above the title as a Breadcrumbs nav of ancestor links, separators drawn in CSS', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.trail.set([{label: 'EU fee launch', link: ['/projects', 'acme', 'eu-fee-launch']}, {label: 'Work', link: ['/projects', 'acme', 'eu-fee-launch', 'work']}]);
    await fixture.whenStable();
    const nav = header.querySelector('nav[aria-label="Breadcrumbs"]')!;
    const links = [...nav.querySelectorAll('ol > li > a')] as HTMLAnchorElement[];
    expect(links.map((link) => [link.textContent?.trim(), link.getAttribute('href')])).toEqual([
      ['EU fee launch', '/projects/acme/eu-fee-launch'],
      ['Work', '/projects/acme/eu-fee-launch/work'],
    ]);
    expect(nav.textContent).not.toContain('›');
    expect(nav.compareDocumentPosition(header.querySelector('h1')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('draws a place whose name is still loading as a 7rem bar with nothing to read, then the name where the bar was', async () => {
    const {fixture, header} = await render();
    const work = {label: 'Work', link: ['/projects', 'acme', 'eu-fee-launch', 'work']};
    fixture.componentInstance.trail.set([{label: '', pending: true}, work]);
    await fixture.whenStable();
    const bar = header.querySelector('.trail .skel') as HTMLElement;
    expect(bar.getAttribute('aria-hidden')).toBe('true');
    expect(bar.getBoundingClientRect().width).toBe(112);
    expect(bar.closest('a')).toBeNull();
    expect([...header.querySelectorAll('.trail a')].map((link) => link.textContent?.trim())).toEqual(['Work']);
    // A screen reader hears a list of one, never an empty item.
    expect([...header.querySelectorAll('.trail li')].map((item) => item.getAttribute('aria-hidden'))).toEqual(['true', null]);
    const title = header.querySelector('h1')!.getBoundingClientRect().top;
    await expectNoAxeViolations(fixture.nativeElement);
    fixture.componentInstance.trail.set([{label: 'EU fee launch', link: ['/projects', 'acme', 'eu-fee-launch']}, work]);
    await fixture.whenStable();
    expect(header.querySelector('.trail .skel')).toBeNull();
    expect(header.querySelector('h1')!.getBoundingClientRect().top).toBe(title);
  });

  it('shows a scope with no ancestor page as a plain label, not a landmark', async () => {
    const {fixture, header} = await render();
    fixture.componentInstance.trail.set([{label: 'You', icon: 'user'}]);
    await fixture.whenStable();
    expect(header.querySelector('nav')).toBeNull();
    expect(header.querySelector('.trail')?.textContent?.trim()).toBe('You');
  });
});
