import {TestBed} from '@angular/core/testing';
import type {AssigneeRef, WorkUnit, WorkUnitPage} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {MyWorkPage} from './my-work';

const lea: AssigneeRef = {kind: 'person', member: {id: 'mbr_lea', display_name: 'Lea Park'}, team: null, agent: null};
const leaCowork: AssigneeRef = {kind: 'agent', member: {id: 'mbr_lea', display_name: 'Lea Park'}, team: null, agent: {id: 'agt_lea_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}};

const unit = (id: string, title: string, extra: Partial<WorkUnit> = {}): WorkUnit => ({
  unit: `item:${id}`,
  kind: 'item',
  id,
  title,
  number: null,
  run: null,
  item_type: {key: 'writing', name: 'Writing'},
  item: null,
  run_goal: null,
  waits_for: null,
  project: 'prj_eu_fee_launch',
  plan: null,
  state: 'in_progress',
  responsible: lea,
  accountable: null,
  consulted: [],
  informed: [],
  due_date: null,
  overdue: false,
  take_requests_open: 0,
  version: 1,
  ...extra,
});

const fees = unit('DOC-ii8w0c3fbyxa', '3 Fees by country', {responsible: leaCowork, due_date: '2027-01-09'});
const review = unit('stp_01jfb0q4z6x8n2m4k6h8g0s008', 'Review and approve', {
  unit: 'step:stp_01jfb0q4z6x8n2m4k6h8g0s008',
  kind: 'step',
  number: 8,
  run: 'run_01jfb0q4z6x8n2m4k6h8g0f2b1',
  item_type: null,
  item: {id: 'RS-ii8vx2k4m9pq', title: 'EU fee benchmarks'},
  state: 'pending',
  waits_for: {number: 7, name: 'Write the report'},
  due_date: '2027-01-09',
});
const exportPaging = unit('T-ihu6b3xpag78', 'Export paging', {project: 'prj_payments', item_type: {key: 'task', name: 'Task'}});

const page = (items: WorkUnit[], team_items = 0, team_steps = 0): WorkUnitPage => ({
  items,
  next_cursor: null,
  counts: {items: items.filter((one) => one.kind === 'item').length, steps: items.filter((one) => one.kind === 'step').length, team_items, team_steps},
});

async function render(answerWith: () => void): Promise<HTMLElement> {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  answer('/v1/me', me('member'));
  await signedIn;
  const projects = TestBed.inject(Projects);
  const loaded = projects.load();
  answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu_fee_launch'}), project('acme/payments', 'Payments', {id: 'prj_payments'})], next_cursor: null});
  await loaded;
  const fixture = TestBed.createComponent(MyWorkPage);
  await fixture.whenStable();
  answerWith();
  await new Promise((resolve) => setTimeout(resolve));
  answer('/v1/teams', {items: [{id: 'team_payments', name: 'Payments', archived: false, version: 1, members: [{member: {id: 'mbr_lea', display_name: 'Lea Park'}, role: 'lead'}]}], next_cursor: null});
  answer('/v1/members', {items: [], next_cursor: null});
  answer('/v1/agents', {items: [], next_cursor: null});
  await new Promise((resolve) => setTimeout(resolve));
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('MyWorkPage', () => {
  // The last project and place live in localStorage, which other specs leave behind; each test starts from none.
  beforeEach(() => localStorage.clear());

  it('reads the reader’s items and steps, and shows a step given to them under its project with its item, number, state and due date', async () => {
    const element = await render(() => {
      const [read] = http().match((request) => request.url === '/v1/assignments');
      expect([read.request.params.get('holder'), read.request.params.get('role'), read.request.params.get('open')]).toEqual(['me', 'responsible', 'true']);
      read.flush(page([fees, review, exportPaging], 2));
    });
    expect(visibleText(element.querySelector('header .context'))).toBe('3 open for you and Claude Cowork: 2 items and 1 step in 2 projects');
    const launch = element.querySelector('section[aria-labelledby="mine-prj_eu_fee_launch"]')!;
    const step = [...launch.querySelectorAll('.row-item')][1];
    expect(visibleText(step.querySelector('.row-link'))).toBe('Review and approve');
    expect(step.querySelector('.row-link')!.textContent!.trim()).toBe('8 Review and approve');
    expect(step.querySelector('.row-link')!.getAttribute('href')).toBe('/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1?step=8');
    expect(visibleText(step.querySelector('.kind-tile'))).toBe('8');
    expect(['.caption', '.under', '.due'].map((part) => visibleText(step.querySelector(part)))).toEqual(['Step of EU fee benchmarks', 'Waits for 7 Write the report', 'Jan 9']);
    expect(step.querySelector('bt-state-chip')!.textContent).toContain('Pending');
  });

  it('draws an overdue date in warning ink, as every screen draws a warning', async () => {
    const late = unit('DOC-ii8w0latexyz', 'Source review for FR fees', {due_date: '2026-12-20', overdue: true});
    const element = await render(() => http().expectOne((request) => request.url === '/v1/assignments').flush(page([late])));
    const due = element.querySelector('.due-cell.warn-text') as HTMLElement;
    expect(visibleText(due)).toContain('Overdue, due Dec 20');
    const probe = document.createElement('span');
    probe.style.color = 'var(--warning-ink)';
    document.body.append(probe);
    expect(getComputedStyle(due).color).toBe(getComputedStyle(probe).color);
    probe.remove();
  });

  it('counts the work given to the reader’s team under the last card, and opens the Inbox to take it', async () => {
    const element = await render(() => answer('/v1/assignments', page([fees], 2)));
    const line = element.querySelector('.team-line')!;
    expect(visibleText(line.querySelector('.sentence'))).toBe('2 items given to the Payments team wait for one of you to take them.');
    expect(line.querySelector('a')!.getAttribute('href')).toBe('/inbox');
    expect(element.querySelector('.mine-cards + .team-line')).not.toBeNull();
  });

  it('says how work gets here when nothing is on the reader, and keeps the team line', async () => {
    const element = await render(() => answer('/v1/assignments', page([], 0, 1)));
    expect(visibleText(element.querySelector('header .context'))).toBe('Nothing is on you or your agents');
    expect(visibleText(element.querySelector('.empty h2'))).toBe('How work gets here');
    expect(visibleText(element.querySelector('.empty a.btn'))).toBe('Find work in EU fee launch');
    expect(visibleText(element.querySelector('.team-line .sentence'))).toBe('1 step given to the Payments team waits for one of you to take it.');
  });

  it('says what still works when the read fails', async () => {
    const element = await render(() => answer('/v1/assignments', {type: 'unavailable', title: 'Unavailable', status: 503}, 503));
    expect(visibleText(element.querySelector('header .context'))).toBe('Your work could not load');
    expect(visibleText(element.querySelector('bt-banner'))).toContain('Nothing changed, and your agents keep working. Your Inbox still shows what waits for you. The page tries again in 10 seconds.');
  });
});
