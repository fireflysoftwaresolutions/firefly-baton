import {Type} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {ProjectMilestonesPage} from './milestones';
import {ProjectOverviewPage} from './overview';
import {ProjectSettingsPage} from './settings';

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const milestone = (id: string, name: string, due: string, extra: object = {}) => ({id, project: {id: 'prj_eu', key: 'acme/eu-fee-launch'}, name, due_date: due, state: 'open', items_done: 2, items_total: 10, open_by_state: {backlog: 0, ready: 3, in_progress: 4, blocked: 0, in_review: 1}, overdue_items: 1, created_at: '2026-12-02T09:00:00Z', version: 1, ...extra});
const card = (id: string, title: string, extra: object = {}) => ({id, title, state: 'in_progress', overdue: false, blocked_by: [], due_date: null, responsible: {kind: 'person', member: ana, team: null, agent: null}, ...extra});
const board = {
  columns: [{state: 'in_progress', label: 'In progress', count: 4, limit: 3, over_limit: true}],
  lanes: [{key: 'mbr_ana', cells: [{state: 'in_progress', cards: [card('RS-1', 'EU fee benchmarks', {steps: {done: 5, counted: 8}})]}, {state: 'ready', cards: [card('RS-2', 'Interview two DE acquirers', {state: 'ready', overdue: true, due_date: '2026-12-20'})]}]}],
  limits_version: 3,
};

interface Fake {
  writes: {method: string; url: string; body: unknown}[];
  archive: 'refused' | 'ok';
}

