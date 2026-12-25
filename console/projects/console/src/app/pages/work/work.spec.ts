import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {By} from '@angular/platform-browser';
import {Router} from '@angular/router';
import {type TestRequest} from '@angular/common/http/testing';
import {ToastOutlet, type Board, type BoardCard} from 'baton-ui';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {AddItemDialog} from '../../ui/add-item/add-item-dialog';
import {WorkPage} from './work';
import {DEFAULT_COLUMNS, cardOf, columnsFrom, columnsParam, hiddenColumns, hiddenNote, lanesOf, listContext, workContext} from './work-model';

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
  responsible: {kind: 'agent', member: ana, team: null, agent: {id: 'agt_1', host_kind: 'mcp:claude-ai', label: 'Claude'}},
  steps: {done: 5, counted: 8},
  marks: [{mark: 'source_changed', because: 'DE fees', since: '2026-12-21T09:20:00Z', result: {id: 'res_01jfb0q4z6x8n2m4k6h8g0f2de', kind: 'finding', title: 'DE fees'}}],
});
const volumes = card('DAT-1', 'EU fee volumes', 'in_progress', {type: 'analysis', source: {id: 'src_o', kind: 'dataset', name: 'sales.orders'}, responsible: {kind: 'person', member: ben, team: null, agent: null}});
const review = card('RS-3', 'Source review for FR fees', 'ready', {responsible: null, take_requested: true});
const backlog = card('DAT-2', 'Fee elasticity by segment', 'backlog', {responsible: {kind: 'person', member: ben, team: null, agent: null}});
const done = card('RS-4', 'Desk research', 'done', {moves: []});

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
    columns: STATES.map((state) => ({
      state,
      label: {backlog: 'Backlog', ready: 'Ready', in_progress: 'In progress', in_review: 'In review', done: 'Done'}[state as 'ready'],
      count: 0,
      limit: state === 'in_progress' ? 1 : null,
      lane_limit: state === 'in_review' ? 2 : null,
      over_limit: false,
    })),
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
    expect(cardOf(review, 'unassigned', titles)).toMatchObject({responsible: null, chips: [{kind: 'state', group: 'requests', state: 'open', label: 'Someone asks to take'}]});
    const blocked = cardOf(card('F-1', 'Cap EU fees', 'blocked', {blocked_by: ['DAT-1']}), 'mbr_ana', titles);
    expect(blocked.notes).toEqual([{icon: 'octagon-alert', text: 'Blocked by EU fee volumes', warn: true}]);
    expect(cardOf(interview, 'mbr_ana', titles).description).toBe('RS-1, Ready, Ana Ruiz, overdue, due dec 20.');
  });

  it('names who asks to take a card, as the inbox and the plan do, and says Someone only when the asker is unknown', () => {
    const titles = new Map<string, string>();
    const asked = (extra: Partial<BoardCard>) => cardOf(card('RS-3', 'Source review for FR fees', 'ready', {responsible: null, ...extra}), 'unassigned', titles).chips;
    const chip = (label: string) => [{kind: 'state', group: 'requests', state: 'open', label}];
    expect(asked({take_requested: false, take_requested_by: {id: 'mbr_ana', display_name: 'Ana Ruiz'}})).toEqual(chip('Ana asks to take'));
    expect(asked({take_requested: true, take_requested_by: {id: 'mbr_lea', display_name: 'Lea Park'}})).toEqual(chip('Lea asks to take'));
    expect(asked({take_requested: true, take_requested_by: null})).toEqual(chip('Someone asks to take'));
    expect(asked({take_requested: false, take_requested_by: null})).toEqual([]);
  });

  it('names lanes with the reader marked and an away date in the lane head', () => {
    const lanes = lanesOf(boardOf([interview]), 'mbr_ana');
    expect(lanes.map((lane) => lane.name)).toEqual(['Nobody yet', 'Ana Ruiz (you)', 'Ben Okafor']);
    expect(lanes[0].mark).toEqual({kind: 'nobody'});
    expect(lanes[2].note).toEqual({text: 'away until Jan 6', warn: true});
  });

  it('counts the open work in one line, Done and the backlog apart, and says what the hidden columns hold', () => {
    const board = boardOf([interview, benchmarks, volumes, review, backlog, done]);
    expect(workContext(board, 'EU fee launch', false, false, null)).toBe('4 open items and 1 done in EU fee launch; 1 has nobody on it');
    expect(workContext(boardOf([interview, review, card('RS-5', 'Fact check', 'ready', {responsible: null})]), 'EU fee launch', false, false, null)).toBe(
      '3 open items in EU fee launch; 2 have nobody on them',
    );
    expect(workContext(board, 'EU fee launch', false, false, 'Dec 20, 17:00')).toBe('At Dec 20, 17:00: 4 open items and 1 done in EU fee launch');
    expect(workContext(board, 'your work', true, false, null)).toBe('4 open items for you and your agents, and 1 done');
    expect(workContext(boardOf([]), 'EU fee launch', false, false, null)).toBe('EU fee launch has no work items yet');
    expect(hiddenNote(board, new Set(['backlog', 'canceled']))).toBe('Backlog and Canceled are hidden: 1 item in the backlog.');
    expect(hiddenNote(board, new Set(['canceled', 'done', 'backlog']))).toBe('Backlog, Done and Canceled are hidden: 1 item in the backlog.');
  });

  it('counts what the list shows: the open items and the backlog, never Done', () => {
    const cards = [interview, benchmarks, volumes, review, backlog, card('DAT-3', 'Volume check for NL', 'backlog', {responsible: null})];
    expect(listContext(cards, 'EU fee launch', false)).toBe('4 open items and 2 in the backlog in EU fee launch; 2 have nobody on them');
    expect(listContext([interview], 'EU fee launch', false)).toBe('1 open item in EU fee launch');
    expect(listContext([], 'EU fee launch', true)).toBe('No open item matches these filters');
  });

  it('reads the shown columns from the address, keeps the open states always in, and writes them in board order', () => {
    expect(columnsFrom(undefined)).toBeNull();
    expect(columnsFrom('nonsense')).toBeNull();
    expect([...columnsFrom('done,backlog')!]).toEqual(['backlog', 'ready', 'in_progress', 'blocked', 'in_review', 'done']);
    expect([...columnsFrom('ready')!]).toEqual(['ready', 'in_progress', 'blocked', 'in_review']);
    expect(columnsParam(new Set(['canceled', 'ready', 'backlog']))).toBe('backlog,ready,canceled');
    expect([...hiddenColumns(DEFAULT_COLUMNS)]).toEqual(['backlog', 'canceled']);
  });
});

