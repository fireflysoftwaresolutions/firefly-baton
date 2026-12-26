import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {HttpHeaders} from '@angular/common/http';
import {Router} from '@angular/router';
import {type TestRequest} from '@angular/common/http/testing';
import {page, userEvent} from 'vitest/browser';
import {ToastOutlet, type Board, type BoardCard, type Me} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {WorkPage} from './work';

// The work board's moves and its address (console.md, Work): a move is the item's own transition, a move to another
// person's lane gives the card to them, and the filters travel in the address.

const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
const person = (member: typeof ben) => ({kind: 'person' as const, member, team: null, agent: null});

/** DOC-3 is ready: its state machine allows In progress, and Blocked with a reason; never Done straight away. */
const ready = [
  {event: 'start', to: 'in_progress', needs_reason: false},
  {event: 'block', to: 'blocked', needs_reason: true},
] as BoardCard['moves'];
const card = (id: string, title: string, holder: typeof ben, extra: Partial<BoardCard> = {}): BoardCard => ({
  id,
  title,
  type: 'document',
  source: {id: 'src_report', kind: 'documents', name: 'EU fee report.docx'},
  state: 'ready',
  responsible: person(holder),
  priority: 'normal',
  overdue: false,
  labels: [],
  more_labels: 0,
  marks: [],
  take_requested: false,
  rank: '0',
  version: 3,
  moves: ready,
  ...extra,
});
const doc3 = card('DOC-3', 'Fee table summary', ben);
const dat5 = card('DAT-5', 'DE fee volumes', cara, {type: 'analysis', source: {id: 'src_o', kind: 'dataset', name: 'sales.orders'}});
/** Ben's request to take DAT-5, which Lea decides because she answers for it (MoveResult.take_request). */
const takeDat5 = {
  id: 'req_01jfb0q4z6x8n2m4k6h8g0f2t5',
  kind: 'take',
  project: 'prj_eu',
  subject: 'item:DAT-5',
  run: null,
  from: {member: ben, agent: null},
  to: {member: lea, team: null, agent: null},
  text: {text: 'I have the DE volumes open'},
  due_at: '2026-12-22T09:42:05Z',
  state: 'open',
  created_at: '2026-12-21T09:42:05Z',
  version: 1,
  take: {unit: 'item:DAT-5', for: 'person', decider_basis: 'accountable', passed_over: []},
};
/** The organization's work item types, for the board's Type filter. */
const types = [
  {key: 'research', name: 'Research', prefix: 'RS'},
  {key: 'document', name: 'Document', prefix: 'DOC'},
  {key: 'analysis', name: 'Analysis', prefix: 'DAT'},
];

const STATES: BoardCard['state'][] = ['ready', 'in_progress', 'blocked', 'in_review', 'done'];
const LABELS: Record<string, string> = {ready: 'Ready', in_progress: 'In progress', blocked: 'Blocked', in_review: 'In review', done: 'Done'};
function boardOf(cards: BoardCard[]): Board {
  const lane = (key: string, kind: 'unassigned' | 'person', label: string, member: typeof ben | null) => ({
    key,
    kind,
    label,
    holder: member ? {...person(member), away_until: null} : null,
    load: null,
    cells: STATES.map((state) => {
      const here = cards.filter((one) => (one.responsible?.member?.id ?? 'unassigned') === key && one.state === state);
      return {state, count: here.length, over_limit: false, next_cursor: null, cards: here};
    }),
  });
  return {
    scope: {kind: 'project', id: 'prj_eu', label: 'EU fee launch'},
    by: 'person',
    columns: STATES.map((state) => ({state, label: LABELS[state], count: 0, limit: null, lane_limit: null, over_limit: false})),
    lanes: [lane('unassigned', 'unassigned', 'Nobody yet', null), lane('mbr_ben', 'person', 'Ben Okafor', ben), lane('mbr_cara', 'person', 'Cara Lind', cara)],
    read_only: false,
    lane_moves: true,
    generated_at: '2026-12-21T09:42:05Z',
  } as Board;
}