async function serve(fixture: ComponentFixture<unknown>, fake: Fake) {
  for (let round = 0; round < 8; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const {url, method, body} = request.request;
      if (method !== 'GET') {
        fake.writes.push({method, url, body});
        if (url.endsWith(':archive') && fake.archive === 'refused')
          request.flush({type: 'https://baton.firefly.dev/problems/work-in-flight', title: 'work in flight', status: 409, blocking: {claims: ['clm_1'], locks: [], runs: []}}, {status: 409, statusText: 'Conflict'});
        else request.flush({});
        continue;
      }
      if (url === '/v1/reports/project-overview') request.flush({project: {id: 'prj_eu'}, milestones: [milestone('mst_pricing', 'Pricing proposal', '2027-01-15')], open_by_person: [{person: ana, items: 3, agents: [{agent: {id: 'agt_a', host_kind: 'claude', label: 'Claude'}, items: 1}]}], unassigned_items: 0, unassigned_steps: 0});
      else if (url === '/v1/projects/prj_eu/note') request.flush({project: 'prj_eu', sections: [{section: 'current_state', text: {text: 'The benchmarks have DE and NL.', author: ana}, version: 7, updated_at: '2026-12-21T08:40:00Z', updated_by: {member: ana, agent: {id: 'agt_a', host_kind: 'claude', label: 'Claude'}, device: null, session: null, trust: 'mcp_connector', at: '2026-12-21T08:40:00Z'}}]});
      else if (url === '/v1/projects/prj_eu/sources') request.flush([{id: 'bnd_1', project: 'prj_eu', path_prefix: '', source: {id: 'src_pricing', kind: 'documents', provider: 'sharepoint', normalized_url: 'acme.sharepoint.com/sites/pricing', display_url: 'Pricing'}}]);
      else if (url === '/v1/board') request.flush(board);
      else if (url === '/v1/projects/prj_eu/milestones') request.flush({items: [milestone('mst_pricing', 'Pricing proposal', '2027-01-15'), milestone('mst_board', 'Board review', '2026-12-12', {state: 'done', items_done: 4, items_total: 4, overdue_items: 0, closed_at: '2026-12-12T17:00:00Z'})], next_cursor: null});
      else if (url === '/v1/projects/prj_eu') request.flush(project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', time_zone: 'Europe/Madrid', team_leads: [lea]}));
      else if (url === '/v1/claims') request.flush({items: [{id: 'clm_1', holder: {member: lea}, state: 'granted', resource: {kind: 'doc_part', uri: 'x/EU fee report.docx', part: {scheme: 'heading', path: ['2 Market size']}, branches: '**'}}], next_cursor: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render<T>(page: Type<T>, role: 'maintainer' | 'contributor' = 'maintainer', fake: Fake = {writes: [], archive: 'ok'}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: role, time_zone: 'Europe/Madrid', team_leads: [lea]})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(page);
  fixture.componentRef.setInput('owner', 'acme');
  fixture.componentRef.setInput('repo', 'eu-fee-launch');
  await serve(fixture as ComponentFixture<unknown>, fake);
  return {fixture, element: fixture.nativeElement as HTMLElement, fake, again: () => serve(fixture as ComponentFixture<unknown>, fake)};
}

describe('Project overview', () => {
  it('answers where the project stands: milestones with meters, who works on what, the note, what is at risk and where the work lives', async () => {
    const {element} = await render(ProjectOverviewPage);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('The Payments team’s project, active, due dates in Madrid time');
    expect(element.querySelector('.tabs [aria-current="page"]')?.textContent?.trim()).toBe('Overview');
    expect(visibleText(element.querySelector('.milestones .row-item') as HTMLElement)).toContain('Pricing proposal Jan 15, in 25 days 2 of 10 done 1 overdue');
    expect(visibleText(element.querySelector('.who-list .row-item [data-label="Now"] .trunc') as HTMLElement)).toBe('EU fee benchmarks, step 6 of 8');
    expect([...element.querySelectorAll('.said-list li')].map((li) => visibleText(li as HTMLElement))).toEqual(['Interview two DE acquirers was due Dec 20.', 'In progress holds 4, over its limit of 3.']);
    expect(visibleText(element.querySelector('.src-mini .row-item') as HTMLElement)).toBe('Pricing SharePoint library');
    expect(visibleText(element.querySelector('.note .byline') as HTMLElement)).toContain('Ana Ruiz with Claude');
    await expectNoAxeViolations(element);
  });
});

describe('Project milestones', () => {
  it('lists open milestones first with their meters and closed ones after, and asks why before closing one with open items', async () => {
    const {element, fake, again} = await render(ProjectMilestonesPage);
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('1 open milestone, the next due Jan 15 in Madrid time');
    const rows = [...element.querySelectorAll('.ms-list .row-item')] as HTMLElement[];
    expect(rows.map((row) => visibleText(row.querySelector('.row-link') as HTMLElement))).toEqual(['Pricing proposal', 'Board review']);
    expect(visibleText(rows[1].querySelector('[data-label="Due"]') as HTMLElement)).toBe('Dec 12, closed Dec 12');
    (rows[0].querySelector('.row-link') as HTMLButtonElement).click();
    await again();
    expect(visibleText(element.querySelector('bt-sheet .facts dd') as HTMLElement)).toBe('3 ready, 4 in progress, 1 in review');
    [...element.querySelectorAll<HTMLButtonElement>('bt-sheet button')].find((button) => button.textContent?.includes('Close milestone'))!.click();
    await again();
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(visibleText(dialog.querySelector('h1') as HTMLElement)).toBe('Close Pricing proposal with 8 items still open?');
    expect(fake.writes).toEqual([]);
  });
});

describe('Project settings', () => {
  it('shows what changed in the save bar and saves the limits as a whole set with the version read', async () => {
    const {element, fake, again} = await render(ProjectSettingsPage);
    expect(element.querySelector('.savebar')).toBeNull();
    const inProgress = [...element.querySelectorAll<HTMLInputElement>('.limits input')][1];
    inProgress.value = '4';
    inProgress.dispatchEvent(new Event('input'));
    await again();
    expect(visibleText(element.querySelector('.savebar .grow') as HTMLElement)).toBe('You changed the In progress limit from 3 to 4.');
    [...element.querySelectorAll<HTMLButtonElement>('.savebar button')].find((button) => button.textContent?.includes('Save changes'))!.click();
    await again();
    expect(fake.writes).toEqual([{method: 'PUT', url: '/v1/board/limits', body: {columns: [{state: 'in_progress', limit: 4}], base_version: 3}}]);
  });

  it('refuses to archive while work is live and names each thing', async () => {
    const fake: Fake = {writes: [], archive: 'refused'};
    const {element, again} = await render(ProjectSettingsPage, 'maintainer', fake);
    [...element.querySelectorAll<HTMLButtonElement>('.danger-zone button')][0].click();
    await again();
    const dialog = element.querySelector('dialog[aria-labelledby="ar-t"]') as HTMLDialogElement;
    const why = dialog.querySelector('textarea') as HTMLTextAreaElement;
    why.value = 'Launch moved to Q2; keeping the study.';
    why.dispatchEvent(new Event('input'));
    await again();
    (dialog.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await again();
    expect(visibleText(dialog.querySelector('bt-banner') as HTMLElement)).toContain('Not yet: 1 thing is live here');
    expect([...dialog.querySelectorAll('.consequences li')].map((li) => visibleText(li as HTMLElement))).toEqual(['Lea Park’s claim on 2 Market size']);
  });

  it('shows a contributor the form read-only, with who changes it', async () => {
    const {element} = await render(ProjectSettingsPage, 'contributor');
    expect(visibleText(element.querySelector('.page-head .context'))).toBe('Lea Park, its maintainer, changes these');
    expect([...element.querySelectorAll('fieldset')].every((fieldset) => (fieldset as HTMLFieldSetElement).disabled)).toBe(true);
    expect(element.querySelector('.danger-zone')).toBeNull();
  });
});
