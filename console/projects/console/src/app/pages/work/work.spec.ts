import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {ToastOutlet, type Board, type BoardCard} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {consoleProviders, http, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {WorkPage} from './work';
import {cardOf, hiddenNote, lanesOf, workContext} from './work-model';

const ana = {id: 'mbr_ana', display_name: 'Ana Ruiz'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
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
  moves:
    state === 'ready'
      ? [{event: 'start', to: 'in_progress', needs_reason: false}]
      : state === 'in_progress'
        ? [
            {event: 'submit', to: 'in_review', needs_reason: false},
            {event: 'release', to: 'ready', needs_reason: false},
          ]
        : [],
  ...extra,
});
const interview = card('RS-1', 'Interview two DE acquirers', 'ready', {due_date: '2026-12-20', overdue: true});
const benchmarks = card('RS-2', 'EU fee benchmarks', 'in_progress', {
  responsible: {kind: 'agent', member: ana, team: null, agent: {id: 'agt_1', host_kind: 'claude', label: 'Claude'}},
  steps: {done: 5, counted: 8},
  marks: [{mark: 'source_changed', because: 'DE fees', since: '2026-12-21T09:20:00Z'}],
});
const volumes = card('DAT-1', 'EU fee volumes', 'in_progress', {type: 'analysis', source: {id: 'src_o', kind: 'dataset', name: 'sales.orders'}, responsible: {kind: 'person', member: ben, team: null, agent: null}});
const review = card('RS-3', 'Source review for FR fees', 'ready', {responsible: null, take_requested: true});
const backlog = card('DAT-2', 'Fee elasticity by segment', 'backlog', {responsible: {kind: 'person', member: ben, team: null, agent: null}});

const STATES: BoardCard['state'][] = ['backlog', 'ready', 'in_progress', 'in_review', 'done'];
function boardOf(cards: BoardCard[], extra: Partial<Board> = {}): Board {
  const laneOf = (one: BoardCard) => (one.responsible ? one.responsible.member!.id : 'unassigned');
  const lane = (key: string, kind: 'unassigned' | 'person', label: string, member: typeof ana | null) => ({
    key,
    kind,
    label,
    holder: member ? {kind: 'person' as const, member, team: null, agent: null, away_until: member === ben ? '2027-01-06' : null} : null,
    load: null,
    cells: STATES.map((state) => ({state, count: 0, over_limit: false, next_cursor: null, cards: cards.filter((one) => laneOf(one) === key && one.state === state)})),
  });
  return {
    scope: {kind: 'project', id: 'prj_eu', label: 'EU fee launch'},
    by: 'person',
    columns: STATES.map((state) => ({state, label: {backlog: 'Backlog', ready: 'Ready', in_progress: 'In progress', in_review: 'In review', done: 'Done'}[state as 'ready'], count: 0, limit: state === 'in_progress' ? 1 : null, over_limit: false})),
    lanes: [lane('unassigned', 'unassigned', 'Nobody yet', null), lane('mbr_ana', 'person', 'Ana Ruiz', ana), lane('mbr_ben', 'person', 'Ben Okafor', ben)],
    read_only: false,
    lane_moves: true,
    generated_at: '2026-12-21T09:42:05Z',
    ...extra,
  };
}

describe('work model', () => {
  it('writes a card with its kind and source, what is in the way, its chips and its due date', () => {
    const titles = new Map([['DAT-1', 'EU fee volumes']]);
    expect(cardOf(benchmarks, 'mbr_ana', titles)).toMatchObject({
      meta: {kind: 'Research', source: 'EU fee benchmarks', key: false},
      notes: [{icon: 'route', text: 'Step 6 of 8'}],
      chips: [{kind: 'state', group: 'marks', state: 'sourceChanged'}],
      responsible: {person: 'Ana Ruiz', agent: 'Claude'},
    });
    expect(cardOf(interview, 'mbr_ana', titles).due).toEqual({text: 'Overdue, due Dec 20', overdue: true});
    expect(cardOf(volumes, 'mbr_ben', titles).meta).toMatchObject({kind: 'Analysis', source: 'sales.orders', key: true});
    expect(cardOf(review, 'unassigned', titles)).toMatchObject({responsible: null, chips: [{kind: 'state', group: 'requests', state: 'open', label: 'Take requested'}]});
    const blocked = cardOf(card('F-1', 'Cap EU fees', 'blocked', {blocked_by: ['DAT-1']}), 'mbr_ana', titles);
    expect(blocked.notes).toEqual([{icon: 'octagon-alert', text: 'Blocked by EU fee volumes', warn: true}]);
    expect(cardOf(interview, 'mbr_ana', titles).description).toBe('RS-1, Ready, Ana Ruiz, overdue, due dec 20.');
  });

  it('names lanes with the reader marked and an away date in the lane head', () => {
    const lanes = lanesOf(boardOf([interview]), 'mbr_ana');
    expect(lanes.map((lane) => lane.name)).toEqual(['Nobody yet', 'Ana Ruiz (you)', 'Ben Okafor']);
    expect(lanes[0].mark).toEqual({kind: 'nobody'});
    expect(lanes[2].note).toEqual({text: 'away until Jan 6', warn: true});
  });

  it('counts the open work in one line, and says what the hidden columns hold', () => {
    const board = boardOf([interview, benchmarks, volumes, review, backlog]);
    expect(workContext(board, 'EU fee launch', false, false, null)).toBe('5 open items in EU fee launch, 1 with nobody on it');
    expect(workContext(board, 'EU fee launch', false, false, 'Dec 20, 17:00')).toBe('At Dec 20, 17:00: 5 open items in EU fee launch');
    expect(workContext(boardOf([]), 'EU fee launch', false, false, null)).toBe('EU fee launch has no work items yet');
    expect(hiddenNote(board, new Set(['backlog', 'canceled']))).toBe('Backlog and Canceled are hidden: 1 item in the backlog.');
  });
});

