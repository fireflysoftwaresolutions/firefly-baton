import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {Router} from '@angular/router';
import {type TestRequest} from '@angular/common/http/testing';
import {page, userEvent} from 'vitest/browser';
import {Toasts, type Lesson, type Member} from 'baton-ui';
import {expectNoAxeViolations, spokenText, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {LessonsPage} from './lessons';

const person = (id: string, name: string): Member => ({id, kind: 'person', status: 'active', org_role: 'member', display_name: name, version: 1});
const placeholder: Member = {id: 'mbr_placeholder', kind: 'placeholder', status: 'active', org_role: 'member', display_name: 'ana@old-mac', created_at: '2026-12-21T08:00:00Z', version: 1};
const members = [person('mbr_ben', 'Ben Okafor'), person('mbr_cara', 'Cara Lind'), placeholder];

const lesson = (id: string, title: string, extra: Partial<Lesson>): Lesson => ({
  id,
  scope: {kind: 'project', project: 'prj_payments'},
  title,
  kind: 'pitfall',
  severity: 'medium',
  status: 'open',
  occurrences: 1,
  anchors: {files: ['src/api/**'], commands: ['pytest']},
  first_seen: '2026-12-20',
  last_seen: '2026-12-20',
  shared: false,
  version: 1,
  ...extra,
});
const ben = lesson('L-ben0refund01', 'Run the refund tests with the ledger fixture loaded.', {recorded_by: 'mbr_ben', recorded_trust: 'mcp_device'});
const cara = lesson('L-cara0round01', 'src/ledger/rounding.py rounds half to even.', {recorded_by: 'mbr_cara', recorded_trust: 'mcp_device', anchors: {files: ['src/ledger/**']}, first_seen: '2026-12-19'});
const imported = (index: number) =>
  lesson(`L-imp${String(index).padStart(8, '0')}`, 'Load the ledger fixture before the refund tests.', {recorded_by: placeholder.id, recorded_trust: 'imported', imported: true, author_label: 'ana@old-mac', first_seen: '2026-11-03'});

interface World {
  agents: Lesson[];
  imported: number;
  /** The next bulk confirmation answers 409 selection-changed with this count. */
  changedTo?: number;
  confirmRefusal?: {status: number; current: Lesson};
  /** The next confirmation of one lesson fails with this problem. */
  confirmFails?: {type: string; title: string; status: number; instance?: string};
  posts: {url: string; body: unknown}[];
}

function list(world: World, request: TestRequest['request']): {items: Lesson[]; next_cursor: string | null; total: number} {
  const trust = request.params.get('recorded_trust');
  const by = request.params.get('recorded_by');
  const all = [...(trust === 'imported' ? [] : world.agents), ...Array.from({length: world.imported}, (_, index) => imported(index))].filter(
    (one) => (!trust || one.recorded_trust === trust) && (!by || one.recorded_by === by),
  );
  const offset = Number(request.params.get('cursor') ?? 0);
  const limit = Number(request.params.get('limit') ?? 50);
  return {items: all.slice(offset, offset + limit), next_cursor: offset + limit < all.length ? String(offset + limit) : null, total: all.length};
}

async function serve(fixture: ComponentFixture<LessonsPage>, world: World): Promise<void> {
  for (let round = 0; round < 10; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      if (request.request.method === 'POST') world.posts.push({url, body: request.request.body});
      if (url === '/v1/lessons') request.flush(list(world, request.request));
      else if (url === '/v1/members') request.flush({items: members, next_cursor: null});
      else if (url === '/v1/teams/team_payments') request.flush({id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [1, 2, 3, 4].map((n) => ({member: {id: `m${n}`, display_name: `M${n}`}, role: 'member'}))});
      else if (url === '/v1/lessons:confirm') {
        const expected = (request.request.body as {expected_count: number}).expected_count;
        if (world.changedTo !== undefined && world.changedTo !== expected) {
          request.flush({type: 'https://baton.firefly.dev/problems/selection-changed', title: 'selection changed', status: 409, current_count: world.changedTo}, {status: 409, statusText: 'Conflict'});
        } else {
          world.imported = 0;
          request.flush({confirmed: expected});
        }
      } else if (/^\/v1\/lessons\/[^/]+:confirm$/.test(url)) {
        const id = url.split('/')[3].replace(':confirm', '');
        if (world.confirmFails) {
          request.flush(world.confirmFails, {status: world.confirmFails.status, statusText: 'Error'});
        } else if (world.confirmRefusal) {
          request.flush({type: 'https://baton.firefly.dev/problems/stale-version', title: 'stale', status: world.confirmRefusal.status}, {status: world.confirmRefusal.status, statusText: 'Precondition Failed'});
        } else {
          world.agents = world.agents.filter((one) => one.id !== id);
          request.flush({...world.agents.find((one) => one.id === id), shared: true});
        }
      } else if (/^\/v1\/lessons\/[^/:]+$/.test(url) && world.confirmRefusal) request.flush(world.confirmRefusal.current);
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(world: World, options: {role?: 'admin' | 'auditor'; view?: string} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me(options.role ?? 'admin'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/payments', 'Payments', options.role === 'auditor' ? {your_role: 'viewer'} : {})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(LessonsPage);
  fixture.componentRef.setInput('org', 'acme');
  fixture.componentRef.setInput('project', 'payments');
  if (options.view) fixture.componentRef.setInput('view', options.view);
  await serve(fixture, world);
  const element: HTMLElement = fixture.nativeElement;
  return {fixture, element, article: (name: string) => [...element.querySelectorAll('article')].find((one) => visibleText(one.querySelector('.by')) === name) ?? null};
}

describe('LessonsPage', () => {
  describe('on a phone', () => {
    afterEach(async () => page.viewport(1440, 900));

    it('paints the context line at its final height and the followed lessons only under the list, so nothing moves as it loads', async () => {
      await page.viewport(390, 844);
      TestBed.configureTestingModule({providers: consoleProviders()});
      const signedIn = TestBed.inject(ConsoleSession).load();
      answer('/v1/me', me('admin'));
      await signedIn;
      const loaded = TestBed.inject(Projects).load();
      answer('/v1/projects', {items: [project('acme/payments', 'Payments')], next_cursor: null});
      await loaded;
      const fixture = TestBed.createComponent(LessonsPage);
      fixture.componentRef.setInput('org', 'acme');
      fixture.componentRef.setInput('project', 'payments');
      const element: HTMLElement = fixture.nativeElement;
      // The page's width on a 390 px phone, inside its 16 px margins.
      element.style.cssText = 'display:block;width:358px';
      await fixture.whenStable();
      const context = () => element.querySelector<HTMLElement>('.answer')!.getBoundingClientRect().height;
      const before = context();
      const world: World = {agents: [ben, cara], imported: 2400, posts: []};
      // The counts answer first; then what its agents follow answers before the list does.
      http()
        .match((one) => one.url === '/v1/lessons' && one.params.get('limit') === '1')
        .forEach((request) => request.flush(list(world, request.request)));
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
      const followed = http().match((one) => one.url === '/v1/lessons' && one.params.get('shared') === 'true');
      expect(followed.length).toBe(1);
      followed[0].flush({items: [], next_cursor: null, total: 0});
      await new Promise((resolve) => setTimeout(resolve));
      await fixture.whenStable();
      // It waits to appear under the list, instead of showing under the skeleton and being pushed down.
      expect(element.querySelector('.lessons-followed')).toBeNull();
      await serve(fixture, world);
      expect(visibleText(element.querySelector('.answer'))).toBe('2,402 lessons wait for confirmation; 2,400 came from the import');
      expect(context()).toBe(before);
      expect(element.querySelector('.lessons-followed')).not.toBeNull();
    });
  });

  it('answers who each lesson reaches today and puts the consequence before the button', async () => {
    const {element, article} = await render({agents: [ben, cara], imported: 3, posts: []});
    expect(visibleText(element.querySelector('.answer'))).toBe('5 lessons wait for confirmation; 3 came from the import');
    expect([...element.querySelectorAll('.author-filter option')].map((option) => option.textContent?.trim())).toEqual(['Every author', 'ana@old-mac', 'Ben Okafor', 'Cara Lind']);
    const row = article('Ben Okafor’s agent wrote · Dec 20')!;
    expect(row.getAttribute('aria-labelledby')).toBe(row.querySelector('.by')!.id);
    expect(visibleText(row.querySelector('.when'))).toBe('When an agent touches src/api/** or runs pytest');
    expect([...row.querySelectorAll('.when .key')].map((key) => key.textContent)).toEqual(['src/api/**', 'pytest']);
    const button = row.querySelector('button')!;
    expect(spokenText(button)).toBe('Confirm lesson');
    // The consequence is the button's description: who the lesson reaches once confirmed, and who until then.
    const description = element.querySelector(`#${button.getAttribute('aria-describedby')}`)!;
    expect(description.textContent!.replace(/\s+/g, ' ').trim()).toBe('Once confirmed, the agents of everyone in Payments get this lesson when they touch src/api/** or run pytest. Until then only Ben Okafor’s agents get it.');
    // An imported row says once, on its author line, that it reaches no one yet; the whole sentence is its description.
    const placeholderRow = article('ana@old-mac wrote, imported today · reaches no one yet')!;
    expect(visibleText(placeholderRow.querySelector('.said'))).not.toContain('Its author is a placeholder');
    const said = element.querySelector(`#${placeholderRow.getAttribute('aria-describedby')}`)!;
    expect(said.textContent!.replace(/\s+/g, ' ').trim()).toMatch(/^Its author is a placeholder from the devkit import, so it reaches no one yet\. Once confirmed, /);
    expect(row.getAttribute('aria-describedby')).toBeNull();
    expect(visibleText(placeholderRow.querySelector('.actions'))).toBe('Confirm');
    // One line above the list says what the import holds back, instead of a button on each of its rows.
    const line = element.querySelector('.import-line')!;
    expect(line.compareDocumentPosition(element.querySelector('.lessons')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(visibleText(line.querySelector('p'))).toBe('3 lessons imported for ana@old-mac reach no one until the placeholder is merged.');
    expect([...line.querySelectorAll('button, a')].map((control) => [visibleText(control), control.getAttribute('href')])).toEqual([
      ['See all 3', null],
      ['Merge in People', '/org/people'],
    ]);
    await expectNoAxeViolations(element);
  });

  it('opens the import’s lessons from the import line', async () => {
    const {fixture, element} = await render({agents: [ben], imported: 3, posts: []});
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    await userEvent.click(element.querySelector('.import-line button')!);
    await fixture.whenStable();
    expect(navigate).toHaveBeenCalledWith([], {queryParams: {view: 'imported', author: 'mbr_placeholder'}, queryParamsHandling: 'merge'});
  });

  it('confirms one lesson at once, and the row leaves the list', async () => {
    const world: World = {agents: [ben, cara], imported: 0, posts: []};
    const {fixture, element, article} = await render(world);
    await userEvent.click(article('Ben Okafor’s agent wrote · Dec 20')!.querySelector('button')!);
    await serve(fixture, world);
    expect(world.posts).toEqual([{url: '/v1/lessons/L-ben0refund01:confirm', body: {base_version: 1}}]);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Confirmed. The agents of everyone in Payments get it when they touch src/api/** or run pytest.');
    expect(article('Ben Okafor’s agent wrote · Dec 20')).toBeNull();
    expect(visibleText(element.querySelector('.answer'))).toBe('1 lesson waits for confirmation');
  });

  it('keeps keyboard focus on a lesson’s Confirm while baton confirms it, sends it once, and keeps focus there after a failure', async () => {
    const world: World = {agents: [ben, cara], imported: 0, posts: [], confirmFails: {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Unavailable', status: 503}};
    const {fixture, article} = await render(world);
    const confirm = article('Ben Okafor’s agent wrote · Dec 20')!.querySelector<HTMLButtonElement>('.actions button')!;
    confirm.focus();
    await userEvent.keyboard('{Enter}');
    await vi.waitFor(() => expect(confirm.textContent).toContain('Confirming…'));
    expect(confirm.getAttribute('aria-disabled')).toBe('true');
    expect(document.activeElement).toBe(confirm);
    await userEvent.keyboard('{Enter}');
    await serve(fixture, world);
    expect(world.posts.filter((post) => post.url.endsWith(':confirm'))).toHaveLength(1);
    expect(visibleText(article('Ben Okafor’s agent wrote · Dec 20')!.querySelector('[role=alert]'))).toBe('baton is read-only right now. Your change was not saved; try again in a moment.');
    expect(document.activeElement).toBe(confirm);
    expect(confirm.hasAttribute('aria-disabled')).toBe(false);
  });

  it('moves keyboard focus to the next lesson’s Confirm when the confirmed row leaves the list', async () => {
    const world: World = {agents: [ben, cara], imported: 0, posts: []};
    const {fixture, article} = await render(world);
    article('Ben Okafor’s agent wrote · Dec 20')!.querySelector<HTMLButtonElement>('.actions button')!.focus();
    await userEvent.keyboard('{Enter}');
    await serve(fixture, world);
    expect(article('Ben Okafor’s agent wrote · Dec 20')).toBeNull();
    expect(document.activeElement).toBe(article('Cara Lind’s agent wrote · Dec 19')!.querySelector('.actions button'));
  });

  it('moves keyboard focus to the lesson before when the last row leaves, and to the page’s heading when none is left', async () => {
    const world: World = {agents: [ben, cara], imported: 0, posts: []};
    const {fixture, element, article} = await render(world);
    article('Cara Lind’s agent wrote · Dec 19')!.querySelector<HTMLButtonElement>('.actions button')!.focus();
    await userEvent.keyboard('{Enter}');
    await serve(fixture, world);
    const before = article('Ben Okafor’s agent wrote · Dec 20')!.querySelector('.actions button');
    expect(document.activeElement).toBe(before);
    await userEvent.keyboard('{Enter}');
    await serve(fixture, world);
    expect(document.activeElement).toBe(element.querySelector('h1'));
  });

  it('says who confirmed a lesson first', async () => {
    const world: World = {agents: [cara], imported: 0, posts: [], confirmRefusal: {status: 412, current: {...cara, shared: true, confirmed_by: 'mbr_ben', confirmed_at: '2026-12-21T09:40:00Z', version: 2}}};
    const {fixture, article} = await render(world);
    await userEvent.click(article('Cara Lind’s agent wrote · Dec 19')!.querySelector('button')!);
    await serve(fixture, world);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Ben Okafor confirmed this at 10:40.');
    expect(article('Cara Lind’s agent wrote · Dec 19')).toBeNull();
  });

  it('offers Copy details in the row when a confirmation fails with an error the console has no sentence for', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const world: World = {agents: [ben], imported: 0, posts: [], confirmFails: {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-3f1a9c7e20d4b856'}};
    const {fixture, article} = await render(world);
    const row = article('Ben Okafor’s agent wrote · Dec 20')!;
    await userEvent.click(row.querySelector('button')!);
    await serve(fixture, world);
    const alert = row.querySelector<HTMLElement>('[role=alert]')!;
    expect(visibleText(alert)).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...row.querySelectorAll('button')].find((button) => visibleText(button) === 'Copy details')!;
    expect(copy.classList.contains('quiet')).toBe(true);
    expect(alert.contains(copy)).toBe(false);
    copy.click();
    await fixture.whenStable();
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-3f1a9c7e20d4b856$/);
  });

  // AC-185: the confirm dialog states the count before it runs; the confirmer, the rest's ask and the auditor's refusal
  // are the server's lesson-ask test
  it('confirms a filtered set with the count the server had, and recounts when lessons arrive', async () => {
    const world: World = {agents: [ben], imported: 3, posts: [], changedTo: 5};
    const {fixture, element} = await render(world, {view: 'imported'});
    expect(visibleText(element.querySelector('.answer'))).toBe('3 imported lessons by ana@old-mac match these filters.');
    expect(visibleText(element.querySelector('.setbar h2'))).toBe('3 lessons imported today, all by ana@old-mac, a placeholder from the devkit import.');
    await userEvent.click(element.querySelector<HTMLButtonElement>('.page-actions .btn.primary')!);
    const dialog = element.querySelector('dialog')!;
    expect(visibleText(dialog.querySelector('h1'))).toBe('Confirm 3 imported lessons by ana@old-mac?');
    expect([...dialog.querySelectorAll('li')].map((item) => visibleText(item))).toEqual([
      'The agents of everyone in Payments (4 people) get each lesson when their work matches its anchors.',
      'Each keeps its author, and the journal records you as the one who confirmed it.',
      'Merging ana@old-mac into a member later changes the author they show, not their confirmation.',
    ]);
    await userEvent.click(dialog.querySelector<HTMLButtonElement>('button[type=submit]')!);
    await serve(fixture, world);
    expect(world.posts[0]).toEqual({url: '/v1/lessons:confirm', body: {project: 'prj_payments', recorded_trust: 'imported', expected_count: 3}});
    expect(visibleText(dialog.querySelector('[role=status]'))).toBe('5 lessons match now (2 more arrived). Confirm all 5?');
    expect(visibleText(dialog.querySelector('button[type=submit]'))).toBe('Confirm 5 lessons');
    await userEvent.click(dialog.querySelector<HTMLButtonElement>('button[type=submit]')!);
    await serve(fixture, world);
    expect((world.posts[1].body as {expected_count: number}).expected_count).toBe(5);
    expect(TestBed.inject(Toasts).message()?.text).toBe('Confirmed 5 lessons. The agents in Payments get them from their next call.');
  });

  it('lets auditors read what waits, with no buttons', async () => {
    const {element} = await render({agents: [ben], imported: 2, posts: []}, {role: 'auditor'});
    expect(visibleText(element.querySelector('bt-banner'))).toBe('Contributors and maintainers of Payments confirm lessons. As an auditor you can read what waits; confirming is not part of your role.');
    expect(element.querySelectorAll('article').length).toBe(3);
    expect([...element.querySelectorAll('button')].map((button) => visibleText(button)).filter((text) => text.startsWith('Confirm'))).toEqual([]);
    await expectNoAxeViolations(element);
  });

  it('says what waits here when nothing does', async () => {
    const {element} = await render({agents: [], imported: 0, posts: []});
    expect(visibleText(element.querySelector('.answer'))).toBe('No lessons wait for confirmation in Payments.');
    expect(visibleText(element.querySelector('bt-empty'))).toContain(
      'Lessons an agent writes, and lessons imported from someone other than the importer, wait here until a contributor or maintainer of Payments confirms them.',
    );
    // What its agents follow says none is confirmed yet, inside the card's padding like its header.
    const followed = element.querySelector('.lessons-followed')!;
    const none = followed.querySelector(':scope > p')!;
    expect(visibleText(none)).toContain('No lesson of Payments is confirmed yet');
    const text = document.createRange();
    text.selectNodeContents(none);
    expect(Math.round(text.getBoundingClientRect().left)).toBe(Math.round(followed.querySelector('header .t')!.getBoundingClientRect().left));
  });
});
