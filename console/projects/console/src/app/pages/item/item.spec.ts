import {Component, input} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {LiveAnnouncer, ToastOutlet, Toasts, type Comment, type WorkItem} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {consoleProviders, http, me} from '../../../testing/console-testing';
import {ItemPage} from './item';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};

const refunds: WorkItem = {
  id: 'T-ihu5cyodam75',
  type: 'feature',
  project: {id: 'prj_payments', key: 'acme/payments'},
  title: 'Refunds API',
  state: 'in_progress',
  bucket: 'now',
  priority: 'high',
  assignee: {member: ana},
  lock: {claim: 'clm_lock', holder: ana, linked_branch: 'feat/refunds', lease_end: {at: '2026-12-21T17:02:00Z', seconds_remaining: 26_000}},
  due_date: '2026-12-23',
  description: {context: {text: 'Refunds are a single 900-line handler.', author: ana}},
  criteria: [
    {text: {text: 'Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)', author: ana}, checked: true},
    {text: {text: 'Webhook retries are idempotent', author: ana}, checked: false},
  ],
  estimate_minutes: 360,
  labels: ['refunds', 'api'],
  watching: false,
  allowed_transitions: [],
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T09:38:00Z',
  version: 14,
};
const consoleBy = (member: typeof ana) => ({member, agent: null, device: {name: 'console', kind: 'web_console' as const}, session: null, trust: 'console' as const, at: '2026-12-21T09:00:00Z'});
const comments: Comment[] = [
  {id: 'cmt_1', item: refunds.id, text: {text: 'rounding differs for JPY, @ana-ruiz can you check?', author: ben}, attribution: consoleBy(ben), mentions: [{member: ana}], created_at: '2026-12-20T15:40:00Z', deleted: false, version: 1},
  {id: 'cmt_2', item: refunds.id, text: {text: 'Approved c3d4e5f.', author: lea}, attribution: consoleBy(lea), mentions: [], created_at: '2026-12-21T09:38:00Z', deleted: false, version: 1},
];

