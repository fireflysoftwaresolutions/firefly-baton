import {Component, input} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import type {Board, BoardCard, Project} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {ItemsPage} from './items';
import {dateLabel, listRows, matches, sortRows} from './items-model';

const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const pricing = {id: 'mst_pricing', name: 'Pricing proposal', due_date: '2027-01-15', state: 'open' as const};
const card = (id: string, title: string, state: BoardCard['state'], extra: Partial<BoardCard> = {}): BoardCard => ({
  id,
  title,
  type: 'research',
  source: {id: 'src_b', kind: 'corpus', name: 'EU fee benchmarks'},
  state,
  responsible: {kind: 'person', member: ana, team: null, agent: null},
  priority: 'normal',
  overdue: false,
  labels: [],
  more_labels: 0,
  marks: [],
  take_requested: false,
  rank: '0',
  version: 3,
  moves: [],
  ...extra,
});
const CARDS = [
  card('RS-1', 'Interview two DE acquirers', 'ready', {due_date: '2026-12-20', overdue: true, milestone: pricing}),
  card('RS-2', 'EU fee benchmarks', 'in_progress', {priority: 'high', due_date: '2027-01-09', responsible: {kind: 'agent', member: ana, team: null, agent: {id: 'agt_1', host_kind: 'mcp:claude-ai', label: 'Claude'}}}),
  card('DAT-1', 'EU fee volumes', 'in_progress', {type: 'analysis', priority: 'high', due_date: '2027-01-08', responsible: {kind: 'person', member: ben, team: null, agent: null}}),
  card('RS-3', 'Source review for FR fees', 'ready', {responsible: null, priority: 'low'}),
  card('DAT-2', 'Fee elasticity by segment', 'backlog', {responsible: {kind: 'person', member: ben, team: null, agent: null}}),
  card('RS-4', 'Desk research', 'done'),
];

function boardOf(cards: BoardCard[], extra: Partial<Board> = {}, more: Partial<Record<BoardCard['state'], {count: number; cursor: string}>> = {}): Board {
  const states: BoardCard['state'][] = ['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done'];
  return {
    scope: {kind: 'project', id: 'prj_eu', label: 'EU fee launch'},
    by: 'none',
    columns: states.map((state) => ({state, label: state, count: cards.filter((one) => one.state === state).length, limit: null, over_limit: false})),
    lanes: [
      {
        key: 'all',
        kind: 'all',
        label: 'All work',
        holder: null,
        load: null,
        cells: states.map((state) => {
          const inCell = cards.filter((one) => one.state === state);
          return {state, count: more[state]?.count ?? inCell.length, over_limit: false, next_cursor: more[state]?.cursor ?? null, cards: inCell};
        }),
      },
    ],
    read_only: false,
    lane_moves: false,
    generated_at: '2026-12-21T09:42:05Z',
    ...extra,
  };
}

describe('work list model', () => {
  it('lists the open work by state, the backlog after it, each state in the board’s order, and never Done', () => {
    expect(listRows(boardOf(CARDS)).map((one) => one.id)).toEqual(['RS-1', 'RS-3', 'RS-2', 'DAT-1', 'DAT-2']);
  });

  it('sorts by priority, High first, and puts work with no due date last either way', () => {
    const rows = listRows(boardOf(CARDS));
    expect(sortRows(rows, 'priority', 'ascending').map((one) => one.id)).toEqual(['RS-2', 'DAT-1', 'RS-1', 'DAT-2', 'RS-3']);
    expect(sortRows(rows, 'priority', 'descending').map((one) => one.id)).toEqual(['RS-3', 'RS-1', 'DAT-2', 'RS-2', 'DAT-1']);
    expect(sortRows(rows, 'due', 'descending').map((one) => one.id)).toEqual(['RS-2', 'DAT-1', 'RS-1', 'RS-3', 'DAT-2']);
    expect(sortRows(rows, 'responsible', 'ascending').at(-1)?.id).toBe('RS-3');
  });

  it('writes a due date without a time, with the year only beyond a year from now', () => {
    const now = new Date('2026-12-21T10:42:00+01:00');
    expect(dateLabel('2026-12-23', now)).toBe('Dec 23');
    expect(dateLabel('2027-01-30', now)).toBe('Jan 30');
    expect(dateLabel('2028-02-01', now)).toBe('Feb 1, 2028');
  });

  it('matches every word of a search in the title or the id', () => {
    expect(matches(CARDS[2], 'volumes')).toBe(true);
    expect(matches(CARDS[2], 'dat-1')).toBe(true);
    expect(matches(CARDS[2], 'volumes DE')).toBe(false);
    expect(matches(CARDS[2], '  ')).toBe(true);
  });
});