@Component({imports: [WorkPage, ToastOutlet], template: `<bt-work-page org="acme" project="eu-fee-launch" [columns]="columns()" [view]="view()" /><bt-toasts />`})
class Host {
  readonly columns = signal<string | undefined>(undefined);
  readonly view = signal<string | undefined>(undefined);
}

@Component({template: ''})
class ListPage {}

const REMEMBERED = 'baton.work.columns.mbr_lea.acme/eu-fee-launch';

/** The project's grants, as GET /v1/projects/prj_eu/grants answers them. */
let grants: {member: {id: string; display_name: string}; role: string}[] = [];

async function serve(fixture: {whenStable(): Promise<unknown>}, board: Board, onMove?: (request: TestRequest) => void) {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      const url = request.request.url;
      if (url === '/v1/board') request.flush(board);
      else if (url.endsWith(':move')) onMove?.(request);
      else if (url.endsWith('/grants')) request.flush(grants);
      else if (url === '/v1/item-types') request.flush([]);
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(board: Board, options: {signedIn?: boolean; columns?: string; view?: string} = {}) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: 'projects/:org/:project/work/list', component: ListPage}])});
  if (options.signedIn) {
    const session = TestBed.inject(ConsoleSession);
    const signing = session.load();
    answer('/v1/me', me('admin'));
    await signing;
  }
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu'})], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.columns.set(options.columns);
  fixture.componentInstance.view.set(options.view);
  await serve(fixture, board);
  const element = fixture.nativeElement as HTMLElement;
  const cardEl = (id: string) => element.querySelector(`[id$="-c-${id}"]`) as HTMLElement;
  const heads = () => [...element.querySelectorAll('.wb-head h3')].map((head) => head.textContent);
  /** The Move to menu, from the card's sheet (a card's title opens its sheet; its ⇄ is Give to…). */
  const openMoveMenu = async (id: string) => {
    cardEl(id).querySelector<HTMLButtonElement>('.wlink')!.click();
    await fixture.whenStable();
    [...element.querySelectorAll<HTMLButtonElement>('bt-sheet button')].find((button) => button.textContent?.trim() === 'Move to…')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  };
  return {fixture, element, cardEl, heads, openMoveMenu};
}

