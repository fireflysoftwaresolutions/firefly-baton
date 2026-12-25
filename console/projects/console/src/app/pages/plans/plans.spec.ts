import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {Plan, PlanWork} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {FakeEventSource, consoleProviders, http, project} from '../../../testing/console-testing';
import {PlansPage} from './plans';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const plan = (id: string, title: string, extra: Partial<Plan> = {}): Plan => ({
  id,
  kind: 'plan',
  project: 'prj_eu',
  title,
  state: 'approved',
  version: 4,
  sha256: '9a7def9e1c2b3a4d',
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-21T08:40:00Z',
  owner: lea,
  ...extra,
});
const launch = plan('P-launch', 'EU fee launch plan', {approved_version: 4, uuid: 'pln_launch'});
const research = plan('P-research', 'Market and desk research, EU', {state: 'draft', owner: ana, updated_at: '2026-12-20T15:00:00Z', uuid: 'pln_research'});
const notes = plan('P-notes', 'Launch notes', {kind: 'doc', state: null, owner: null, updated_at: '2026-12-18T11:00:00Z'});
const unit = (id: string, responsible: boolean) => ({unit: `item:${id}`, kind: 'item', id, title: id, state: 'ready', run: null as string | null, responsible: responsible ? {kind: 'person', member: ana, team: null, agent: null} : null});
const step = (id: string, run: string, responsible: boolean) => ({...unit(id, responsible), unit: `step:${id}`, kind: 'step', run});
const work = (units: ReturnType<typeof unit>[]) => ({units, runs: [...new Set(units.flatMap((one) => (one.run ? [one.run] : [])))], totals: {load: []}}) as unknown as PlanWork;

/** Every URL the page asked for, in order, and the page last rendered. */
let requested: string[] = [];
let shown: {whenStable(): Promise<unknown>};

async function render(plans: Plan[], resets: Record<string, number> = {}) {
  requested = [];
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [{...project('acme/eu-fee-launch', 'EU fee launch'), id: 'prj_eu'}], next_cursor: null});
  await loading;
  @Component({imports: [PlansPage], template: `<bt-plans-page org="acme" project="eu-fee-launch" />`})
  class Host {}
  const fixture = TestBed.createComponent(Host);
  shown = fixture;
  await serve(fixture, plans, resets);
  return fixture.nativeElement as HTMLElement;
}

/**
 * Answers what the page asks: the plans, each plan's work, and each draft's revisions, with a reset where `resets` names
 * one; `answers` answers a URL in place of these.
 */