/** The same work grouped by plan: the cards in P-7's lane, nothing yet in P-9's. A plan's lane only groups its cards: it takes no drop. */
function byPlan(cards: BoardCard[]): Board {
  const lane = (key: string, label: string, here: BoardCard[]) => ({
    key,
    kind: 'plan' as const,
    label,
    holder: null,
    load: null,
    cells: STATES.map((state) => {
      const inCell = here.filter((one) => one.state === state);
      return {state, count: inCell.length, over_limit: false, next_cursor: null, cards: inCell};
    }),
  });
  return {...boardOf([]), by: 'plan', lane_moves: false, lanes: [lane('P-7', 'P-7 EU fee study', cards), lane('P-9', 'P-9 Pricing interviews', [])]} as Board;
}

@Component({
  imports: [WorkPage, ToastOutlet],
  template: `<bt-work-page org="acme" project="eu-fee-launch" [by]="by()" [responsible]="responsible()" [type]="type()" /><bt-toasts />`,
})
class Host {
  readonly by = signal<string | undefined>(undefined);
  readonly responsible = signal<string | undefined>(undefined);
  readonly type = signal<string | undefined>(undefined);
}

/** What a read of a past moment answers with its board: the moment it resolved to and its journal position. */
let boardHeaders: HttpHeaders | undefined;

/** Answers what the page asks: the board, the project's grants, and each move with `onMove`. */
async function serve(fixture: {whenStable(): Promise<unknown>}, board: Board, onMove?: (request: TestRequest) => void, onBoard?: (request: TestRequest) => void) {
  for (let round = 0; round < 6; round++) {
    for (const request of http().match(() => true)) {
      const url = request.request.url;
      if (url === '/v1/board') {
        onBoard?.(request);
        request.flush(board, {headers: boardHeaders});
      } else if (url.endsWith(':move')) onMove?.(request);
      else if (url.endsWith('/grants')) request.flush([]);
      else if (url === '/v1/item-types') request.flush(types);
      else request.flush({items: [], next_cursor: null});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function render(board: Board, reader: typeof ben = lea, address: {by?: string; responsible?: string; type?: string; as_of?: string} = {}, onBoard?: (request: TestRequest) => void) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  if (address.as_of) await TestBed.inject(Router).navigateByUrl(`/?as_of=${address.as_of}`);
  const session = TestBed.inject(ConsoleSession);
  const signing = session.load();
  const base = me('member');
  const signedIn: Me = {...base, member: {...base.member!, id: reader.id, display_name: reader.display_name}};
  answer('/v1/me', signedIn);
  await signing;
  const projects = TestBed.inject(Projects);
  const loading = projects.load();
  http().expectOne((request) => request.url === '/v1/projects').flush({items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu', your_role: 'maintainer'})], next_cursor: null});
  await loading;
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.by.set(address.by);
  fixture.componentInstance.responsible.set(address.responsible);
  fixture.componentInstance.type.set(address.type);
  await serve(fixture, board, undefined, onBoard);
  const element = fixture.nativeElement as HTMLElement;
  const cardEl = (id: string) => element.querySelector(`[id$="-c-${id}"]`) as HTMLElement;
  const cell = (label: string) => [...element.querySelectorAll<HTMLElement>('.wb-col')].find((one) => one.getAttribute('aria-label') === label)!;
  const placeOf = (id: string) => cardEl(id).closest('.wb-col')?.getAttribute('aria-label');
  /** Drags a card onto a cell, as a pointer does: dragstart on the card, dragover and drop on the cell. */
  const drag = async (id: string, to: string) => {
    const transfer = new DataTransfer();
    cardEl(id).dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: transfer}));
    await fixture.whenStable();
    cell(to).dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    cell(to).dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    cardEl(id)?.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: transfer}));
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  };
  /** Types a reason into the open reason dialog and confirms it with its primary action. */
  const giveReason = async (reason: string) => {
    const dialog = element.querySelector('bt-reason-dialog dialog[open]') as HTMLDialogElement;
    const field = dialog.querySelector('textarea')!;
    field.value = reason;
    field.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    dialog.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await fixture.whenStable();
  };
  /** Opens the Move to menu from the sheet of the card open in it, and returns the menu. */
  const moveTo = async () => {
    [...element.querySelectorAll<HTMLButtonElement>('bt-sheet button')].find((button) => button.textContent?.trim() === 'Move to…')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    return element.querySelector<HTMLElement>('.pop.menu')!;
  };
  /** Opens a card's sheet with its title, then its Move to menu. */
  const openMoveTo = async (id: string) => {
    cardEl(id).querySelector<HTMLButtonElement>('.wlink')!.click();
    await fixture.whenStable();
    return moveTo();
  };
  return {fixture, element, cardEl, cell, placeOf, drag, giveReason, moveTo, openMoveTo};
}