describe('WorkPage', () => {
  afterEach(() => localStorage.removeItem(REMEMBERED));

  it('answers what is open and who has it: the context line, columns with limits, lanes by person, and the hidden columns', async () => {
    const {fixture, element} = await render(boardOf([interview, benchmarks, volumes, review, backlog]));
    expect(element.querySelector('h1')?.textContent).toBe('Work');
    expect(element.querySelector('.page-head .context')?.textContent).toBe('4 open items in EU fee launch; 1 has nobody on it');
    expect([...element.querySelectorAll('.wb-head h3')].map((head) => head.textContent)).toEqual(['Ready', 'In progress', 'In review', 'Done']);
    expect(visibleText(element.querySelectorAll('.wip')[1])).toBe('2 of 1');
    expect(visibleText(element.querySelectorAll('.wb-head')[2].querySelector('.lane-limit'))).toBe('At most 2 per lane');
    expect([...element.querySelectorAll('.page-head .btn.primary')].map((button) => button.textContent?.trim())).toEqual(['Add work item']);
    expect(element.querySelector('.toolbar-note')?.textContent).toContain('Backlog and Canceled are hidden: 1 item in the backlog.');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('offers Start a run… beside Add work item, and asks what the run is for (D1122, AC-453)', async () => {
    const {fixture, element} = await render(boardOf([interview]));
    const actions = [...element.querySelectorAll<HTMLButtonElement>('.page-head .btn')].map((button) => button.textContent?.trim());
    expect(actions.slice(-2)).toEqual(['Start a run…', 'Add work item']);
    [...element.querySelectorAll<HTMLButtonElement>('.page-head .btn')].find((button) => button.textContent?.trim() === 'Start a run…')!.click();
    await fixture.whenStable();
    const dialog = element.querySelector<HTMLDialogElement>('bt-start-run-dialog dialog')!;
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector('h1')?.textContent).toBe('Start a run in EU fee launch?');
  });

  it('sends a move with the item’s transition and its version, and confirms it with Undo', async () => {
    const {fixture, element, cardEl, openMoveMenu} = await render(boardOf([interview, benchmarks]));
    await openMoveMenu('RS-1');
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

  it('puts a refused card back and says why in the card in the console’s own words, never the server’s text', async () => {
    const {fixture, element, cardEl, openMoveMenu} = await render(boardOf([interview, benchmarks]));
    await openMoveMenu('RS-2');
    [...element.querySelectorAll<HTMLButtonElement>('.pop.menu button')].find((button) => button.textContent === 'In review')!.click();
    await serve(fixture, boardOf([interview, benchmarks]), (request) =>
      request.flush(
        {type: 'https://baton.firefly.dev/problems/archived-project', title: 'Archived project', status: 409, slug: 'archived-project', detail: 'project prj_01jf archived; writes refused'},
        {status: 409, statusText: 'Conflict'},
      ),
    );
    expect(cardEl('RS-2').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ana Ruiz');
    const refused = cardEl('RS-2').querySelector<HTMLElement>('.refused')!;
    expect(visibleText(refused.querySelector('[role=alert]'))).toBe('EU fee launch is archived: it takes no new claims or changes.');
    expect([...refused.querySelectorAll('button')].some((one) => visibleText(one) === 'Copy details')).toBe(false);
  });

  it('offers a quiet Copy details in a refused card when the console has no sentence for the problem', async () => {
    const writes: string[] = [];
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text: string) => void writes.push(text));
    const {fixture, element, cardEl, openMoveMenu} = await render(boardOf([interview, benchmarks]));
    await openMoveMenu('RS-2');
    [...element.querySelectorAll<HTMLButtonElement>('.pop.menu button')].find((button) => button.textContent === 'In review')!.click();
    await serve(fixture, boardOf([interview, benchmarks]), (request) =>
      request.flush(
        {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, detail: 'KeyError: lane', instance: 'req-4b1e7c9d2a6f8035'},
        {status: 500, statusText: 'Internal Server Error'},
      ),
    );
    const refused = cardEl('RS-2').querySelector<HTMLElement>('.refused')!;
    expect(visibleText(refused.querySelector('[role=alert]'))).toBe('baton could not do this (unavailable). Try again; if it keeps failing, copy the details for your admin.');
    const copy = [...refused.querySelectorAll<HTMLButtonElement>('button')].find((one) => visibleText(one) === 'Copy details')!;
    expect(copy.classList.contains('quiet')).toBe(true);
    copy.click();
    await fixture.whenStable();
    expect(writes[0]).toMatch(/^type: unavailable\nstatus: 500\ntime: \S+\nrequest: req-4b1e7c9d2a6f8035$/);
  });

  it('opens the run from the sheet of a card whose item has one, and offers no run for an item without', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, benchmarks]));
    const sheetLinks = async (id: string) => {
      cardEl(id).querySelector<HTMLButtonElement>('.wlink')!.click();
      await fixture.whenStable();
      return [...element.querySelectorAll<HTMLAnchorElement>('bt-sheet [sheet-actions] a')].map((link) => [link.textContent?.trim(), link.getAttribute('href')]);
    };
    expect(await sheetLinks('RS-2')).toEqual([
      ['Open the item', '/items/RS-2'],
      ['Open the run', '/items/RS-2/run'],
    ]);
    expect(await sheetLinks('RS-1')).toEqual([['Open the item', '/items/RS-1']]);
  });

  it('sets the sheet’s actions apart on one line, so they never read as one joined bar', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, benchmarks]));
    cardEl('RS-1').querySelector<HTMLButtonElement>('.wlink')!.click();
    await fixture.whenStable();
    const boxes = [...element.querySelectorAll<HTMLElement>('bt-sheet [sheet-actions] .btn')].map((action) => [action.textContent?.trim(), action.getBoundingClientRect()] as const);
    expect(boxes.map(([name]) => name)).toEqual(['Open the item', 'Move to…', 'Give to…']);
    const gaps = boxes.slice(1).map(([, box], index) => Math.round(box.left - boxes[index][1].right));
    // --space-2, the gap of every sheet's footer.
    expect(gaps).toEqual([8, 8]);
    expect(new Set(boxes.map(([, box]) => Math.round(box.top))).size).toBe(1);
  });

  // AC-371 (in part: teams after people, Find a person): Give to… lists people with their load and says what changes first
  it('gives a card with Give to…: the people with their load, then what changes, and the move with the reason', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, volumes]));
    cardEl('DAT-1').querySelector<HTMLButtonElement>('.grab button')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    expect(dialog.open).toBe(true);
    expect(visibleText(dialog.querySelector('h1'))).toBe('Give EU fee volumes to…');
    // Ben has it now and is away: he is shown, not selectable, and his away date is in what changes.
    expect(dialog.querySelector<HTMLInputElement>('input[value="person:mbr_ben"]')?.disabled).toBe(true);
    dialog.querySelector<HTMLInputElement>('input[value="person:mbr_ana"]')!.click();
    await fixture.whenStable();
    expect(visibleText(dialog.querySelector('.consequences li'))).toBe('Ben Okafor is away until Jan 6 and sees your reason when back.');
    const reason = dialog.querySelector('textarea')!;
    reason.value = 'Ben is away until Jan 6.';
    reason.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(http().match((request) => request.url.endsWith(':move'))).toEqual([]);
    dialog.querySelector<HTMLButtonElement>('button.primary')!.click();
    let sent: unknown = null;
    await serve(fixture, boardOf([interview, volumes]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...volumes, responsible: {kind: 'person', member: ana, team: null, agent: null}}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: volumes.version, responsible: {member: 'mbr_ana'}, assignment_reason: 'Ben is away until Jan 6.'});
    expect(visibleText(element.querySelector('.toast .msg'))).toBe('Given to Ana Ruiz. Ben sees your reason when back.');
  });

  it('puts keyboard focus back on the card’s Give to… when baton refuses the give, with the refusal in the card', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview, volumes]));
    const give = () => cardEl('DAT-1').querySelector<HTMLButtonElement>('.grab button')!;
    give().focus();
    give().click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    dialog.querySelector<HTMLInputElement>('input[value="person:mbr_ana"]')!.click();
    await fixture.whenStable();
    const reason = dialog.querySelector('textarea')!;
    reason.value = 'Ana knows the volumes data.';
    reason.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    dialog.querySelector<HTMLButtonElement>('button.primary')!.click();
    // The card shows on Ana's lane at once, while baton has not answered yet.
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    expect(cardEl('DAT-1').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ana Ruiz');
    await serve(fixture, boardOf([interview, volumes]), (request) =>
      request.flush(
        {type: 'https://baton.firefly.dev/problems/work-in-progress', title: 'Work in progress', status: 409, slug: 'work-in-progress', detail: "Another member holds this item's lock.", holder: {member: ben, your_other_session: false}},
        {status: 409, statusText: 'Conflict'},
      ),
    );
    expect(cardEl('DAT-1').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ben Okafor');
    expect(visibleText(cardEl('DAT-1').querySelector('.refused [role=alert]'))).toBe('Ben Okafor is working on it: ask for a handoff instead.');
    expect(document.activeElement).toBe(give());
  });

  it('offers the project’s people in Give to… on a board grouped by plan, and keeps the card in place until baton answers', async () => {
    const byPlan = boardOf([volumes], {by: 'plan', lane_moves: false});
    const planBoard: Board = {...byPlan, lanes: [{...byPlan.lanes[2], key: 'plan:P-1', kind: 'plan', label: 'EU fee launch plan', holder: null}]};
    // The project's grants: Ana has a role in it, Tom only views it.
    grants = [
      {member: ana, role: 'contributor'},
      {member: {id: 'mbr_tom', display_name: 'Tom Nguyen'}, role: 'viewer'},
    ];
    const {fixture, element, cardEl} = await render(planBoard);
    grants = [];
    cardEl('DAT-1').querySelector<HTMLButtonElement>('.grab button')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const dialog = element.querySelector('bt-give-dialog dialog') as HTMLDialogElement;
    const people = [...dialog.querySelectorAll<HTMLInputElement>('input[value^="person:"]')].map((input) => input.value);
    expect(people).toEqual(['person:mbr_ana', 'person:mbr_ben']);
    dialog.querySelector<HTMLInputElement>('input[value="person:mbr_ana"]')!.click();
    await fixture.whenStable();
    const reason = dialog.querySelector('textarea')!;
    reason.value = 'Ana knows the volumes data.';
    reason.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    dialog.querySelector<HTMLButtonElement>('button.primary')!.click();
    await fixture.whenStable();
    // Lanes by plan only group, so the card does not jump to a person's lane the board does not have.
    expect(cardEl('DAT-1')).not.toBeNull();
    expect(http().match((request) => request.url.endsWith(':move')).length).toBe(1);
  });

  it('cannot move cards or add work at a past moment', async () => {
    const {element, cardEl} = await render(boardOf([interview], {read_only: true, read_only_reason: 'as_of'}));
    expect(cardEl('RS-1').querySelector('.grab')).toBeNull();
    expect(cardEl('RS-1').hasAttribute('draggable')).toBe(false);
    expect(element.querySelector('.page-head .btn.primary')).toBeNull();
  });

  it('shows a column the reader turns on, remembers it for them in this project, and puts it in the address', async () => {
    const {fixture, element, heads} = await render(boardOf([interview, backlog]), {signedIn: true});
    expect(heads()).toEqual(['Ready', 'In progress', 'In review', 'Done']);
    const backlogBox = [...element.querySelectorAll<HTMLInputElement>('#work-view input[type=checkbox]')].find((box) => box.parentElement?.textContent?.trim() === 'Backlog')!;
    backlogBox.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    expect(localStorage.getItem(REMEMBERED)).toBe('backlog,ready,in_progress,blocked,in_review,done');
    expect(decodeURIComponent(TestBed.inject(Router).url)).toBe('/?columns=backlog,ready,in_progress,blocked,in_review,done');
    expect(heads()).toEqual(['Backlog', 'Ready', 'In progress', 'In review', 'Done']);
  });

  it('opens on the columns this person last chose here, and writes them into the address', async () => {
    localStorage.setItem(REMEMBERED, 'backlog,ready,in_progress,blocked,in_review');
    const {heads} = await render(boardOf([interview, backlog]), {signedIn: true});
    expect(heads()).toEqual(['Backlog', 'Ready', 'In progress', 'In review']);
    expect(decodeURIComponent(TestBed.inject(Router).url)).toBe('/?columns=backlog,ready,in_progress,blocked,in_review');
  });

  it('shows the columns a shared address names over the ones this person remembers', async () => {
    localStorage.setItem(REMEMBERED, 'backlog,ready,in_progress,blocked,in_review');
    const {heads} = await render(boardOf([interview, backlog]), {signedIn: true, columns: 'ready,in_progress,blocked,in_review,done'});
    expect(heads()).toEqual(['Ready', 'In progress', 'In review', 'Done']);
  });

  it('leads an empty board with Add work item and Start from a plan, and the devkit import as a second way', async () => {
    const {element} = await render(boardOf([]));
    const empty = element.querySelector('section.empty')!;
    expect(empty.querySelector('h2')?.textContent).toBe('Add the first piece of work');
    expect([...empty.querySelectorAll('.page-actions .btn')].map((one) => one.textContent?.trim())).toEqual(['Add work item', 'Start from a plan']);
    expect(empty.querySelector('a.btn')?.getAttribute('href')).toBe('/projects/acme/eu-fee-launch/work/plans');
    expect(empty.querySelector('code')?.textContent).toBe('baton import devkit <path>');
    expect(empty.textContent).not.toMatch(/~|\.handoff/);
  });

  it('shows an added item: the toast says where it went, and focus moves to its card', async () => {
    const {fixture, element, cardEl} = await render(boardOf([interview]));
    const added = card('RS-9', 'IT fees', 'ready', {responsible: null});
    fixture.debugElement.query(By.directive(AddItemDialog)).componentInstance.added.emit({item: {id: 'RS-9'}, toast: 'Added IT fees to Ready, with nobody on it yet.', state: 'ready'});
    await serve(fixture, boardOf([interview, added]));
    expect(visibleText(element.querySelector('.toast .msg'))).toBe('Added IT fees to Ready, with nobody on it yet.');
    expect(document.activeElement).toBe(cardEl('RS-9'));
  });

  it('offers to show the backlog when the item went to a hidden Backlog', async () => {
    const {fixture, element, heads} = await render(boardOf([interview]), {signedIn: true});
    fixture.debugElement.query(By.directive(AddItemDialog)).componentInstance.added.emit({item: {id: 'DAT-9'}, toast: 'Added Volume check for IT to Backlog.', state: 'backlog'});
    await serve(fixture, boardOf([interview]));
    const action = element.querySelector('.toast .btn') as HTMLButtonElement;
    expect(action.textContent?.trim()).toBe('Show the backlog');
    action.click();
    await serve(fixture, boardOf([interview]));
    expect(heads()[0]).toBe('Backlog');
  });

  it('opens the list for view=list, with the same filters', async () => {
    await render(boardOf([interview]), {view: 'list'});
    expect(TestBed.inject(Router).url).toBe('/projects/acme/eu-fee-launch/work/list');
  });
});