@Component({imports: [WorkPage, ToastOutlet], template: `<bt-work-page owner="acme" repo="eu-fee-launch" /><bt-toasts />`})
class Host {}

async function serve(fixture: {whenStable(): Promise<unknown>}, board: Board, onMove?: (request: TestRequest) => void) {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      const url = request.request.url;
      if (url === '/v1/board') request.flush(board);
      else if (url.endsWith(':move')) onMove?.(request);
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(board: Board) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu'})], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  await serve(fixture, board);
  const element = fixture.nativeElement as HTMLElement;
  const cardEl = (id: string) => element.querySelector(`[id$="-c-${id}"]`) as HTMLElement;
  return {fixture, element, cardEl};
}

describe('WorkPage', () => {
  it('answers what is open and who has it: the context line, columns with limits, lanes by person, and the hidden columns', async () => {
    const {fixture, element} = await render(boardOf([interview, benchmarks, volumes, review, backlog]));
    expect(element.querySelector('h1')?.textContent).toBe('Work');
    expect(element.querySelector('.page-head .context')?.textContent).toBe('5 open items in EU fee launch, 1 with nobody on it');
    expect([...element.querySelectorAll('.wb-head h3')].map((head) => head.textContent)).toEqual(['Ready', 'In progress', 'In review', 'Done']);
    expect(visibleText(element.querySelectorAll('.wip')[1])).toBe('2 of 1');
    expect(element.querySelector('.toolbar-note')?.textContent).toContain('Backlog and Canceled are hidden: 1 item in the backlog.');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('sends a move with the item’s transition and its version, and confirms it with Undo', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, benchmarks]));
    cardEl('RS-1').querySelector<HTMLButtonElement>('.grab button')!.click();
    await fixture.whenStable();
    const inProgress = [...element.querySelectorAll<HTMLButtonElement>('.pop.menu button')].find((button) => button.textContent === 'In progress')!;
    inProgress.click();
    let sent: unknown = null;
    await serve(fixture, boardOf([interview, benchmarks]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...interview, state: 'in_progress', version: 4, moves: [{event: 'release', to: 'ready', needs_reason: false}]}, take_request: null, warnings: [{code: 'over_wip_limit', text: 'In progress is over its limit of 1.'}]});
    });
    expect(sent).toEqual({base_version: 3, event: 'start'});
    expect(cardEl('RS-1').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ana Ruiz');
    const toast = element.querySelector('.toast')!;
    expect(visibleText(toast.querySelector('.msg'))).toBe('Moved “Interview two DE acquirers” to In progress. In progress is over its limit of 1.');
    expect(toast.querySelector('.btn.undo')?.textContent).toBe('Undo');
  });

  it('puts a refused card back and says why in the card', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, benchmarks]));
    cardEl('RS-2').querySelector<HTMLButtonElement>('.grab button')!.click();
    await fixture.whenStable();
    [...element.querySelectorAll<HTMLButtonElement>('.pop.menu button')].find((button) => button.textContent === 'In review')!.click();
    await serve(fixture, boardOf([interview, benchmarks]), (request) =>
      request.flush({type: 'https://baton.firefly.dev/problems/item-locked', title: 'item locked', status: 409, slug: 'item-locked', detail: 'Ana’s Claude is working on it: ask for a handoff instead.'}, {status: 409, statusText: 'Conflict'}),
    );
    expect(cardEl('RS-2').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ana Ruiz');
    expect(cardEl('RS-2').querySelector('.refused')?.textContent?.trim()).toBe('Ana’s Claude is working on it: ask for a handoff instead.');
  });

  it('asks for a reason before giving someone’s work to another person', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, volumes]));
    cardEl('RS-1').querySelector<HTMLButtonElement>('.grab button')!.click();
    await fixture.whenStable();
    [...element.querySelectorAll<HTMLButtonElement>('.pop.menu button')].find((button) => button.textContent === 'Ben Okafor')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const dialog = element.querySelector('bt-reason-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(dialog.textContent).toContain('Give “Interview two DE acquirers” to Ben Okafor?');
    expect(http().match((request) => request.url.endsWith(':move'))).toEqual([]);
  });

  it('cannot move cards at a past moment', async () => {
    const {cardEl} = await render(boardOf([interview], {read_only: true, read_only_reason: 'as_of'}));
    expect(cardEl('RS-1').querySelector('.grab')).toBeNull();
    expect(cardEl('RS-1').hasAttribute('draggable')).toBe(false);
  });
});
