import {Component, input, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {type TestRequest} from '@angular/common/http/testing';
import {page, userEvent} from 'vitest/browser';
import {LiveAnnouncer, ToastOutlet, Tips, Toasts, isCut, type Comment, type WorkItem} from 'baton-ui';
import {expectNoAxeViolations, run, spokenText, visibleText} from 'baton-ui/testing';
import {LiveStream} from '../../core/live-stream';
import {ConsoleSession} from '../../core/session';
import {FakeEventSource, consoleProviders, http, me} from '../../../testing/console-testing';
import {ItemPage, type ItemTab} from './item';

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
  spent_minutes: 410,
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

/** Every request an item page made, with its query, in order. */
const requested: string[] = [];
/** The Baton-Min-Position each request sent, by its URL with its query. */
const positions = new Map<string, string | null>();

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
      requested.push(request.request.urlWithParams);
      positions.set(request.request.urlWithParams, request.request.headers.get('Baton-Min-Position'));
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

@Component({imports: [ItemPage, ToastOutlet], template: `<bt-item-page [id]="id()" [tab]="tab()" /><bt-toasts />`})
class Host {
  readonly id = input('T-ihu5cyodam75');
  readonly tab = signal<ItemTab>('details');
}

/** Answers reads until the page shows what the test waits for: the Run tab reads the run only after the item. */
async function serveUntil(fixture: {whenStable(): Promise<unknown>; nativeElement: HTMLElement}, reads: Partial<Record<string, unknown>>, shown: string) {
  for (let pass = 0; pass < 6 && !fixture.nativeElement.querySelector(shown); pass++) await serve(fixture, refunds, reads);
}

/** Lets promise chains and change detection settle after an answer. */
async function settle(fixture: {whenStable(): Promise<unknown>}) {
  for (let round = 0; round < 3; round++) {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }
}

async function render(item: WorkItem | {status: number; slug: string} = refunds, extra: Partial<Record<string, unknown>> = {}, tab: ItemTab = 'details') {
  requested.length = 0;
  positions.clear();
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const loading = session.load();
  http().expectOne('/v1/me').flush(me());
  await loading;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.tab.set(tab);
  await serve(fixture, item, extra);
  return fixture;
}

/** The Details row of a term: its term and its value. */
function detail(fixture: {nativeElement: HTMLElement}, term: string): {term: HTMLElement; value: HTMLElement} {
  const found = [...fixture.nativeElement.querySelectorAll<HTMLElement>('aside .facts dt')].find((dt) => visibleText(dt) === term)!;
  return {term: found, value: found.nextElementSibling as HTMLElement};
}

/** A month of the time report that counts this item's time and holds none of it back. */
const thisMonth = {'/v1/accounting/time': {scope: {kind: 'item', id: refunds.id}, from: '2026-12-01T00:00:00Z', to: '2026-12-21T00:00:00Z', contributors: 4, wall_minutes: 90, groups: [{key: refunds.id, wall_minutes: 90}]}};

describe('ItemPage', () => {
  it('shows the spent time the item read gives over every retained month, and reads no month of the time report for it', async () => {
    const fixture = await render(refunds, thisMonth);
    expect(visibleText(detail(fixture, 'Spent').value)).toBe('6 h 50');
    expect(requested.filter((url) => url.startsWith('/v1/accounting/time'))).toEqual([]);
  });

  it('says Not shown yet when the item has time none of which the reader may see, whatever this month’s time report counts', async () => {
    const fixture = await render({...refunds, spent_minutes: null}, thisMonth);
    expect(visibleText(detail(fixture, 'Spent').value)).toBe('Not shown yet');
  });

  it('says None yet when nobody has spent time on the item', async () => {
    const fixture = await render({...refunds, spent_minutes: 0});
    expect(visibleText(detail(fixture, 'Spent').value)).toBe('None yet');
  });

  it('gives the rule of whose time Spent counts in the term’s hint, which the keyboard reaches and Escape hides, and a screen reader hears once', async () => {
    const fixture = await render();
    const rule = 'Your own time, and others’ time on days you and at least 2 others worked on it, from a week after each day.';
    const spent = detail(fixture, 'Spent');
    const term = spent.term.querySelector<HTMLElement>('button, [tabindex="0"]');
    expect(term, 'a term the keyboard reaches').not.toBeNull();
    const tips = TestBed.inject(Tips);
    term!.focus();
    await new Promise((resolve) => setTimeout(resolve));
    expect(tips.current()).toBe(rule);
    await userEvent.keyboard('{Escape}');
    expect([tips.current(), document.activeElement]).toEqual([null, term]);
    const described = (term!.getAttribute('aria-describedby') ?? '').split(' ').map((id) => document.getElementById(id)?.textContent?.trim());
    expect(described).toEqual([rule]);
    expect(`${spokenText(spent.term)} ${spokenText(spent.value)}`.split(rule).length - 1).toBe(1);
    expect(visibleText(spent.value)).toBe('6 h 50');
  });

  it('names who answers for an item the way its plan does: its own accountable, else the plan’s default, said as such', async () => {
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const inPlan = {...refunds, plan: {id: 'P-ii8w0launch01', title: 'EU fee launch plan'}, accountable: null} as WorkItem;
    const accountableRow = (fixture: {nativeElement: HTMLElement}) => [...fixture.nativeElement.querySelectorAll('.raci-row')].find((row) => row.querySelector('[data-role="A"]')) as HTMLElement;
    const fixture = await render(inPlan, {'/v1/plans/P-ii8w0launch01': {id: 'P-ii8w0launch01', settings: {open_to_take: false, default_accountable: lea, milestone: null, version: 1}}});
    expect(visibleText(accountableRow(fixture).querySelector('.name') as HTMLElement)).toBe('Lea Park, the plan’s default');
  });

  it('names everyone in Who does what whole, wrapped and never cut, since the item page is the record itself', async () => {
    await page.viewport(1440, 900);
    const person = (id: string, name: string) => ({member: {id, display_name: name}});
    const asked = [person('mbr_lea', 'Lea Park'), person('mbr_ben', 'Ben Okafor'), person('mbr_cara', 'Cara Lind'), person('mbr_omar', 'Omar Haddad'), {member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}, agent: {id: 'agt_ana', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}}];
    const fixture = await render({...refunds, consulted: asked} as WorkItem);
    const askedRow = [...(fixture.nativeElement as HTMLElement).querySelectorAll('.raci-row')].find((row) => row.querySelector('[data-role="C"]'))!;
    const names = askedRow.querySelector('.name') as HTMLElement;
    expect(visibleText(names)).toBe('Lea Park, Ben Okafor, Cara Lind, Omar Haddad and Ana Ruiz · Claude Cowork');
    expect(isCut(names)).toBe(false);
    expect(names.getBoundingClientRect().height).toBeGreaterThan(parseFloat(getComputedStyle(names).lineHeight));
  });

  it('opens with the title, its identity line and the lock in words, then who does what and its details beside the work', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Refunds API');
    expect(visibleText(element.querySelector('header .idline'))).toBe('Feature · T-ihu5cyodam75 · In progress · Ana Ruiz · due Dec 23');
    expect(visibleText(element.querySelector('.answer'))).toBe('Locked by Ana Ruiz on feat/refunds; it lapses at 18:02 unless Ana keeps working');
    expect([...element.querySelectorAll('.card h2')].map((heading) => visibleText(heading))).toEqual(['What it is', 'Work and results', 'Comments', 'Who does what', 'Details']);
    const facts = visibleText(element.querySelector('aside .facts'));
    expect(facts).toContain('Kind Feature State In progress Now Priority High priority');
    expect(facts).toContain('Spent 6 h 50');
    expect(visibleText(element.querySelector('aside .card .meta.key'))).toBe('T-ihu5cyodam75');
    expect(visibleText(element.querySelector('.raci-row .name'))).toBe('Ana Ruiz');
    await expectNoAxeViolations(element);
  });

  // AC-349 (in part: the item page): the item's page offers no field editing and says how to change it with the command to copy.
  it('offers no field editing, and copies the command that changes the item, saying to run it', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    const fields = [...element.querySelectorAll<HTMLElement>('.card')].filter((card) => ['What it is', 'Details'].includes(visibleText(card.querySelector('h2'))));
    expect(fields.length).toBe(2);
    for (const card of fields) expect(card.querySelectorAll('input, select, textarea, [contenteditable=true], [contenteditable=""]').length).toBe(0);
    const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    await userEvent.click(page.getByRole('button', {name: 'More for this item'}));
    await userEvent.click(page.getByRole('button', {name: 'Copy the command to change it'}));
    await settle(fixture);
    expect(write).toHaveBeenCalledWith('baton task edit T-ihu5cyodam75');
    expect(element.textContent).toContain('Copied baton task edit T-ihu5cyodam75. Run it, or ask your agent to change the item.');
  });

  it('names who has an unlocked item with their agent, and says nothing of a lock nobody holds', async () => {
    const research = {...refunds, type: 'research', lock: null, assignee: {member: ana, agent: {id: 'agt_ana_claude', host_kind: 'mcp:claude-ai', label: 'Claude'}}, due_date: '2027-01-09'} as WorkItem;
    const fixture = await render(research);
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('header .idline'))).toBe('Research · T-ihu5cyodam75 · In progress · Ana Ruiz with Claude · due Jan 9');
    expect(element.querySelector('header .answer')).toBeNull();
    expect(element.querySelector('header')?.textContent).not.toContain('lock');
  });

  it('names each result in Work and results by its title and kind, and keeps its id in the Trace link’s name', async () => {
    const de = {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', natural_key: 'RS-ii8vx2k4m9pq/de-fees', source: 'reported', state: 'recorded', details: {topic: 'topic:DE fees'}, project: 'prj_payments', unattributed: false, checks: [], approvals: [], recorded_at: '2026-12-21T08:40:00Z', version: 1};
    const fixture = await render(refunds, {'/v1/results': {items: [de], next_cursor: null}});
    const row = fixture.nativeElement.querySelector('.results .row-item.result') as HTMLElement;
    expect(visibleText(row.querySelector('.cell'))).toBe('DE fees · Finding');
    expect(spokenText(row.querySelector('.end a')!)).toBe('Trace DE fees, finding RS-ii8vx2k4m9pq/de-fees');
  });

  it('lists the done-when criteria with the words a screen reader needs and links requirement anchors to the plan’s text, where they are', async () => {
    const fixture = await render();
    const items = [...fixture.nativeElement.querySelectorAll('.criteria li')] as HTMLElement[];
    expect(items.map((item) => spokenText(item))).toEqual(['Done: Refund amounts keep the original currency (P-ii8hmdz02jjq#R4.3)', 'Not done: Webhook retries are idempotent']);
    const anchor = items[0].querySelector('a') as HTMLAnchorElement;
    // The plan's own page shows Who does what for a plan that holds work; its text is at /text.
    expect(anchor.getAttribute('href')).toBe('/plans/P-ii8hmdz02jjq/text#R4.3');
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

  it('keeps a space between a comment’s author and its time, for the eye and the ear', async () => {
    const fixture = await render();
    const said = (fixture.nativeElement.querySelector('.comment .byline') as HTMLElement).lastElementChild as HTMLElement;
    const time = visibleText(said.querySelector('time'));
    expect(time).not.toBe('');
    expect(visibleText(said)).toBe(`Ben Okafor ${time}`);
    expect(spokenText(said)).toBe(`Ben Okafor ${time}`);
  });

  it('scrolls to the comment a link names once the comments have rendered, and only then: comments read again leave the reader where they are', async () => {
    // A link from the inbox or a fresh load: the navigation ended before the item and its comments loaded, so the
    // router found no cmt_2 to scroll to. Room below the page lets the comment reach the window's top.
    document.body.style.paddingBottom = '3000px';
    try {
      TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
      const loading = TestBed.inject(ConsoleSession).load();
      http().expectOne('/v1/me').flush(me());
      await loading;
      await TestBed.inject(Router).navigateByUrl('/items/T-ihu5cyodam75#cmt_2');
      const fixture = TestBed.createComponent(Host);
      await serve(fixture, refunds);
      await settle(fixture);
      const comment = (fixture.nativeElement as HTMLElement).querySelector('li#cmt_2') as HTMLElement;
      expect(Math.round(comment.getBoundingClientRect().top)).toBe(0);
      // The reader reads on; a live event reads the item and its comments again.
      window.scrollTo(0, 0);
      TestBed.inject(LiveStream).connect();
      FakeEventSource.last!.open();
      requested.length = 0;
      FakeEventSource.last!.send('comment.added', {id: 'evt_1', type: 'io.firefly.baton.comment.added', batonposition: 1_204_913, data: {}});
      await vi.waitFor(
        async () => {
          // A new answer, as the server's always is, with the same comments.
          await serve(fixture, refunds, {'/v1/items/T-ihu5cyodam75/comments': {items: comments.map((one) => ({...one})), next_cursor: null}});
          expect(requested.some((url) => url.startsWith('/v1/items/T-ihu5cyodam75/comments'))).toBe(true);
        },
        {timeout: 5_000, interval: 50},
      );
      await settle(fixture);
      await new Promise((resolve) => requestAnimationFrame(resolve));
      expect(window.scrollY).toBe(0);
    } finally {
      document.body.style.removeProperty('padding-bottom');
      window.scrollTo(0, 0);
    }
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

  it('puts Details, Run and Changes in tabs under the header, each its own address, the current one marked', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    const tabs = [...element.querySelectorAll<HTMLAnchorElement>('nav[aria-label="Views of the item"] a')];
    expect(tabs.map((tab) => [visibleText(tab), tab.getAttribute('href'), tab.getAttribute('aria-current')])).toEqual([
      ['Details', '/items/T-ihu5cyodam75', 'page'],
      ['Run', '/items/T-ihu5cyodam75/run', null],
      ['Changes', '/items/T-ihu5cyodam75/changes', null],
    ]);
    const more = [...element.querySelectorAll<HTMLAnchorElement>('#item-more a')].find((link) => visibleText(link) === 'See its changes')!;
    expect(more.getAttribute('href')).toBe('/items/T-ihu5cyodam75/changes');
  });

  it('lists its changes in the Changes tab, newest first, each with who and why', async () => {
    const change = {at: '2026-12-21T09:00:00Z', attribution: consoleBy(lea), type: 'item.assigned', change: {via: 'assign'}, reason: {text: 'Ana has the refund contacts.', author: lea}, version: 14, entry: 'jre_1'};
    const fixture = await render(refunds, {'/v1/items/T-ihu5cyodam75/changelog': {items: [change], next_cursor: null}}, 'changes');
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('#changes-title'))).toBe('Changes to Refunds API');
    expect(visibleText(element.querySelector('.changelog li'))).toContain('“Ana has the refund contacts.”');
    expect(element.querySelector('.item-grid')).toBeNull();
    expect(visibleText(element.querySelector('header .idline'))).toBe('Feature · T-ihu5cyodam75 · In progress · Ana Ruiz · due Dec 23');
    await expectNoAxeViolations(element);
  });

  it('puts a change’s version right after its words, the comma with no gap before it', async () => {
    const change = {at: '2026-12-21T09:00:00Z', attribution: consoleBy(lea), type: 'item.assigned', change: {via: 'assign'}, reason: null, version: 14, entry: 'jre_1'};
    const fixture = await render(refunds, {'/v1/items/T-ihu5cyodam75/changelog': {items: [change], next_cursor: null}}, 'changes');
    const line = (fixture.nativeElement as HTMLElement).querySelector('.changelog li p')!;
    const words = line.querySelector('b')!.getBoundingClientRect();
    const version = line.querySelector('span')!;
    expect(visibleText(line)).toMatch(/, version 14$/);
    // The comma follows the bold words as text does; a flex gap would open 8 px before it.
    expect(Math.abs(version.getBoundingClientRect().left - words.right)).toBeLessThan(1);
  });

  it('shows the item’s latest run in the Run tab, read with the item’s own runs filter, and links its earlier runs', async () => {
    const benchmarks = run({item: 'T-ihu5cyodam75', project: 'prj_payments'});
    const older = run({id: 'run_01jfb0q4z6x8n2m4k6h8g0f2a0', item: 'T-ihu5cyodam75', project: 'prj_payments', state: 'ended', started_at: '2026-12-02T09:00:00Z'});
    const reads = {'/v1/runs': {items: [benchmarks, older], next_cursor: null}, [`/v1/runs/${benchmarks.id}`]: benchmarks, '/v1/inbox': {items: [], next_cursor: null}, '/v1/playbooks': {items: [], next_cursor: null}};
    const fixture = await render(refunds, reads, 'run');
    // The run is read after the item, then the run's own reads after the list.
    await serveUntil(fixture, reads, '.earlier');
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('bt-run-view .counts'))).toBe('3 of 6 steps done · 2 skipped');
    expect(visibleText(element.querySelector('.earlier'))).toBe('Earlier runs: Dec 2, ended');
    expect(element.querySelector('.earlier a')?.getAttribute('href')).toBe('/runs/run_01jfb0q4z6x8n2m4k6h8g0f2a0');
    // listRuns?item= answers this item's runs, newest first: the console no longer pages through the project's runs.
    const lists = requested.filter((url) => url.startsWith('/v1/runs?'));
    expect(lists.length).toBeGreaterThan(0);
    for (const url of lists) {
      const query = new URL(url, 'http://console').searchParams;
      expect(query.get('item')).toBe('T-ihu5cyodam75');
      expect(query.get('project')).toBeNull();
    }
  });

  it('says in the Run tab that the run’s playbook version was withdrawn, when and why, from that version’s record (D114)', async () => {
    const vendor = run({item: 'T-ihu5cyodam75', project: 'prj_payments', playbook: 'org:playbook/vendor-due-diligence@2', playbook_withdrawn_by: 'org:playbook/vendor-due-diligence@3'});
    const reads = {
      '/v1/runs': {items: [vendor], next_cursor: null},
      [`/v1/runs/${vendor.id}`]: vendor,
      '/v1/inbox': {items: [], next_cursor: null},
      '/v1/playbooks': {items: [{ref: 'org:playbook/vendor-due-diligence@3', namespace: 'org', name: 'vendor-due-diligence', version: 3, title: 'Vendor due diligence'}], next_cursor: null},
      '/v1/schemas/playbook/vendor-due-diligence/versions/2': {ref: 'org:playbook/vendor-due-diligence@2', namespace: 'org', kind: 'playbook', name: 'vendor-due-diligence', version: 2, title: 'Vendor due diligence', digest: 'd'.repeat(64), published_at: '2026-12-12T15:30:00Z', withdrawn_at: '2026-12-20T09:12:00Z', withdrawn_by: 'org:playbook/vendor-due-diligence@3', withdraw_reason: {text: 'Step 4 asked for no independent check.', author: {id: 'mbr_omar', display_name: 'Omar Haddad'}}},
    };
    const fixture = await render(refunds, reads, 'run');
    await serveUntil(fixture, reads, 'bt-run-view .run-withdrawn bt-authored-text');
    const line = fixture.nativeElement.querySelector('bt-run-view .run-withdrawn') as HTMLElement;
    expect(visibleText(fixture.nativeElement.querySelector('bt-run-view .run-facts'))).toMatch(/^Follows Vendor due diligence, version 2, which is withdrawn and fixed by version 3 · /);
    expect(visibleText(line.querySelector('.what'))).toBe('Withdrawn on Dec 20; this run stays on version 2, as its steps say.');
    expect(visibleText(line.querySelector('bt-authored-text'))).toContain('Step 4 asked for no independent check.');
    expect(requested.some((url) => url.startsWith('/v1/schemas/playbook/vendor-due-diligence/versions/2?') && url.includes('namespace=org'))).toBe(true);
  });

  it('says in the Run tab where each outcome of the open step leads, as the run’s steps say', async () => {
    const benchmarks = run({item: 'T-ihu5cyodam75', project: 'prj_payments'});
    const reads = {
      '/v1/runs': {items: [benchmarks], next_cursor: null},
      [`/v1/runs/${benchmarks.id}`]: benchmarks,
      '/v1/inbox': {items: [], next_cursor: null},
      '/v1/playbooks': {items: [{ref: 'baton:playbook/market-research@1', namespace: 'baton', name: 'market-research', version: 1, title: 'Market and desk research'}], next_cursor: null},
    };
    const fixture = await render(refunds, reads, 'run');
    await serveUntil(fixture, reads, 'bt-run-view #step-6 .parts p');
    const terms = [...fixture.nativeElement.querySelectorAll('#step-6 .parts dt')] as HTMLElement[];
    const closes = terms.find((term) => visibleText(term) === 'Closes as')!.nextElementSibling as HTMLElement;
    expect([...closes.querySelectorAll('p')].map((line) => visibleText(line))).toEqual(['Done, then 7. Write the report', 'Changes requested, back to 5. Extract findings with citations']);
  });

  it('reads the run again after a live event at least at that event’s journal position, so it never shows an older answer', async () => {
    const benchmarks = run({item: 'T-ihu5cyodam75', project: 'prj_payments'});
    const reads = {'/v1/runs': {items: [benchmarks], next_cursor: null}, [`/v1/runs/${benchmarks.id}`]: benchmarks, '/v1/inbox': {items: [], next_cursor: null}, '/v1/playbooks': {items: [], next_cursor: null}};
    const fixture = await render(refunds, reads, 'run');
    await serveUntil(fixture, reads, 'bt-run-view');
    TestBed.inject(LiveStream).connect();
    FakeEventSource.last!.open();
    requested.length = 0;
    FakeEventSource.last!.send('step.checkpointed', {id: 'evt_1', type: 'io.firefly.baton.step.checkpointed', batonposition: 1_204_913, data: {}});
    FakeEventSource.last!.send('step.changed', {id: 'evt_2', type: 'io.firefly.baton.step.changed', batonposition: 1_204_917, data: {}});
    // The view waits for the events to settle, then reads once: answered as soon as it asks, never after a fixed wait.
    const rereads = () => requested.filter((url) => url.startsWith(`/v1/runs/${benchmarks.id}?`) || url === `/v1/runs/${benchmarks.id}`);
    await vi.waitFor(
      async () => {
        await serve(fixture, refunds, reads);
        expect(rereads()).not.toEqual([]);
      },
      {timeout: 5_000, interval: 50},
    );
    expect(rereads()).toHaveLength(1);
    expect(positions.get(rereads()[0])).toBe('1204917');
    // The list it reads the run from is as new, too, and so are the run's results.
    expect(positions.get(requested.find((url) => url.startsWith('/v1/runs?'))!)).toBe('1204917');
    expect(positions.get(requested.find((url) => url.startsWith('/v1/results?'))!)).toBe('1204917');
  });

  it('says in Details what done still needs and where its run stands, with a link to the run', async () => {
    const benchmarks = run({item: 'T-ihu5cyodam75', project: 'prj_payments'});
    const reads = {
      '/v1/runs': {items: [benchmarks], next_cursor: null},
      [`/v1/runs/${benchmarks.id}`]: benchmarks,
      '/v1/playbooks': {items: [{ref: 'baton:playbook/market-research@1', namespace: 'baton', name: 'market-research', version: 1, title: 'Market and desk research'}], next_cursor: null},
    };
    const fixture = await render(refunds, reads);
    await serveUntil(fixture, reads, '.run-line a');
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('.done-needs'))).toBe('Done needs a passed fact check of every finding, by someone other than its author: 1 of 3.');
    const line = element.querySelector('.run-line')!;
    expect(visibleText(line.querySelector('.run-words'))).toBe('Market and desk research, version 1 · step 6 of 8, Fact check · Ben Okafor · Claude Cowork');
    expect(visibleText(line.querySelector('bt-state-chip'))).toBe('Running');
    // Its parts sit apart on one line: the label, the words, the chip and the link.
    const box = (selector: string) => line.querySelector(selector)!.getBoundingClientRect();
    expect(box('.run-words').left - box('.label').right).toBeGreaterThanOrEqual(4);
    const link = line.querySelector('a')!;
    expect(visibleText(link)).toBe('Open the run');
    expect(link.getAttribute('href')).toBe('/items/T-ihu5cyodam75/run');
    await expectNoAxeViolations(element.querySelector('.item-lines')!);
  });

  // AC-287 (in part: the board's card, its missing Approve button and a member who may not approve are read by the live board's spec): the work item leads its approver to the request
  it('ends Done needs with an open step approval: a link to the request for its approver, whose approval it waits for to anyone else', async () => {
    const at = (base: ReturnType<typeof run>, approver: typeof lea) => {
      const review = base.steps.find((one) => one.number === 8)!;
      const steps = base.steps.map((one) =>
        one.number === 6 || one.number === 7
          ? {...one, state: 'done' as const, needs: []}
          : one.number === 8
            ? {...one, state: 'running' as const, assignee: {kind: 'person' as const, member: approver, agent: null, team: null}, needs: [{type: 'approval' as const, detail: `1 approval by ${approver.display_name}`}]}
            : one,
      );
      return {run: {...base, steps, approvals_missing: [review.id]}, review};
    };
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const {run: hers, review} = at(run({item: 'T-ihu5cyodam75', project: 'prj_payments'}), lea);
    const request = {id: 'inb_step8', kind: 'approval', ref: `step:${review.id}`, project: {id: 'prj_payments', key: 'acme/payments'}, summary: 'Approve step 8 of EU fee benchmarks: Review and approve', created_at: '2026-12-21T09:31:00Z', actions: ['open']};
    const reads = (one: typeof hers, inbox: unknown[]) => ({'/v1/runs': {items: [one], next_cursor: null}, [`/v1/runs/${one.id}`]: one, '/v1/inbox': {items: inbox, next_cursor: null}, '/v1/playbooks': {items: [], next_cursor: null}});
    const fixture = await render(refunds, reads(hers, [request]));
    await serveUntil(fixture, reads(hers, [request]), '.done-needs a');
    const line = fixture.nativeElement.querySelector('.done-needs') as HTMLElement;
    expect(visibleText(line)).toBe('Done needs 1 approval by Lea Park. Waits for your approval. Open it in your inbox');
    expect(line.querySelector('a')!.getAttribute('href')).toBe('/inbox/inb_step8');
    TestBed.resetTestingModule();
    // Ana approves this one: Lea has no request in her inbox, so her line names whose approval it waits for, with no link.
    const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
    const {run: anas} = at(run({item: 'T-ihu5cyodam75', project: 'prj_payments'}), ana);
    const other = await render(refunds, reads(anas, []));
    await serveUntil(other, reads(anas, []), '.done-needs');
    const theirs = other.nativeElement.querySelector('.done-needs') as HTMLElement;
    expect(visibleText(theirs)).toBe('Done needs 1 approval by Ana Ruiz. Waits for Ana Ruiz’s approval.');
    expect(theirs.querySelector('a')).toBeNull();
  });

  it('says when the work is done in one place: an item with no criteria of its own shows its playbook’s close rule in Done when', async () => {
    const benchmarks = run({item: 'T-ihu5cyodam75', project: 'prj_payments'});
    const reads = {
      '/v1/runs': {items: [benchmarks], next_cursor: null},
      [`/v1/runs/${benchmarks.id}`]: benchmarks,
      '/v1/playbooks': {items: [{ref: 'baton:playbook/market-research@1', namespace: 'baton', name: 'market-research', version: 1, title: 'Market and desk research'}], next_cursor: null},
    };
    const fixture = await render({...refunds, criteria: []}, reads);
    await serveUntil(fixture, reads, '.run-line a');
    const element: HTMLElement = fixture.nativeElement;
    const doneWhen = element.querySelector('section[aria-labelledby="criteria-title"]')!;
    expect(visibleText(doneWhen)).not.toContain('No criteria written yet');
    expect([...doneWhen.querySelectorAll('.criteria li')].map((one) => visibleText(one))).toEqual(['A passed fact check of every finding, by someone other than its author: 1 of 3']);
    expect(doneWhen.querySelector('.criteria li .vh')?.textContent?.trim()).toBe('Not done:');
    expect(visibleText(doneWhen.querySelector('.criteria-done'))).toBe('From its run’s playbook, Market and desk research');
    // Done appears once: the line above the tabs no longer repeats it.
    expect(element.querySelector('.done-needs')).toBeNull();
    expect(element.querySelector('.run-line')).not.toBeNull();
    await expectNoAxeViolations(doneWhen as HTMLElement);
  });

  it('says how a run starts in the Run tab of an item with none, with the command its type’s playbook takes', async () => {
    const research = {...refunds, type: 'research'};
    const reads = {
      '/v1/runs': {items: [], next_cursor: null},
      '/v1/item-types': [{key: 'research', name: 'Research', procedure: 'baton:playbook/market-research@1'}],
      '/v1/playbooks': {items: [{ref: 'baton:playbook/market-research@1', namespace: 'baton', name: 'market-research', version: 1, title: 'Market and desk research'}], next_cursor: null},
    };
    const fixture = await render(research, reads, 'run');
    for (let pass = 0; pass < 6 && !fixture.nativeElement.querySelector('bt-command'); pass++) await serve(fixture, research, reads);
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('bt-empty h2, bt-empty h3'))).toBe('How a run starts');
    expect(visibleText(element.querySelector('bt-empty p'))).toBe('This item’s run starts when someone starts it: ask your agent, or run the command. It follows Market and desk research, version 1.');
    expect(element.querySelector('bt-command code')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('baton playbook start market-research --project acme/payments --item T-ihu5cyodam75');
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