async function serve(fixture: {whenStable(): Promise<unknown>}, plans: Plan[], resets: Record<string, number> = {}, answers: Record<string, unknown> = {}) {
  for (let round = 0; round < 6; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      requested.push(url);
      if (url in answers) request.flush(answers[url] as object);
      else if (url === '/v1/plans') request.flush({items: plans, next_cursor: null});
      else if (url === '/v1/plans/P-launch/work') request.flush(work([unit('A', true), unit('B', false), unit('C', true), unit('D', false)]));
      else if (url === '/v1/plans/P-research/work') request.flush(work([unit('E', true), step('stp_e2', 'run_research', true)]));
      else if (/^\/v1\/plans\/P-[a-z]+\/revisions$/.test(url)) {
        const id = url.split('/')[3];
        request.flush({items: resets[id] ? [{version: 4, sha256: '4a7d', body_changed: true, approval_reset_from: resets[id], reason: {text: 'Add Benelux', author: ana}, attribution: {member: ana, agent: null, device: null, session: null, trust: 'console', at: '2026-12-20T15:00:00Z'}, created_at: '2026-12-20T15:00:00Z'}] : [], next_cursor: null});
      }
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

describe('PlansPage', () => {
  it('lists each plan with its state, owner and whether everyone has their part', async () => {
    const element = await render([launch, research, notes]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('3 plans in EU fee launch; 1 has work with nobody on it');
    const rows = [...element.querySelectorAll('.plans .row-item')] as HTMLElement[];
    expect(rows.map((row) => [...row.querySelectorAll('.cell')].slice(0, 4).map((cell) => visibleText((cell.querySelector('.trunc, .row-link') ?? cell) as HTMLElement)))).toEqual([
      ['EU fee launch plan', 'Approved', 'Lea Park', '2 of 4 with nobody'],
      ['Market and desk research, EU', 'Draft', 'Ana Ruiz', 'Everyone has their part'],
      ['Launch notes', 'Doc', 'No owner, a document', 'A document holds no work'],
    ]);
    expect(rows[0].querySelector('.warn-text')).not.toBeNull();
    await expectNoAxeViolations(element);
  });

  // AC-101: the server clears a draft's approved version when a revision resets its approval, so the list reads it from
  // the draft's revisions, as the plan tab does.
  it('names a draft whose approval a revision reset as a draft again', async () => {
    const element = await render([research, notes], {'P-research': 2});
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 plans in EU fee launch; Market and desk research, EU is a draft again');
  });

  it('reads a draft’s revisions once, and again only when a live change gives the draft a new version', async () => {
    const reset = {'P-research': 2};
    const element = await render([research, notes], reset);
    const revisionReads = () => requested.filter((url) => url.endsWith('/revisions'));
    expect(revisionReads()).toEqual(['/v1/plans/P-research/revisions']);
    TestBed.inject(LiveStream).connect();
    FakeEventSource.last!.open();
    requested = [];
    // Work moving under the plans changes their coverage, never a draft's revisions.
    FakeEventSource.last!.send('item.transitioned', {id: 'evt_1', type: 'io.firefly.baton.item.transitioned', batonposition: 1_204_913, data: {}});
    FakeEventSource.last!.send('distribution.applied', {id: 'evt_2', type: 'io.firefly.baton.distribution.applied', batonposition: 1_204_914, data: {}});
    await vi.waitFor(
      async () => {
        await serve(shown, [research, notes], reset);
        expect(requested).toContain('/v1/plans');
      },
      {timeout: 5_000, interval: 50},
    );
    expect(revisionReads()).toEqual([]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('2 plans in EU fee launch; Market and desk research, EU is a draft again');
    // A revision of the draft gives it a new version: its revisions are read again, once.
    requested = [];
    FakeEventSource.last!.send('plan.revised', {id: 'evt_3', type: 'io.firefly.baton.plan.revised', batonposition: 1_204_920, data: {version: 5}});
    const revised = {...research, version: 5};
    await vi.waitFor(
      async () => {
        await serve(shown, [revised, notes], reset);
        expect(requested).toContain('/v1/plans');
      },
      {timeout: 5_000, interval: 50},
    );
    expect(revisionReads()).toEqual(['/v1/plans/P-research/revisions']);
  });

  /**
   * Sends live changes as the stream sends them (the subject, and the payload under data with its ids as TypeIDs), then
   * answers what the page asks once its 400 ms pause is over; `requested` holds those requests only.
   */
  async function liveChanges(changes: readonly (readonly [string, string, Record<string, unknown>?])[], plans: Plan[], answers: Record<string, unknown> = {}) {
    requested = [];
    for (const [type, subject, payload] of changes) send(type, subject, payload);
    await vi.waitFor(
      async () => {
        await serve(shown, plans, {}, answers);
        expect(requested).toContain('/v1/plans');
      },
      {timeout: 5_000, interval: 50},
    );
    await serve(shown, plans, {}, answers);
  }
  function send(type: string, subject: string, payload: Record<string, unknown> = {}) {
    if (!FakeEventSource.last || FakeEventSource.last.readyState !== 1) {
      TestBed.inject(LiveStream).connect();
      FakeEventSource.last!.open();
    }
    FakeEventSource.last!.send(type, {id: `evt_${type}`, type: `io.firefly.baton.${type}`, subject, batonposition: 1_204_930, data: {payload, attribution: {}, texts: []}});
  }
  /** Takes the page's request for `url` off the queue once it asks, to answer it later, as a slow server would. */
  async function hold(url: string): Promise<TestRequest> {
    let held: TestRequest | undefined;
    await vi.waitFor(
      () => {
        held ??= http().match((request) => request.url === url)[0];
        expect(held, url).toBeDefined();
      },
      {timeout: 5_000, interval: 20},
    );
    return held!;
  }
  const workReads = () => requested.filter((url) => url.endsWith('/work'));
  const whoDoesWhat = (element: HTMLElement) => [...element.querySelectorAll('.plans .row-item .cell[data-label="Who does what"]')].map((cell) => visibleText(cell as HTMLElement));

  it('reads again only the work of the plan a live change names, shows its fresh numbers, and keeps the others’ answers', async () => {
    const element = await render([launch, research, notes]);
    expect(whoDoesWhat(element)).toEqual(['2 of 4 with nobody', 'Everyone has their part', 'A document holds no work']);
    // A distribution gave B and D their people; the research plan would read as uncovered, were it read again.
    await liveChanges([['distribution.applied', 'plan:pln_launch', {distribution: 'dst_01jfb0', units: 2}]], [launch, research, notes], {
      '/v1/plans/P-launch/work': work([unit('A', true), unit('B', true), unit('C', true), unit('D', true)]),
      '/v1/plans/P-research/work': work([unit('E', false)]),
    });
    expect(workReads()).toEqual(['/v1/plans/P-launch/work']);
    expect(whoDoesWhat(element)).toEqual(['Everyone has their part', 'Everyone has their part', 'A document holds no work']);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('3 plans in EU fee launch');
  });

  it('finds the one plan a run’s start or a step’s change concerns, by the run and step its work lists', async () => {
    await render([launch, research, notes]);
    for (const [type, subject, payload, read] of [
      ['run.started', 'run:run_01new', {plan: 'pln_launch', steps: 3}, '/v1/plans/P-launch/work'],
      ['step.transitioned', 'step:stp_e2', {from: 'ready', to: 'running'}, '/v1/plans/P-research/work'],
      ['step.added', 'step:stp_e3', {run: 'run_research', number: 3}, '/v1/plans/P-research/work'],
    ] as const) {
      await liveChanges([[type, subject, payload]], [launch, research, notes]);
      expect(workReads(), type).toEqual([read]);
    }
  });

  it('asks again at the next live change for a plan whose work did not answer, once at a time', async () => {
    // The page reads no work of the operations plan at first: its server answers 404.
    const operations = plan('P-ops', 'Operations runbook review', {uuid: 'pln_ops', updated_at: '2026-12-19T10:00:00Z'});
    const element = await render([launch, research, operations]);
    expect(whoDoesWhat(element)[2]).toBe('Not counted yet');
    send('distribution.applied', 'plan:pln_launch');
    (await hold('/v1/plans')).flush({items: [launch, research, operations], next_cursor: null});
    const operationsRead = await hold('/v1/plans/P-ops/work');
    (await hold('/v1/plans/P-launch/work')).flush(work([unit('A', true), unit('B', false), unit('C', true), unit('D', false)]));
    // While its read is still out, a change to another plan does not ask for it again.
    await liveChanges([['distribution.applied', 'plan:pln_research']], [launch, research, operations]);
    expect(workReads()).toEqual(['/v1/plans/P-research/work']);
    operationsRead.flush(work([unit('O', false)]));
    await serve(shown, [launch, research, operations]);
    expect(whoDoesWhat(element)[2]).toBe('1 of 1 with nobody');
  });

  it('keeps a plan’s newest numbers when an older answer of its work arrives after them', async () => {
    const element = await render([launch, research, notes]);
    send('distribution.applied', 'plan:pln_launch');
    (await hold('/v1/plans')).flush({items: [launch, research, notes], next_cursor: null});
    const older = await hold('/v1/plans/P-launch/work');
    await liveChanges([['item.assigned', 'item:itm_01b']], [launch, research, notes], {
      '/v1/items/itm_01b': {id: 'B', uuid: 'itm_01b', title: 'B', plan: {id: 'P-launch', title: 'EU fee launch plan'}},
      '/v1/plans/P-launch/work': work([unit('A', true), unit('B', true), unit('C', true), unit('D', true)]),
    });
    older.flush(work([unit('A', true), unit('B', false), unit('C', true), unit('D', false)]));
    await serve(shown, [launch, research, notes]);
    expect(whoDoesWhat(element)[0]).toBe('Everyone has their part');
  });

  it('counts no work of a plan that was superseded while its work was being read', async () => {
    const element = await render([launch, research, notes]);
    send('distribution.applied', 'plan:pln_launch');
    (await hold('/v1/plans')).flush({items: [launch, research, notes], next_cursor: null});
    const late = await hold('/v1/plans/P-launch/work');
    const superseded = {...launch, state: 'superseded' as const, superseded_by: 'P-research'};
    await liveChanges([['plan.superseded', 'plan:pln_launch']], [superseded, research, notes]);
    late.flush(work([unit('A', true), unit('B', false), unit('C', true), unit('D', false)]));
    await serve(shown, [superseded, research, notes]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('3 plans in EU fee launch');
  });

  it('reads the work of each plan a move of work touches: the plan it left, and the plan a superseded one moved it to', async () => {
    await render([launch, research, notes]);
    await liveChanges([['plan.work_added', 'plan:pln_research', {items: ['itm_01x'], runs: [], moved_from: [{item: 'itm_01x', plan: 'pln_launch'}]}]], [launch, research, notes]);
    expect(workReads()).toEqual(['/v1/plans/P-launch/work', '/v1/plans/P-research/work']);
    // The superseded plan's event names the plan that took its work by uuid only; the list names it as its successor.
    const superseded = {...launch, state: 'superseded' as const, superseded_by: 'P-research'};
    await liveChanges([['plan.superseded', 'plan:pln_launch', {by: '0193e2b0-0c11-7a00-9b1e-0f0e0d0c0b0a', moved_items: [], moved_runs: []}]], [superseded, research, notes]);
    expect(workReads()).toEqual(['/v1/plans/P-research/work']);
  });

  it('reads an item it has not seen once to find its plan, then only that plan’s work at each change to it', async () => {
    await render([launch, research, notes]);
    const answers = {
      '/v1/items/itm_01b': {id: 'B', uuid: 'itm_01b', title: 'B', plan: {id: 'P-launch', title: 'EU fee launch plan'}},
      '/v1/items/itm_01f': {id: 'F', uuid: 'itm_01f', title: 'F', plan: {id: 'P-research', title: 'Market and desk research, EU'}},
    };
    const reads = () => requested.filter((url) => url.startsWith('/v1/items/') || url.endsWith('/work'));
    await liveChanges([['item.assigned', 'item:itm_01b', {version: 3, to_member: 'mbr_ana'}]], [launch, research, notes], answers);
    expect(reads()).toEqual(['/v1/items/itm_01b', '/v1/plans/P-launch/work']);
    await liveChanges([['item.transitioned', 'item:itm_01b', {version: 4, from: 'ready', to: 'in_progress'}]], [launch, research, notes], answers);
    expect(reads()).toEqual(['/v1/plans/P-launch/work']);
    // A new item names its plan nowhere in its event: its own read does.
    await liveChanges([['item.created', 'item:itm_01f', {human_id: 'F', type: 'task', state: 'ready'}]], [launch, research, notes], answers);
    expect(reads()).toEqual(['/v1/items/itm_01f', '/v1/plans/P-research/work']);
  });

  it('reads every plan’s work once, and no item, when more new items arrive at once than there are plans', async () => {
    await render([launch, research, notes]);
    await liveChanges(
      [
        ['item.created', 'item:itm_01g', {human_id: 'G', type: 'task', state: 'ready'}],
        ['item.created', 'item:itm_01h', {human_id: 'H', type: 'task', state: 'ready'}],
      ],
      [launch, research, notes],
    );
    expect(requested.filter((url) => url.startsWith('/v1/items/'))).toEqual([]);
    expect(workReads().sort()).toEqual(['/v1/plans/P-launch/work', '/v1/plans/P-research/work']);
  });

  it('shows each plan’s last change whole, the month included, at 1440 px', async () => {
    const element = await render([launch, research, notes]);
    // The list as wide as it is beside the sidebar in a window 1440 px wide.
    element.style.cssText = 'display:block;width:1134px';
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const changed = [...element.querySelectorAll<HTMLElement>('.plans .row-item .cell[data-label=Changed]')];
    expect(changed.map((cell) => visibleText(cell))).toEqual(['09:40', 'Dec 20, 16:00', 'Dec 18, 12:00']);
    const clipped = changed.filter((cell) => {
      const time = cell.querySelector('time')!.getBoundingClientRect();
      const box = cell.getBoundingClientRect();
      return time.left < box.left - 0.5 || time.right > box.right + 0.5;
    });
    expect(clipped.map((cell) => visibleText(cell))).toEqual([]);
  });

  it('opens a plan on its Who does what, and a document on its text', async () => {
    const element = await render([launch, notes]);
    const links = [...element.querySelectorAll('.plans a.row-link')].map((link) => link.getAttribute('href'));
    expect(links).toEqual(['/plans/P-launch', '/plans/P-notes/text']);
  });

  it('leads the empty state with writing a plan with your agent and baton, devkit as one way', async () => {
    const element = await render([]);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('EU fee launch has no plans yet');
    expect(visibleText(element.querySelector('.empty h2'))).toBe('Write the first plan');
    expect(visibleText(element.querySelector('.empty p'))).toContain('Ask your agent to write one with baton');
    expect(visibleText(element.querySelector('bt-command code'))).toBe('baton plan new "EU fee launch plan" --project acme/eu-fee-launch');
    expect(element.querySelector('.page-head .btn.primary')).toBeNull();
  });
});
