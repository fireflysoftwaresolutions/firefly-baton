import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import type {Note, Project} from 'baton-ui';
import {expectNoAxeViolations, session, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {ProjectOverviewPage} from './overview';

const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const generated = {open_items: 9, now_items: 4, live_sessions: 6, active_claims: 7, branches: ['feat/refunds'], latest_commits: ['c3d4e5f']};
const payments = (extra: Partial<Project> = {}): Project => ({
  ...project('acme/payments', 'Payments', {priority: 'high', milestone: 'Relay', due_date: '2027-01-30', default_branch: 'main'}),
  latest_status: {id: 'stb_1', session: 'ses_lea_cc', project: 'prj_payments', text: {text: '**Done:** export paging returns a cursor on every list.', author: lea}, posted_at: '2026-12-21T09:30:00Z'},
  generated,
  ...extra,
});
const note: Note = {
  project: 'prj_payments',
  generated,
  sections: [
    {section: 'purpose', text: {text: 'Payments takes card payments.', author: lea}, version: 3, updated_at: '2026-11-30T10:00:00Z'},
    {section: 'current_state', text: {text: 'The refunds split landed.', author: ana}, version: 12, updated_at: '2026-12-21T08:40:00Z', updated_by: {member: ana, agent: null, device: null, session: null, trust: 'device_hook', at: '2026-12-21T08:40:00Z'}},
    {section: 'links', text: {text: '', author: lea}, version: 2, updated_at: '2026-12-02T09:00:00Z'},
  ],
};

async function serve(fixture: {whenStable(): Promise<unknown>}, answers: {project?: Project | number; note?: Note}) {
  for (let round = 0; round < 6; round++) {
    const open: TestRequest[] = http().match(() => true);
    for (const request of open) {
      const url = request.request.url;
      if (url === '/v1/projects/prj_payments') {
        if (typeof answers.project === 'number') request.flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: answers.project}, {status: answers.project, statusText: 'Error'});
        else request.flush(answers.project ?? payments());
      } else if (url === '/v1/projects/prj_payments/note') request.flush(answers.note ?? note);
      else if (url === '/v1/projects/prj_payments/sources') request.flush([{id: 'b', project: 'prj_payments', path_prefix: '', source: {id: 's', kind: 'git', normalized_url: 'x', display_url: 'github.com/acme/payments'}}]);
      else if (url === '/v1/items') request.flush({items: [], next_cursor: null});
      else if (url === '/v1/handoffs') request.flush({items: [{id: 'hof_1'}], next_cursor: null});
      else if (url === '/v1/sessions/ses_lea_cc') request.flush(session({id: 'ses_lea_cc', member: lea, device: {id: 'dev_l', name: 'lea-mbp', kind: 'local'}}));
      else request.flush({}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

@Component({imports: [ProjectOverviewPage], template: `<bt-project-overview owner="acme" repo="payments" />`})
class Host {}

async function render(answers: {project?: Project | number; note?: Note} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [payments()], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  await serve(fixture, answers);
  return fixture;
}

describe('ProjectOverviewPage', () => {
  it('answers who owns the project and its milestone, then what lives in it now', async () => {
    const fixture = await render();
    const element: HTMLElement = fixture.nativeElement;
    expect(visibleText(element.querySelector('h1'))).toBe('Overview');
    expect(visibleText(element.querySelector('.answer'))).toBe('Owned by the Payments team. Milestone Relay, due Jan 30 (in 40 days).');
    expect(visibleText(element.querySelector('.sub-line'))).toBe('Active High priority 6 sessions live now · 7 claims · 1 handoff waiting');
    expect(visibleText(element.querySelector('.panel-head .by'))).toBe('Lea Park · Claude Code on lea-mbp · 10:30');
    expect(visibleText(element.querySelector('.status'))).toBe('Done: export paging returns a cursor on every list.');
    expect(element.querySelector('.status strong')?.textContent).toBe('Done:');
    await expectNoAxeViolations(element);
  });

  it('reads the handoff note as a document with each section’s version, anchors and empty sections', async () => {
    const fixture = await render();
    const sections = [...fixture.nativeElement.querySelectorAll('.note .section')] as HTMLElement[];
    expect(sections.map((section) => section.querySelector('h3')?.id)).toEqual(['purpose', 'current-state', 'decisions-and-gotchas', 'links']);
    expect(visibleText(sections[1].querySelector('.version'))).toBe('v12 · Ana Ruiz, 09:40');
    expect(visibleText(sections[2])).toBe('Decisions and gotchas No decisions or gotchas written yet.');
    expect(visibleText(sections[3].querySelector('.muted'))).toBe('No links written yet.');
    expect(visibleText(fixture.nativeElement.querySelector('.how'))).toContain('To change a section, ask your agent');
  });

  it('says how a project gets its note when it has none', async () => {
    const fixture = await render({note: {...note, sections: []}});
    expect(visibleText(fixture.nativeElement.querySelector('bt-empty'))).toContain('Payments has no handoff note yet.');
    expect(visibleText(fixture.nativeElement.querySelector('bt-command code'))).toBe('baton import devkit');
  });

  it('says when no status was posted, and that an archived project is read-only', async () => {
    const fixture = await render({project: payments({latest_status: null, status: 'archived'})});
    expect(visibleText(fixture.nativeElement.querySelector('#status-title')?.closest('section')?.querySelector('.muted') ?? null)).toBe('No status posted in Payments yet. Agents post one with each status block.');
    expect(visibleText(fixture.nativeElement.querySelector('.archived'))).toContain('Payments is archived: read-only, with its journal kept.');
  });

  it('says when the project is visible to its team only', async () => {
    const fixture = await render({project: 403});
    expect(visibleText(fixture.nativeElement.querySelector('.answer'))).toBe('Payments is visible to its team only.');
    expect(visibleText(fixture.nativeElement.querySelector('bt-empty h2'))).toBe('Payments is visible to its team only');
  });
});