/** A menu's groups and its choices, in order. */
const groupsOf = (menu: HTMLElement) => [...menu.querySelectorAll('.pick-group')].map((group) => group.textContent?.trim());
const choicesOf = (menu: HTMLElement) => [...menu.querySelectorAll('button')].map((button) => button.textContent?.trim());

const moves = () => http().match((request) => request.url.endsWith(':move'));

describe('WorkPage moves', () => {
  it('refuses a drag the item’s state machine forbids, naming the moves it allows, and blocks it from Move to with a reason, as the API would (AC-312)', async () => {
    const {fixture, element, cardEl, placeOf, drag, giveReason} = await render(boardOf([doc3, dat5]), ben);
    // Ready to Done is no transition of the item: the card springs back to Ready, says where it can go, and nothing is sent.
    await drag('DOC-3', 'Done, Ben Okafor (you)');
    expect(moves()).toEqual([]);
    expect(placeOf('DOC-3')).toBe('Ready, Ben Okafor (you)');
    expect(cardEl('DOC-3').querySelector('.refused')?.textContent?.trim()).toBe('Fee table summary cannot go from Ready to Done. It can go to In progress or Blocked.');

    // The Move to menu, from the card's sheet, offers only the moves its state machine allows; the keyboard picks one.
    cardEl('DOC-3').querySelector<HTMLButtonElement>('.wlink')!.click();
    await fixture.whenStable();
    [...element.querySelectorAll<HTMLButtonElement>('bt-sheet button')].find((button) => button.textContent?.trim() === 'Move to…')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const menu = element.querySelector('.pop.menu')!;
    const columns = [...menu.querySelectorAll('button')].map((button) => button.textContent?.trim()).filter((text) => Object.values(LABELS).includes(text ?? ''));
    expect(columns).toEqual(['In progress', 'Blocked']);
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.trim() === 'Blocked')!.focus();
    await userEvent.keyboard('{Enter}');
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));

    // Blocked asks for a reason, and the move sends the item's own transition with it and the version read.
    expect(visibleText(element.querySelector('bt-reason-dialog dialog[open] h1'))).toBe('Move “Fee table summary” to Blocked?');
    expect(moves()).toEqual([]);
    await giveReason('Waiting for the fee table');
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, state: 'blocked', version: 4, moves: []}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: 3, event: 'block', reason: 'Waiting for the fee table'});
    expect(placeOf('DOC-3')).toBe('Blocked, Ben Okafor (you)');
    // A screen reader hears the move from the toasts' polite status region.
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('Moved “Fee table summary” to Blocked.');
  });

  it('gives a card dragged to another person’s lane to that person, with the reason, and sends no transition (AC-313 (in part: the journal entry and notice, which the server makes))', async () => {
    const {fixture, element, placeOf, drag, giveReason} = await render(boardOf([doc3, dat5]), lea);
    await drag('DOC-3', 'Ready, Cara Lind');
    // Ben has it: the board asks first, naming who is told.
    const dialog = element.querySelector('bt-reason-dialog dialog[open]')!;
    expect(visibleText(dialog.querySelector('h1'))).toBe('Give “Fee table summary” to Cara Lind?');
    expect(visibleText(dialog)).toContain('Ben Okafor is told, with your reason.');
    expect(moves()).toEqual([]);
    await giveReason('Cara has the DE figures');
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, responsible: person(cara), version: 4}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: 3, responsible: {member: 'mbr_cara'}, assignment_reason: 'Cara has the DE figures'});
    expect(placeOf('DOC-3')).toBe('Ready, Cara Lind');
  });

  it('asks to take a card dragged into the mover’s own lane, leaves it in its lane marked, and says who decides (AC-313 (in part: the journal entry and notice, which the server makes))', async () => {
    const {fixture, element, cardEl, placeOf, drag, giveReason} = await render(boardOf([doc3, dat5]), ben);
    await drag('DAT-5', 'Ready, Ben Okafor (you)');
    // Cara has it: Ben asks to take it, with his reason, which baton turns into a take request when he may not assign it.
    const dialog = element.querySelector('bt-reason-dialog dialog[open]')!;
    expect(visibleText(dialog.querySelector('h1'))).toBe('Take “DE fee volumes”?');
    expect(moves()).toEqual([]);
    await giveReason('I have the DE volumes open');
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...dat5, take_requested: true, take_requested_by: ben}, take_request: takeDat5, warnings: []});
    });
    expect(sent).toEqual({base_version: 3, responsible: {member: 'mbr_ben'}, assignment_reason: 'I have the DE volumes open'});
    // The request changes nobody's work: the card is back in Cara's lane, marked, and the toast names who decides.
    expect(placeOf('DAT-5')).toBe('Ready, Cara Lind');
    expect(visibleText(cardEl('DAT-5'))).toContain('Ben asks to take');
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('You asked to take “DE fee volumes”. Lea Park decides; until then it stays with Cara Lind.');
  });

  it('names the decider who has the request and each decider skipped as away, with the day they are back (AC-305)', async () => {
    const {fixture, element, drag, giveReason} = await render(boardOf([doc3, dat5]), ben);
    await drag('DAT-5', 'Ready, Ben Okafor (you)');
    await giveReason('I have the DE volumes open');
    // Lea, a maintainer who decides, is away until Jan 5, so the request went to Raj, the other one.
    const raj = {id: 'mbr_raj', display_name: 'Raj Mehta'};
    const passedOver = {...takeDat5, to: {member: raj, team: null, agent: null}, take: {...takeDat5.take, decider_basis: 'maintainer', passed_over: [{member: lea, reason: 'away', until: '2027-01-05'}]}};
    await serve(fixture, boardOf([doc3, dat5]), (request) => request.flush({item: {}, card: {...dat5, take_requested: true, take_requested_by: ben}, take_request: passedOver, warnings: []}));
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('You asked to take “DE fee volumes”. Raj Mehta has your request. Lea Park is away until Jan 5. Until then it stays with Cara Lind.');
  });
});

