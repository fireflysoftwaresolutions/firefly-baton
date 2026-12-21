import {Component, input} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {page} from 'vitest/browser';
import type {WorkItem} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {ItemsPage} from './items';

const item = (id: string, title: string, extra: Partial<WorkItem> = {}): WorkItem => ({
  id,
  type: 'task',
  project: {id: 'prj_payments', key: 'acme/payments'},
  title,
  state: 'ready',
  bucket: 'now',
  priority: 'normal',
  criteria: [],
  allowed_transitions: [],
  labels: [],
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T09:00:00Z',
  version: 1,
  ...extra,
});
const now = [
  item('T-ihu5cyodam75', 'Refunds API', {state: 'in_progress', assignee: {member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}}, labels: ['refunds'], due_date: '2026-12-23', lock: {claim: 'c', holder: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, linked_branch: 'feat/refunds', lease_end: {at: '2026-12-21T17:00:00Z', seconds_remaining: 1}}}),
  item('T-ihu5d0wbrt12', 'Refund webhook retries', {state: 'blocked', parent: 'T-ihu5cyodam75', blocked_by_open: ['T-ihu5e4queu11']}),
  item('T-ihu6a2jpyr56', 'Fee rounding for JPY', {state: 'in_review', due_date: '2026-12-22'}),
  item('T-ihu7b2kkrw33', 'Currency table for KRW', {parent: 'T-other'}),
];

async function serve(fixture: {whenStable(): Promise<unknown>}, bucketItems: WorkItem[], next: string | null = null) {
  for (let round = 0; round < 8; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      const params = request.request.params;
      if (url === '/v1/items' && params.get('limit') === '200') request.flush({items: params.get('bucket') === 'now' ? bucketItems : [], next_cursor: null});
      else if (url === '/v1/items') request.flush({items: bucketItems, next_cursor: next});
      else if (url === '/v1/items/T-other') request.flush(item('T-other', 'Currencies'));
      else if (url === '/v1/labels') request.flush({items: [{id: 'l1', name: 'refunds'}], next_cursor: null});
      else if (url === '/v1/members') request.flush({items: [], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

@Component({imports: [ItemsPage], template: `<bt-items-page owner="acme" repo="payments" [bucket]="bucket()" />`})
class Host {
  readonly bucket = input<string | undefined>(undefined);
}

async function render(bucketItems = now, next: string | null = null) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/payments', 'Payments')], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  await serve(fixture, bucketItems, next);
  return fixture;
}

describe('ItemsPage', () => {
  afterEach(async () => page.viewport(1440, 900));

  it('answers with the counts listed and labels its bucket tabs', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('.answer'))).toBe('4 items in Now. 1 is blocked; 1 waits for review.');
    expect([...element.querySelectorAll('.tabs a')].map((tab) => visibleText(tab))).toEqual(['Now (4)', 'Next (0)', 'Later (0)', 'Done']);
    expect(element.querySelector('.tabs a[aria-current=page]')?.textContent).toContain('Now');
    expect(visibleText(element.querySelector('caption'))).toBe('Work items in Now, Payments');
    await expectNoAxeViolations(element);
  });

  it('nests a child under its listed parent and names the parent that is elsewhere', async () => {
    const fixture = await render();
    const rows = [...fixture.nativeElement.querySelectorAll('tbody tr')] as HTMLTableRowElement[];
    expect(rows.map((row) => row.querySelector('.id a')?.textContent?.trim())).toEqual(['T-ihu5cyodam75', 'T-ihu5d0wbrt12', 'T-ihu6a2jpyr56', 'T-ihu7b2kkrw33']);
    expect(rows[1].classList.contains('child')).toBe(true);
    expect(visibleText(rows[1].querySelector('.blocked'))).toBe('blocked by T-ihu5e4queu11');
    expect(visibleText(rows[3].querySelector('.under'))).toBe('in Currencies');
    expect(visibleText(rows[0].querySelector('[data-label=Lock]'))).toBe('feat/refunds');
    expect(visibleText(rows[1].querySelector('[data-label=Due]'))).toBe('none');
  });

  it('sorts by a column, marking only that header and saying what happened', async () => {
    const fixture = await render();
    const due = [...fixture.nativeElement.querySelectorAll('th button')].find((button: HTMLButtonElement) => button.textContent?.includes('Due')) as HTMLButtonElement;
    due.click();
    await fixture.whenStable();
    expect(fixture.nativeElement.querySelectorAll('th[aria-sort]').length).toBe(1);
    expect(due.closest('th')?.getAttribute('aria-sort')).toBe('ascending');
    expect(visibleText(fixture.nativeElement.querySelector('.table-panel [role=status]'))).toBe('');
    expect(fixture.nativeElement.querySelector('.table-panel [role=status]').textContent).toBe('Sorted by Due, ascending, 4 rows');
    const ids = [...fixture.nativeElement.querySelectorAll('tbody .id a')].map((link: Element) => link.textContent?.trim());
    expect(ids.slice(0, 2)).toEqual(['T-ihu6a2jpyr56', 'T-ihu5cyodam75']);
    due.click();
    await fixture.whenStable();
    expect(due.closest('th')?.getAttribute('aria-sort')).toBe('descending');
  });

  it('keeps each value’s column name on phones and sorts with a select', async () => {
    await page.viewport(390, 844);
    const fixture = await render();
    const head = fixture.nativeElement.querySelector('thead') as HTMLElement;
    expect(getComputedStyle(head).display).toBe('none');
    const cell = fixture.nativeElement.querySelector('tbody td[data-label=State]') as HTMLElement;
    expect(getComputedStyle(cell, '::before').content).toBe('"State"');
    expect(getComputedStyle(fixture.nativeElement.querySelector('.sortbar')).display).toBe('flex');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('offers the next page and says what an empty bucket needs', async () => {
    const paged = await render(now, '50');
    expect(visibleText(paged.nativeElement.querySelector('.more button'))).toBe('Show 50 more');
    TestBed.resetTestingModule();
    const empty = await render([]);
    expect(visibleText(empty.nativeElement.querySelector('.answer'))).toBe('No work items in Payments yet.');
    expect(visibleText(empty.nativeElement.querySelector('bt-empty h2'))).toBe('How items get here');
  });
});