@Component({imports: [ItemsPage], template: `<bt-items-page org="acme" project="eu-fee-launch" [q]="q()" />`})
class Host {
  readonly q = input<string | undefined>(undefined);
}

async function render(board: Board | {status: number}, options: {role?: Project['your_role']; rest?: BoardCard[]} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: options.role ?? 'contributor'})], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  const requests: string[] = [];
  const serve = async () => {
    for (let round = 0; round < 6; round++) {
      for (const request of http().match(() => true)) {
        requests.push(request.request.urlWithParams);
        if (request.request.url === '/v1/board') {
          if ('status' in board) request.flush({type: 'https://baton.firefly.dev/problems/forbidden', title: 'forbidden', status: board.status}, {status: board.status, statusText: 'Error'});
          else request.flush(board);
        } else if (request.request.url === '/v1/board/cards') request.flush({items: options.rest ?? [], next_cursor: null});
        else request.flush({items: [], next_cursor: null});
      }
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
    }
  };
  await serve();
  const element = fixture.nativeElement as HTMLElement;
  const rows = () => [...element.querySelectorAll('tbody tr')].map((row) => row.getAttribute('data-item'));
  const head = (name: string) => [...element.querySelectorAll('th')].find((one) => one.textContent?.trim() === name)!;
  return {fixture, element, rows, head, serve, requests};
}

