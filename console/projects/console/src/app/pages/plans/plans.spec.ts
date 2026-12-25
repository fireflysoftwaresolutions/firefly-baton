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
const launch = plan('P-launch', 'EU fee launch plan', {approved_version: 4});
const research = plan('P-research', 'Market and desk research, EU', {state: 'draft', owner: ana, updated_at: '2026-12-20T15:00:00Z'});
const notes = plan('P-notes', 'Launch notes', {kind: 'doc', state: null, owner: null, updated_at: '2026-12-18T11:00:00Z'});
const unit = (id: string, responsible: boolean) => ({unit: `item:${id}`, kind: 'item', id, title: id, state: 'ready', responsible: responsible ? {kind: 'person', member: ana, team: null, agent: null} : null});
const work = (units: ReturnType<typeof unit>[]) => ({units, runs: [], totals: {load: []}}) as unknown as PlanWork;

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

/** Answers what the page asks: the plans, each plan's work, and each draft's revisions, with a reset where `resets` names one. */
async function serve(fixture: {whenStable(): Promise<unknown>}, plans: Plan[], resets: Record<string, number> = {}) {
  for (let round = 0; round < 6; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      requested.push(url);
      if (url === '/v1/plans') request.flush({items: plans, next_cursor: null});
      else if (url === '/v1/plans/P-launch/work') request.flush(work([unit('A', true), unit('B', false), unit('C', true), unit('D', false)]));
      else if (url === '/v1/plans/P-research/work') request.flush(work([unit('E', true)]));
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