/** Answers the reads of an item page until none are left open. */
async function serve(fixture: {whenStable(): Promise<unknown>}, item: WorkItem | {status: number; slug: string}, extra: Partial<Record<string, unknown>> = {}) {
  const table: Record<string, unknown> = {
    '/v1/items/T-ihu5cyodam75/children': {items: [], next_cursor: null},
    '/v1/items/T-ihu5cyodam75/dependencies': [],
    '/v1/items/T-ihu5cyodam75/comments': {items: comments, next_cursor: null},
    '/v1/items/T-ihu5cyodam75/changelog': {items: [], next_cursor: null},
    '/v1/activities': {items: [], next_cursor: null},
    '/v1/results': {items: [], next_cursor: null},
    '/v1/accounting/time': {scope: {kind: 'item', id: refunds.id}, from: '2026-12-01T00:00:00Z', to: '2026-12-21T00:00:00Z', contributors: 2, suppressed: 'fewer than 3 people'},
    '/v1/members': {items: [{id: 'mbr_ana', kind: 'person', status: 'active', org_role: 'member', display_name: 'Ana Ruiz', version: 1}], next_cursor: null},
    '/v1/teams': {items: [{id: 'team_payments', name: 'Payments', archived: false, version: 1}], next_cursor: null},
    ...extra,
  };
  for (let round = 0; round < 12; round++) {
    const open: TestRequest[] = http().match(() => true);
    if (!open.length && round > 2) break;
    for (const request of open) {
      const url = request.request.url;
      if (url === '/v1/items/T-ihu5cyodam75') {
        if ('slug' in item) request.flush({type: `https://baton.firefly.dev/problems/${item.slug}`, title: item.slug, status: item.status}, {status: item.status, statusText: 'Error'});
        else request.flush(item);
      } else if (url in table) request.flush(table[url] as object);
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

@Component({imports: [ItemPage, ToastOutlet], template: `<bt-item-page [id]="id()" /><bt-toasts />`})
class Host {
  readonly id = input('T-ihu5cyodam75');
}

/** Lets promise chains and change detection settle after an answer. */
async function settle(fixture: {whenStable(): Promise<unknown>}) {
  for (let round = 0; round < 3; round++) {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }
}

async function render(item: WorkItem | {status: number; slug: string} = refunds, extra: Partial<Record<string, unknown>> = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const loading = session.load();
  http().expectOne('/v1/me').flush(me());
  await loading;
  const fixture = TestBed.createComponent(Host);
  await serve(fixture, item, extra);
  return fixture;
}

describe('ItemPage', () => {
  it('opens with the title and the lock in words, then who does what and its details beside the work', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Refunds API');
    expect(visibleText(element.querySelector('.answer'))).toBe('Locked by Ana Ruiz on feat/refunds. It renews while Ana works on it and lapses at 18:02 if no session works there.');
    expect([...element.querySelectorAll('.card h2')].map((heading) => visibleText(heading))).toEqual(['What it is', 'Work and results', 'Comments', 'Who does what', 'Details']);
    const facts = visibleText(element.querySelector('aside .facts'));
    expect(facts).toContain('Kind Feature State In progress Now Priority High priority');
    expect(facts).toContain('Spent fewer than 3 people');
    expect(visibleText(element.querySelector('aside .card .meta.key'))).toBe('T-ihu5cyodam75');
    expect(visibleText(element.querySelector('.raci-row .name'))).toBe('Ana Ruiz');
    await expectNoAxeViolations(element);
  });

  it('lists the done-when criteria with the words a screen reader needs and links requirement anchors to the plan', async () => {
    const fixture = await render();
    const items = [...fixture.nativeElement.querySelectorAll('.criteria li')] as HTMLElement[];
    expect(items.map((item) => spokenText(item))).toEqual(['Done: Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)', 'Not done: Webhook retries are idempotent']);
    const anchor = items[0].querySelector('a') as HTMLAnchorElement;
    expect(anchor.getAttribute('href')).toBe('/plans/P-ii8hmdz02jjq#R4.3');
    expect(visibleText(fixture.nativeElement.querySelector('.criteria-done'))).toBe('1 of 2 done.');
  });

  it('shows comments oldest first with mentions as names, never as handles, and offers edit and delete on one’s own', async () => {
    const fixture = await render();
    const articles = [...fixture.nativeElement.querySelectorAll('.comment')] as HTMLElement[];
    expect(visibleText(articles[0].querySelector('.text'))).toBe('rounding differs for JPY, Ana Ruiz can you check?');
    expect(articles[0].querySelector('.mention bt-icon')).not.toBeNull();
    expect(articles[0].querySelector('.own')).toBeNull();
    expect([...articles[1].querySelectorAll('.own button')].map((button) => spokenText(button))).toEqual(['Edit your comment', 'Delete your comment']);
  });

  it('posts a comment, and keeps the text when posting fails', async () => {
    const fixture = await render();
    const field = fixture.nativeElement.querySelector('.history textarea') as HTMLTextAreaElement;
    await userEvent.fill(field, 'Looks right to me');
    (fixture.nativeElement.querySelector('.history button[type=submit]') as HTMLButtonElement).click();
    await fixture.whenStable();
    const post = http().expectOne((request) => request.method === 'POST' && request.url === '/v1/items/T-ihu5cyodam75/comments');
    expect(post.request.body).toEqual({text: 'Looks right to me'});
    expect(post.request.headers.get('X-Baton-CSRF')).toBe('csrf-test');
    expect(post.request.headers.get('Idempotency-Key')).toBeTruthy();
    post.error(new ProgressEvent('error'), {status: 0, statusText: 'Unknown Error'});
    await settle(fixture);
    expect(visibleText(fixture.nativeElement.querySelector('.history [role=alert]'))).toBe('Your comment was not posted: baton did not answer. Try again in a moment. Your text is kept below.');
    expect(field.value).toBe('Looks right to me');
    (fixture.nativeElement.querySelector('.history button[type=submit]') as HTMLButtonElement).click();
    await fixture.whenStable();
    const retry = http().expectOne((request) => request.method === 'POST');
    expect(retry.request.headers.get('Idempotency-Key')).toBe(post.request.headers.get('Idempotency-Key'));
    retry.flush({...comments[1], id: 'cmt_3', text: {text: 'Looks right to me', author: lea}}, {status: 201, statusText: 'Created'});
    await serve(fixture, refunds);
    expect(field.value).toBe('');
    expect(TestBed.inject(LiveAnnouncer).message()).toBe('Comment posted.');
  });

  it('asks before deleting one’s own comment, saying what the journal keeps', async () => {
    const fixture = await render();
    (fixture.nativeElement.querySelectorAll('.comment')[1].querySelectorAll('.own button')[1] as HTMLButtonElement).click();
    await settle(fixture);
    const dialog = fixture.nativeElement.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Delete your comment?');
    expect(visibleText(dialog.querySelector('.lead'))).toBe('The text is erased; the journal keeps that a comment was deleted.');
    ([...dialog.querySelectorAll('button')].find((button) => button.textContent?.trim() === 'Delete comment') as HTMLButtonElement).click();
    await fixture.whenStable();
    const remove = http().expectOne((request) => request.method === 'DELETE' && request.url === '/v1/comments/cmt_2');
    remove.flush(null, {status: 204, statusText: 'No Content'});
    await serve(fixture, refunds);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Comment deleted. The journal keeps that it was deleted.');
  });

  it('watches and stops watching, as a toggle button', async () => {
    const fixture = await render();
    const watch = [...fixture.nativeElement.querySelectorAll('button')].find((button: HTMLButtonElement) => button.textContent?.trim() === 'Watch') as HTMLButtonElement;
    expect(watch.getAttribute('aria-pressed')).toBe('false');
    watch.click();
    await fixture.whenStable();
    http().expectOne((request) => request.method === 'PUT' && request.url === '/v1/items/T-ihu5cyodam75/watchers/me').flush(null, {status: 204, statusText: 'No Content'});
    await settle(fixture);
    expect(watch.getAttribute('aria-pressed')).toBe('true');
    expect(visibleText(watch)).toBe('Stop watching');
    expect(TestBed.inject(Toasts).message()?.text).toBe('You watch Refunds API now. Its changes come to your inbox.');
  });

  it('opens its changes in a sheet from the More menu', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    const sheet = element.querySelector('dialog.sheet') as HTMLDialogElement;
    expect(sheet.open).toBe(false);
    const more = [...element.querySelectorAll<HTMLButtonElement>('#item-more button')].find((button) => visibleText(button) === 'See its changes')!;
    more.click();
    await fixture.whenStable();
    expect(sheet.open).toBe(true);
    expect(visibleText(sheet.querySelector('h2'))).toBe('Changes to Refunds API');
    expect(visibleText(sheet.querySelector('.sheet-body'))).toBe('No changes recorded yet.');
  });

  it('says when no item has the id', async () => {
    const fixture = await render({status: 404, slug: 'not-found'});
    expect(visibleText(fixture.nativeElement.querySelector('h1'))).toBe('Item not found');
    expect(visibleText(fixture.nativeElement.querySelector('.answer'))).toBe('No item T-ihu5cyodam75 in your projects. Check the id; ids never change once given.');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('says how an item closed', async () => {
    const fixture = await render({...refunds, state: 'done', lock: null, closed_at: '2026-12-20T15:40:00Z', closed_by: lea});
    expect(visibleText(fixture.nativeElement.querySelector('.answer'))).toBe('Closed Dec 20 by Lea Park.');
    expect(visibleText(fixture.nativeElement.querySelector('aside .facts'))).toContain('State Done');
  });
});