describe('WorkPage lanes', () => {
  it('keeps a card dragged towards another plan in its plan’s lane, offers columns and its place in Move to, and by person the people and Nobody yet (AC-347)', async () => {
    const {fixture, element, cardEl, cell, placeOf, moveTo, openMoveTo} = await render(byPlan([doc3]), lea, {by: 'plan'});
    // Lanes by plan only group the cards: P-9's lane accepts no drop, nothing is sent, and DOC-3 stays in P-7's lane.
    const transfer = new DataTransfer();
    cardEl('DOC-3').dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: transfer}));
    await fixture.whenStable();
    const p9 = cell('Ready, P-9 Pricing interviews');
    p9.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(p9.dataset['drop']).toBe('no');
    p9.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    cardEl('DOC-3').dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: transfer}));
    await serve(fixture, byPlan([doc3]));
    expect(moves()).toEqual([]);
    expect(placeOf('DOC-3')).toBe('Ready, P-7 EU fee study');

    // Its Move to menu offers the columns its state machine allows and the top of its column, and no lane.
    const menu = await openMoveTo('DOC-3');
    expect(groupsOf(menu)).toEqual(['Column', 'Place']);
    expect(choicesOf(menu)).toEqual(['In progress', 'Blocked', 'Top of Ready']);
    // Choosing the grouping elsewhere on the page closes the menu.
    await userEvent.click(element.querySelector('h1')!);
    await fixture.whenStable();
    expect(menu.matches(':popover-open')).toBe(false);

    // Grouped by person, the same menu, from the sheet still open, lists the lanes Lea may move DOC-3 to: Nobody yet and Cara.
    fixture.componentInstance.by.set('person');
    await serve(fixture, boardOf([doc3, dat5]));
    expect(placeOf('DOC-3')).toBe('Ready, Ben Okafor');
    await moveTo();
    expect(groupsOf(menu)).toEqual(['Column', 'Give to', 'Place']);
    expect(choicesOf(menu)).toEqual(['In progress', 'Blocked', 'Nobody yet', 'Cara Lind', 'Top of Ready']);
  });

  it('moves another person’s card to Nobody yet from Move to with the reason the API asks for', async () => {
    const {fixture, element, placeOf, giveReason, openMoveTo} = await render(boardOf([doc3, dat5]), lea);
    const menu = await openMoveTo('DOC-3');
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.trim() === 'Nobody yet')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    const dialog = element.querySelector('bt-reason-dialog dialog[open]');
    // D1045: like any move that takes a card from its responsible, it asks first, in these words.
    expect(visibleText(dialog?.querySelector('h1') ?? null)).toBe('Move Fee table summary to Nobody yet?');
    expect([...(dialog?.querySelectorAll('p.lead') ?? [])].map((line) => visibleText(line))).toEqual(['It waits in Nobody yet; anyone in EU fee launch can ask to take it.', 'Ben Okafor is told, with your reason.']);
    expect([...(dialog?.querySelectorAll('.actions button') ?? [])].map((button) => visibleText(button))).toEqual(['Keep it with Ben', 'Move it to Nobody yet']);
    expect(moves()).toEqual([]);
    await giveReason('Ben moved to the pricing study');
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, responsible: null, version: 4}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: 3, responsible: null, assignment_reason: 'Ben moved to the pricing study'});
    expect(placeOf('DOC-3')).toBe('Ready, Nobody yet');
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('Moved “Fee table summary” to Nobody yet. Ben Okafor is told.');
  });

  it('gives a card moved to Nobody yet back with the toast’s Undo, the move’s reason recorded as an undo', async () => {
    const {fixture, element, placeOf, giveReason, openMoveTo} = await render(boardOf([doc3, dat5]), lea);
    const menu = await openMoveTo('DOC-3');
    [...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.trim() === 'Nobody yet')!.click();
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
    await giveReason('Ben moved to the pricing study');
    await serve(fixture, boardOf([doc3, dat5]), (request) => request.flush({item: {}, card: {...doc3, responsible: null, version: 4}, take_request: null, warnings: []}));
    expect(placeOf('DOC-3')).toBe('Ready, Nobody yet');
    const toast = element.querySelector('bt-toasts [role=status]')!;
    expect(visibleText(toast.querySelector('.msg'))).toBe('Moved “Fee table summary” to Nobody yet. Ben Okafor is told.');
    expect(toast.querySelector('.btn.undo')?.textContent).toBe('Undo');
    (toast.querySelector('.btn.undo') as HTMLButtonElement).click();
    await fixture.whenStable();
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, version: 5}, take_request: null, warnings: []});
    });
    // Nobody yet to Ben replaces nobody, so baton needs no reason; the move's own one goes with it, named as an undo.
    expect(sent).toEqual({base_version: 4, responsible: {member: 'mbr_ben'}, assignment_reason: 'Undo of the move to Nobody yet: Ben moved to the pricing study'});
    expect(placeOf('DOC-3')).toBe('Ready, Ben Okafor');
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('Gave “Fee table summary” back to Ben Okafor.');
  });

  it('undoes a card dragged across to In progress, Nobody yet whole: back to Ready and to Ben, and says both', async () => {
    const {fixture, element, placeOf, drag, giveReason} = await render(boardOf([doc3, dat5]), lea);
    await drag('DOC-3', 'In progress, Nobody yet');
    await giveReason('Ben moved to the pricing study');
    // In progress goes back to Ready by release, which needs no reason.
    const started = [
      {event: 'release', to: 'ready', needs_reason: false},
      {event: 'submit', to: 'in_review', needs_reason: false},
      {event: 'block', to: 'blocked', needs_reason: true},
    ] as BoardCard['moves'];
    await serve(fixture, boardOf([doc3, dat5]), (request) => request.flush({item: {}, card: {...doc3, state: 'in_progress', responsible: null, version: 4, moves: started}, take_request: null, warnings: []}));
    expect(placeOf('DOC-3')).toBe('In progress, Nobody yet');
    const toast = element.querySelector('bt-toasts [role=status]')!;
    expect(visibleText(toast.querySelector('.msg'))).toBe('Moved “Fee table summary” to In progress, Nobody yet. Ben Okafor is told.');
    (toast.querySelector('.btn.undo') as HTMLButtonElement).click();
    await fixture.whenStable();
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, version: 5}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: 4, event: 'release', responsible: {member: 'mbr_ben'}, assignment_reason: 'Undo of the move to Nobody yet: Ben moved to the pricing study'});
    expect(placeOf('DOC-3')).toBe('Ready, Ben Okafor');
    expect(visibleText(element.querySelector('bt-toasts [role=status] .msg'))).toBe('Gave “Fee table summary” back to Ben Okafor, in Ready.');
  });

  it('offers no Undo for a card dragged across to Nobody yet when its column cannot go back without a reason', async () => {
    const inProgress = card('DOC-3', 'Fee table summary', ben, {state: 'in_progress', moves: [{event: 'submit', to: 'in_review', needs_reason: false}] as BoardCard['moves']});
    const {fixture, element, placeOf, drag, giveReason} = await render(boardOf([inProgress, dat5]), lea);
    await drag('DOC-3', 'In review, Nobody yet');
    await giveReason('Ben moved to the pricing study');
    // In review goes back to In progress only by asking for changes, which needs its own reason.
    const reviewed = [{event: 'request_changes', to: 'in_progress', needs_reason: true}] as BoardCard['moves'];
    await serve(fixture, boardOf([inProgress, dat5]), (request) => request.flush({item: {}, card: {...inProgress, state: 'in_review', responsible: null, version: 4, moves: reviewed}, take_request: null, warnings: []}));
    expect(placeOf('DOC-3')).toBe('In review, Nobody yet');
    const toast = element.querySelector('bt-toasts [role=status]')!;
    expect(visibleText(toast.querySelector('.msg'))).toBe('Moved “Fee table summary” to In review, Nobody yet. Ben Okafor is told.');
    expect(toast.querySelector('.btn.undo')).toBeNull();
  });

  it('opens Move to from a card’s sheet on a phone, where the sheet is modal, and reaches Nobody yet’s dialog from it', async () => {
    await page.viewport(390, 844);
    try {
      const {fixture, element, cardEl, moveTo} = await render(boardOf([doc3, dat5]), lea);
      cardEl('DOC-3').querySelector<HTMLButtonElement>('.wlink')!.click();
      await fixture.whenStable();
      expect(element.querySelector('bt-sheet dialog')?.matches(':modal')).toBe(true);
      const menu = await moveTo();
      expect(menu.matches(':popover-open')).toBe(true);
      expect(choicesOf(menu)).toEqual(['In progress', 'Blocked', 'Nobody yet', 'Cara Lind', 'Top of Ready']);
      // A real pointer: a choice the modal sheet leaves inert cannot be clicked.
      await userEvent.click([...menu.querySelectorAll<HTMLButtonElement>('button')].find((button) => button.textContent?.trim() === 'Nobody yet')!);
      await fixture.whenStable();
      await new Promise((resolve) => setTimeout(resolve));
      expect(visibleText(element.querySelector('bt-reason-dialog dialog[open] h1'))).toBe('Move Fee table summary to Nobody yet?');
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('hands back the mover’s own card dragged to Nobody yet, with a reason', async () => {
    const {fixture, element, placeOf, drag, giveReason} = await render(boardOf([doc3, dat5]), ben);
    await drag('DOC-3', 'Ready, Nobody yet');
    const dialog = element.querySelector('bt-reason-dialog dialog[open]');
    expect(visibleText(dialog?.querySelector('h1') ?? null)).toBe('Hand back “Fee table summary”?');
    expect(visibleText(dialog)).toContain('It goes back to nobody, and anyone in EU fee launch can ask to take it.');
    expect(moves()).toEqual([]);
    await giveReason('I am on the pricing study now');
    let sent: unknown = null;
    await serve(fixture, boardOf([doc3, dat5]), (request) => {
      sent = request.request.body;
      request.flush({item: {}, card: {...doc3, responsible: null, version: 4}, take_request: null, warnings: []});
    });
    expect(sent).toEqual({base_version: 3, responsible: null, assignment_reason: 'I am on the pricing study now'});
    expect(placeOf('DOC-3')).toBe('Ready, Nobody yet');
  });
});

describe('WorkPage read-only', () => {
  afterEach(() => (boardHeaders = undefined));

  /** No way to move a card: no drag, no keyboard pick-up, no Give to on the card, no Move to or Give to in its sheet. */
  async function expectNoMove(view: Awaited<ReturnType<typeof render>>) {
    const {fixture, element, cardEl, drag} = view;
    const cards = [...element.querySelectorAll<HTMLElement>('bt-work-board [id*="-c-"]')];
    expect(cards.length).toBe(2);
    expect(cards.filter((one) => one.hasAttribute('draggable') || one.hasAttribute('tabindex') || one.querySelector('.grab'))).toEqual([]);
    await drag('DOC-3', 'In progress, Ben Okafor');
    expect(moves()).toEqual([]);
    cardEl('DOC-3').querySelector<HTMLButtonElement>('.wlink')!.click();
    await fixture.whenStable();
    expect([...element.querySelectorAll('bt-sheet [sheet-actions] .btn')].map((one) => visibleText(one as HTMLElement))).toEqual(['Open the item']);
  }

  it('shows the board of a past moment with its journal position and no way to move, reorder or give a card (AC-335)', async () => {
    boardHeaders = new HttpHeaders({'Baton-As-Of': '2026-12-20T16:00:00Z', 'Baton-Journal-Position': '1204330'});
    const view = await render({...boardOf([doc3, dat5]), read_only: true, read_only_reason: 'as_of'} as Board, lea, {as_of: '2026-12-20T16:00:00Z'});
    expect(TestBed.inject(TimeControl).resolvedMoment()).toBe('Dec 20, 17:00 (journal position 1,204,330)');
    await expectNoMove(view);
  });

  it('shows an archived project’s board read-only, with no way to move, reorder or give a card (AC-335)', async () => {
    const view = await render({...boardOf([doc3, dat5]), read_only: true, read_only_reason: 'archived_project'} as Board, lea);
    expect(visibleText(view.element.querySelector('.page-head'))).toContain('EU fee launch is archived: its board is read-only');
    await expectNoMove(view);
  });
});

describe('WorkPage address', () => {
  it('opens a shared address with its filters on, asks baton for only what they match, and shows them as chips (AC-310 (in part: that Ben sees only the items he may see, which the server’s board read decides))', async () => {
    let query: URLSearchParams | null = null;
    const {element} = await render(boardOf([]), ben, {responsible: 'unassigned', type: 'research'}, (request) => (query = request.request.params as unknown as URLSearchParams));
    const sentQuery = query as unknown as {get(name: string): string | null};
    expect([sentQuery.get('type'), sentQuery.get('responsible')]).toEqual(['research', 'unassigned']);
    expect([...element.querySelectorAll('.filters-on .chip > span')].map((chip) => chip.textContent)).toEqual(['Type: Research', 'Responsible: Nobody yet']);
  });

  it('puts the type a reader filters by into the board’s address (AC-310 (in part: that Ben sees only the items he may see, which the server’s board read decides))', async () => {
    const {fixture, element} = await render(boardOf([]), lea);
    const type = [...element.querySelectorAll<HTMLLabelElement>('#work-filter label')].find((label) => label.textContent?.trim().startsWith('Type'))?.querySelector('select');
    expect([...(type?.options ?? [])].map((option) => option.textContent?.trim())).toEqual(['Every type', 'Analysis', 'Document', 'Research']);
    type!.value = 'research';
    type!.dispatchEvent(new Event('change'));
    await fixture.whenStable();
    expect(decodeURIComponent(TestBed.inject(Router).url)).toBe('/?type=research');
  });
});