describe('ItemsPage', () => {
  it('shows who is responsible, with their agent, and when work is due whole at 1440 px, as My work does', async () => {
    const agent = (id: string, label: string) => ({id, host_kind: 'mcp:claude-ai', label});
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
    const {fixture, element} = await render(
      boardOf([
        card('DOC-1', '3 Fees by country', 'in_progress', {responsible: {kind: 'agent', member: lea, team: null, agent: agent('agt_lea', 'Claude Cowork')}, milestone: pricing}),
        card('F-1', 'Cap EU fees', 'in_progress', {responsible: {kind: 'agent', member: cara, team: null, agent: agent('agt_cara', 'Claude Code')}, milestone: pricing}),
        card('RS-1', 'Interview two DE acquirers', 'ready', {due_date: '2026-12-20', overdue: true, milestone: pricing}),
      ]),
    );
    // The list as wide as it is beside the sidebar in a window 1440 px wide.
    (fixture.nativeElement as HTMLElement).style.cssText = 'display:block;width:1134px';
    await fixture.whenStable();
    const cut = [...element.querySelectorAll<HTMLElement>('td[data-label=Responsible] .trunc, td[data-label=Due] .overdue, td[data-label=Milestone] .trunc')]
      .filter((one) => one.scrollWidth > one.clientWidth)
      .map((one) => one.textContent?.trim());
    expect(cut).toEqual([]);
    expect(visibleText(element.querySelector('tr[data-item="F-1"] td[data-label=Responsible]'))).toBe('CL Cara Lind · Claude Code');
  });

  it('answers what is open as one list: the context line, Work to Milestone with Priority, by state then the board’s order', async () => {
    const {fixture, element, rows, requests} = await render(boardOf(CARDS));
    expect(element.querySelector('h1')?.textContent).toBe('Work');
    expect(element.querySelector('.page-head .context')?.textContent).toBe('4 open items and 1 in the backlog in EU fee launch; 1 has nobody on it');
    expect(element.querySelector('nav.tabs[aria-label="Views of the work"] [aria-current=page]')?.textContent?.trim()).toBe('List');
    expect([...element.querySelectorAll('th')].map((one) => one.textContent?.trim())).toEqual(['Work', 'State', 'Responsible', 'Priority', 'Due', 'Milestone']);
    expect(rows()).toEqual(['RS-1', 'RS-3', 'RS-2', 'DAT-1', 'DAT-2']);
    const benchmarks = element.querySelector('tr[data-item="RS-2"]')!;
    expect([...benchmarks.querySelectorAll('td')].map((cell) => visibleText(cell))).toEqual(['EU fee benchmarks', 'In progress', 'AR Ana Ruiz · Claude', 'High', 'Jan 9', 'None']);
    expect(visibleText(element.querySelector('tr[data-item="RS-1"] td[data-label=Due]'))).toBe('Overdue, Dec 20');
    expect(visibleText(element.querySelector('tr[data-item="RS-3"] td[data-label=Responsible]'))).toBe('Nobody yet');
    expect(requests.find((url) => url.startsWith('/v1/board?'))).toContain('by=none');
    expect(requests.find((url) => url.startsWith('/v1/board?'))).toContain('columns=done,canceled');
    expect([...element.querySelectorAll('.page-head .btn.primary')].map((one) => one.textContent?.trim())).toEqual(['Add work item']);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('sorts by a column from its head, ascending first, then toggles, and says so', async () => {
    const {fixture, element, rows, head} = await render(boardOf(CARDS));
    head('Priority').querySelector('button')!.click();
    await fixture.whenStable();
    expect(head('Priority').getAttribute('aria-sort')).toBe('ascending');
    expect(rows()).toEqual(['RS-2', 'DAT-1', 'RS-1', 'DAT-2', 'RS-3']);
    expect(element.querySelector('section.region [role=status]')?.textContent).toBe('Sorted by Priority, ascending, 5 rows');
    head('Priority').querySelector('button')!.click();
    await fixture.whenStable();
    expect(head('Priority').getAttribute('aria-sort')).toBe('descending');
    expect(head('Work').hasAttribute('aria-sort')).toBe(false);
    expect(rows()[0]).toBe('RS-3');
  });

  it('finds work by its title or id, and says when nothing open matches', async () => {
    const {fixture, element, rows} = await render(boardOf(CARDS));
    const search = element.querySelector<HTMLInputElement>('input[type=search]')!;
    search.value = 'DAT';
    search.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(rows()).toEqual(['DAT-1', 'DAT-2']);
    search.value = 'volumes DE';
    search.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(element.querySelector('section.empty h2')?.textContent).toBe('Nothing open matches “volumes DE”');
    expect(element.querySelector('.page-head .context')?.textContent).toBe('No open item matches “volumes DE”');
    (element.querySelector('section.empty .btn') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(rows().length).toBe(5);
  });

  it('reads the rest of a state the board sent in part', async () => {
    const extra = card('RS-9', 'Fee caps in IT', 'ready');
    const {fixture, element, rows, serve, requests} = await render(boardOf(CARDS, {}, {ready: {count: 3, cursor: 'c1'}}), {rest: [extra]});
    expect(visibleText(element.querySelector('.rest'))).toBe('1 more item is not listed yet. Show the rest');
    (element.querySelector('.rest .btn') as HTMLButtonElement).click();
    await serve();
    expect(requests.find((url) => url.startsWith('/v1/board/cards'))).toContain('state=ready');
    expect(rows()).toContain('RS-9');
    expect(element.querySelector('.rest')).toBeNull();
    void fixture;
  });

  it('offers no Add work item to a viewer', async () => {
    const {element} = await render(boardOf(CARDS), {role: 'viewer'});
    expect(element.querySelector('.page-head .btn.primary')).toBeNull();
  });

  it('leads an empty list with Add work item and Start from a plan, then the devkit import', async () => {
    const {element} = await render(boardOf([]));
    const empty = element.querySelector('section.empty')!;
    expect([...empty.querySelectorAll('.page-actions .btn')].map((one) => one.textContent?.trim())).toEqual(['Add work item', 'Start from a plan']);
    expect(empty.querySelector('code')?.textContent).toBe('baton import devkit <path>');
  });

  it('says when the project is visible to its team only', async () => {
    const {element} = await render({status: 403});
    expect(element.querySelector('section.empty h2')?.textContent).toBe('EU fee launch is visible to its team only');
  });
});
