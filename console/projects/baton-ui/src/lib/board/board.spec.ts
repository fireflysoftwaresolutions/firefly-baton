import {Component, signal, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Tips, isCut} from '../tooltip/tooltip';
import {WorkBoard} from './board';
import {type WorkCard, type WorkColumn, type WorkLane, type WorkMove, columnLoad, defaultRefusal, moveMenu, moveMessage, stepFrom} from './board-model';

const COLUMNS: WorkColumn[] = [
  {key: 'ready', label: 'Ready'},
  {key: 'in_progress', label: 'In progress', limit: 1},
  {key: 'in_review', label: 'In review', laneLimit: 2},
  {key: 'done', label: 'Done'},
];
const LANES: WorkLane[] = [
  {key: 'ana', name: 'Ana Ruiz', mark: {kind: 'person', name: 'Ana Ruiz'}},
  {key: 'ben', name: 'Ben Okafor', mark: {kind: 'person', name: 'Ben Okafor'}, note: {text: 'away until Jan 6', warn: true}},
];
/** The Nobody yet lane, which a board by person shows first. */
const NOBODY: WorkLane = {key: 'unassigned', name: 'Nobody yet', mark: {kind: 'nobody'}};
const card = (id: string, title: string, column: string, lane: string, extra: Partial<WorkCard> = {}): WorkCard => ({
  id,
  title,
  column,
  lane,
  meta: {icon: 'text-quote', kind: 'Research', source: 'EU fee benchmarks'},
  responsible: {person: lane === 'ana' ? 'Ana Ruiz' : 'Ben Okafor'},
  description: `${id}, ${column}`,
  ...extra,
});
const CARDS: WorkCard[] = [
  card('T-1', 'Interview two DE acquirers', 'ready', 'ana', {moves: ['in_progress'], due: {text: 'Due Jan 9', overdue: false}}),
  card('T-2', 'Fact check the DE and FR findings', 'in_progress', 'ana', {
    lockedBy: 'Ana’s Claude',
    responsible: {person: 'Ana Ruiz', agent: 'Claude'},
    notes: [{icon: 'route', text: 'Step 6 of 8'}],
    chips: [{kind: 'state', group: 'marks', state: 'sourceChanged'}],
  }),
  card('T-3', 'EU fee volumes on v13', 'in_review', 'ben', {meta: {icon: 'chart-column', kind: 'Analysis', source: 'sales.orders', key: true}, due: {text: 'Overdue, due Dec 20', overdue: true}}),
];

@Component({
  imports: [WorkBoard],
  template: `<bt-work-board [columns]="columns" [lanes]="lanes()" [cards]="cards()" [laneMoves]="laneMoves()" [readOnly]="readOnly()" (moved)="onMove($event)" (opened)="openedIds.push($event.id)" (give)="gives.push([$event.card.id, $event.to])" />`,
})
class Host {
  readonly columns = COLUMNS;
  readonly lanes = signal(LANES);
  readonly cards = signal(CARDS);
  readonly laneMoves = signal(true);
  readonly readOnly = signal(false);
  readonly moves: WorkMove[] = [];
  readonly openedIds: string[] = [];
  readonly gives: [string, string | null][] = [];
  readonly board = viewChild.required(WorkBoard);
  onMove(move: WorkMove): void {
    this.moves.push(move);
    this.cards.update((all) => all.map((one) => (one.id === move.card.id ? {...one, column: move.to.column, lane: move.to.lane} : one)));
  }
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const board = fixture.nativeElement.querySelector('bt-work-board') as HTMLElement;
  const cardEl = (id: string) => board.querySelector(`[id$="-c-${id}"]`) as HTMLElement;
  const columnOf = (id: string) => cardEl(id).closest('.wb-col')!.getAttribute('aria-label');
  const press = async (key: string) => {
    (document.activeElement as HTMLElement).dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}));
    await fixture.whenStable();
  };
  const status = () => board.querySelector('[role=status]')!.textContent;
  return {fixture, board, cardEl, columnOf, press, status, host: fixture.componentInstance};
}

/** A run of one letter in an element's font, as wide as it can be without passing a width. */
function wordOfWidth(element: HTMLElement, width: number): string {
  const probe = document.createElement('span');
  probe.style.cssText = 'position: absolute; white-space: nowrap; visibility: hidden';
  probe.style.font = getComputedStyle(element).font;
  document.body.append(probe);
  let word = 'm';
  while (true) {
    probe.textContent = `${word}m`;
    if (probe.getBoundingClientRect().width > width) break;
    word += 'm';
  }
  probe.remove();
  return word;
}

/** On how many lines a word of an element's text is drawn: more than one when a line breaks inside it. */
function linesOf(element: HTMLElement, word: string): number {
  const text = [...element.childNodes].find((node) => node.nodeType === Node.TEXT_NODE && node.textContent!.includes(word))!;
  const range = document.createRange();
  const start = text.textContent!.indexOf(word);
  range.setStart(text, start);
  range.setEnd(text, start + word.length);
  return new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size;
}

describe('board model', () => {
  it('counts a column against its limit and warns when it passes it', () => {
    expect(columnLoad(CARDS, COLUMNS[1])).toEqual({count: 1, limit: 1, over: false});
    expect(columnLoad([...CARDS, {column: 'in_progress'}], COLUMNS[1])).toEqual({count: 2, limit: 1, over: true});
    expect(columnLoad(CARDS, COLUMNS[0])).toEqual({count: 1, limit: null, over: false});
  });

  it('steps left and right between columns and up and down between lanes, and stops at the edges', () => {
    expect(stepFrom({column: 'ready', lane: 'ana'}, 'ArrowRight', COLUMNS, LANES, true)).toEqual({column: 'in_progress', lane: 'ana'});
    expect(stepFrom({column: 'ready', lane: 'ana'}, 'ArrowLeft', COLUMNS, LANES, true)).toBeNull();
    expect(stepFrom({column: 'ready', lane: 'ana'}, 'ArrowDown', COLUMNS, LANES, true)).toEqual({column: 'ready', lane: 'ben'});
    expect(stepFrom({column: 'ready', lane: 'ana'}, 'ArrowDown', COLUMNS, LANES, false)).toBeNull();
  });

  it('offers in Move to only the columns the state machine allows, the other people, and the top of its column', () => {
    const menu = moveMenu(CARDS[0], COLUMNS, LANES, true);
    expect(menu.columns.map((one) => one.label)).toEqual(['In progress']);
    expect(menu.lanes.map((one) => one.name)).toEqual(['Ben Okafor']);
    expect(menu.top?.label).toBe('Ready');
    expect(moveMenu(CARDS[1], COLUMNS, LANES, true).lanes).toEqual([]);
    expect(moveMenu(CARDS[0], COLUMNS, LANES, false).lanes).toEqual([]);
  });

  it('offers Nobody yet in Move to beside the other people when lanes are people', () => {
    expect(moveMenu(CARDS[0], COLUMNS, [NOBODY, ...LANES], true).lanes.map((one) => one.name)).toEqual(['Nobody yet', 'Ben Okafor']);
    expect(moveMenu({...CARDS[0], lane: 'unassigned', responsible: null}, COLUMNS, [NOBODY, ...LANES], true).lanes.map((one) => one.name)).toEqual(['Ana Ruiz', 'Ben Okafor']);
  });

  it('refuses a card another lane when lanes only group, the column move with it, and lets it change columns in its lane', () => {
    const refuse = defaultRefusal(COLUMNS, false);
    const stays = 'Interview two DE acquirers stays in its lane: lanes here only group the cards. Give to… changes who does it.';
    expect(refuse(CARDS[0], {column: 'ready', lane: 'ben'})).toBe(stays);
    expect(refuse(CARDS[0], {column: 'in_progress', lane: 'ben'})).toBe(stays);
    expect(refuse(CARDS[0], {column: 'in_progress', lane: 'ana'})).toBeNull();
    expect(defaultRefusal(COLUMNS, true)(CARDS[0], {column: 'ready', lane: 'ben'})).toBeNull();
  });

  it('confirms a move with where it went and a column over its limit', () => {
    const move: WorkMove = {card: CARDS[0], from: {column: 'ready', lane: 'ana'}, to: {column: 'in_progress', lane: 'ana'}, how: 'menu'};
    const after = [{column: 'in_progress'}, {column: 'in_progress'}];
    expect(moveMessage(move, COLUMNS, LANES, after)).toBe('Moved “Interview two DE acquirers” to In progress. In progress is over its limit of 1.');
    expect(moveMessage({...move, to: {column: 'ready', lane: 'ben'}}, COLUMNS, LANES, after)).toBe('Moved “Interview two DE acquirers” to Ready, Ben Okafor.');
  });
});

describe('WorkBoard', () => {
  it('shows columns with counts and limits, lanes with their person and note, and cards with their anatomy', async () => {
    const {fixture, board, cardEl} = await render();
    expect([...board.querySelectorAll('.wb-head h3')].map((head) => head.textContent)).toEqual(['Ready', 'In progress', 'In review', 'Done']);
    expect(visibleText(board.querySelectorAll('.wip')[1])).toBe('1 of 1');
    const ben = board.querySelectorAll('.wb-lane-head')[1] as HTMLElement;
    expect(visibleText(ben)).toBe('BO Ben Okafor 1 card away until Jan 6');
    const research = cardEl('T-2');
    expect(research.getAttribute('aria-roledescription')).toBe('draggable card');
    expect(visibleText(research.querySelector('.meta'))).toBe('Research, EU fee benchmarks');
    expect(research.querySelector('footer bt-agent-mark')?.getAttribute('aria-label')).toBe('Claude, working for Ana Ruiz');
    expect(cardEl('T-3').querySelector('.due')?.classList).toContain('warn-text');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('says a column’s limit per lane in its head, only where the column has one', async () => {
    const {board} = await render();
    const heads = [...board.querySelectorAll('.wb-head')] as HTMLElement[];
    expect(visibleText(heads[2].querySelector('.lane-limit'))).toBe('At most 2 per lane');
    expect(heads[2].querySelector('.lane-limit')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('At most 2 cards per lane');
    expect(heads.filter((head) => head.querySelector('.lane-limit')).length).toBe(1);
  });

  it('warns, never blocks, when a column passes its limit', async () => {
    const {board, cardEl, host, fixture} = await render();
    host.cards.update((all) => all.map((one) => (one.id === 'T-3' ? {...one, column: 'in_progress'} : one)));
    await fixture.whenStable();
    const wip = board.querySelectorAll('.wip')[1] as HTMLElement;
    expect(wip.classList).toContain('over');
    expect(wip.textContent?.replace(/\s+/g, ' ').trim()).toBe('2 cards, of a limit of 1, over the limit');
    expect(cardEl('T-3').closest('.wb-col')?.getAttribute('aria-label')).toBe('In progress, Ben Okafor');
  });

  it('picks a card up with Space, moves it with the arrows, and drops it with Space', async () => {
    const {cardEl, press, status, host, columnOf} = await render();
    cardEl('T-1').focus();
    await press(' ');
    expect(status()).toContain('Picked up “Interview two DE acquirers”');
    expect(cardEl('T-1').hasAttribute('data-held')).toBe(true);
    await press('ArrowRight');
    expect(columnOf('T-1')).toBe('In progress, Ana Ruiz');
    expect(document.activeElement).toBe(cardEl('T-1'));
    expect(status()).toBe('In progress, Ana Ruiz.');
    await press(' ');
    expect(host.moves.map((move) => [move.card.id, move.to.column, move.how])).toEqual([['T-1', 'in_progress', 'keyboard']]);
    expect(cardEl('T-1').classList).toContain('settled');
  });

  it('puts a picked-up card back with Escape', async () => {
    const {cardEl, press, status, host, columnOf} = await render();
    cardEl('T-1').focus();
    await press(' ');
    await press('ArrowDown');
    expect(columnOf('T-1')).toBe('Ready, Ben Okafor');
    await press('Escape');
    expect(columnOf('T-1')).toBe('Ready, Ana Ruiz');
    expect(status()).toBe('Put back.');
    expect(host.moves).toEqual([]);
  });

  it('refuses a move the rules forbid: the card springs back and says why', async () => {
    const {cardEl, press, host, columnOf} = await render();
    cardEl('T-2').focus();
    await press(' ');
    await press('ArrowDown');
    await press(' ');
    expect(host.moves).toEqual([]);
    expect(columnOf('T-2')).toBe('In progress, Ana Ruiz');
    expect(cardEl('T-2').querySelector('.refused')?.textContent?.trim()).toBe('Ana’s Claude is working on it: ask for a handoff instead.');
  });

  it('closes a tip that would cover the refusal of a keyboard drop', async () => {
    const {cardEl, press} = await render();
    cardEl('T-2').focus();
    // The card's cut meta line shows its tip while the card has focus; the refusal appears just under it.
    TestBed.inject(Tips).show(cardEl('T-2').querySelector('.meta')!, 'Research, EU fee benchmarks');
    expect(TestBed.inject(Tips).current()).toBe('Research, EU fee benchmarks');
    await press(' ');
    await press('ArrowDown');
    await press(' ');
    expect(cardEl('T-2').querySelector('.refused')).not.toBeNull();
    expect(TestBed.inject(Tips).current()).toBeNull();
  });

  it('opens the card on Enter and with its title button', async () => {
    const {cardEl, press, host} = await render();
    cardEl('T-3').focus();
    await press('Enter');
    (cardEl('T-1').querySelector('.wlink') as HTMLButtonElement).click();
    expect(host.openedIds).toEqual(['T-3', 'T-1']);
  });

  it('opens from anywhere on the card on a phone, as a row does, while Give to… keeps its own tap', async () => {
    await page.viewport(390, 844);
    try {
      const {cardEl, host} = await render();
      const card = cardEl('T-1');
      const link = card.querySelector('.wlink') as HTMLElement;
      const meta = card.querySelector('.meta')!.getBoundingClientRect();
      const box = card.getBoundingClientRect();
      // The meta line, and the empty corner at the bottom right, both open the card.
      expect(document.elementFromPoint(meta.left + 4, meta.top + meta.height / 2)).toBe(link);
      expect(document.elementFromPoint(box.right - 4, box.bottom - 4)).toBe(link);
      (document.elementFromPoint(meta.left + 4, meta.top + meta.height / 2) as HTMLElement).click();
      expect(host.openedIds).toEqual(['T-1']);
      const give = card.querySelector('.grab button') as HTMLElement;
      const at = give.getBoundingClientRect();
      expect(give.contains(document.elementFromPoint(at.left + at.width / 2, at.top + at.height / 2))).toBe(true);
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('wraps a card title between words in the narrowest column, a word as wide as a title line kept whole', async () => {
    const {fixture, board, cardEl, host} = await render();
    // A board narrower than its columns: each column at its floor, the narrowest a card gets at any width.
    board.style.width = '400px';
    const link = cardEl('T-1').querySelector('.wlink') as HTMLElement;
    const line = (cardEl('T-1').querySelector('.grab button') as HTMLElement).getBoundingClientRect().left - link.getBoundingClientRect().left;
    // A word that fills a title line, which ends where Give to… begins, so it cannot follow the 4 on the first line.
    const word = wordOfWidth(link, line - 2);
    host.cards.set(CARDS.map((one) => (one.id === 'T-1' ? {...one, title: `4 ${word}`} : one)));
    await fixture.whenStable();
    expect([linesOf(link, word), isCut(link)]).toEqual([1, false]);
    expect(Math.round(link.getBoundingClientRect().height / Number.parseFloat(getComputedStyle(link).lineHeight))).toBe(2);
  });

  it('ends a card title’s box where Give to… begins, on every line, in the narrowest column and on a phone', async () => {
    const {fixture, board, cardEl, host} = await render();
    host.cards.set(CARDS.map((one) => (one.id === 'T-1' ? {...one, title: 'Check the DE acquirer fee schedules against the published EU benchmarks'} : one)));
    board.style.width = '400px';
    await fixture.whenStable();
    /** Whether the title wraps, how many square pixels its box shares with Give to…'s, and the gap between them. */
    const measure = () => {
      const link = cardEl('T-1').querySelector('.wlink') as HTMLElement;
      const title = link.getBoundingClientRect();
      const give = (cardEl('T-1').querySelector('.grab button') as HTMLElement).getBoundingClientRect();
      const overlap = Math.max(0, Math.min(title.right, give.right) - Math.max(title.left, give.left)) * Math.max(0, Math.min(title.bottom, give.bottom) - Math.max(title.top, give.top));
      return {wraps: Math.round(title.height / Number.parseFloat(getComputedStyle(link).lineHeight)) > 1, overlap: Math.round(overlap), gap: Math.round(give.left - title.right)};
    };
    // The title wraps, so the lines under its first are measured too.
    expect(measure()).toEqual({wraps: true, overlap: 0, gap: 0});
    await page.viewport(390, 844);
    try {
      board.style.width = '';
      expect(measure()).toEqual({wraps: true, overlap: 0, gap: 0});
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('gives a card title the card’s whole line where no Give to… shows, as on a past moment', async () => {
    const {fixture, board, cardEl, host} = await render();
    board.style.width = '400px';
    host.readOnly.set(true);
    await fixture.whenStable();
    const link = cardEl('T-1').querySelector('.wlink') as HTMLElement;
    const word = wordOfWidth(link, (link.closest('.wtitle') as HTMLElement).clientWidth - 2);
    host.cards.set(CARDS.map((one) => (one.id === 'T-1' ? {...one, title: word} : one)));
    await fixture.whenStable();
    expect(cardEl('T-1').querySelector('.grab')).toBeNull();
    expect(Math.round(link.getBoundingClientRect().height / Number.parseFloat(getComputedStyle(link).lineHeight))).toBe(1);
  });

  it('breaks a word longer than a card’s line at the line’s end, so the title reads whole with no tip, the column unwidened', async () => {
    const {fixture, board, cardEl, host} = await render();
    board.style.width = '400px';
    const before = cardEl('T-1').getBoundingClientRect().width;
    const link = cardEl('T-1').querySelector('.wlink') as HTMLElement;
    const word = wordOfWidth(link, (link.closest('.wtitle') as HTMLElement).clientWidth + 40);
    host.cards.set(CARDS.map((one) => (one.id === 'T-1' ? {...one, title: `4 ${word} for DE`} : one)));
    await fixture.whenStable();
    expect(cardEl('T-1').getBoundingClientRect().width).toBe(before);
    expect([linesOf(link, word), isCut(link), getComputedStyle(link).textOverflow]).toEqual([2, false, 'clip']);
    const tips = TestBed.inject(Tips);
    tips.watch();
    link.dispatchEvent(new PointerEvent('pointerover', {bubbles: true}));
    expect(tips.current()).toBeNull();
  });

  it('has Give to… on every card, always shown, named for its card', async () => {
    const {fixture, cardEl, host} = await render();
    const give = cardEl('T-1').querySelector('.grab button') as HTMLButtonElement;
    expect(give.getAttribute('aria-label')).toBe('Give Interview two DE acquirers to…');
    expect(give.getAttribute('data-tip')).toBe('Give to…');
    expect(getComputedStyle(give).opacity).toBe('1');
    give.click();
    await fixture.whenStable();
    expect(host.gives).toEqual([['T-1', null]]);
  });

  it('moves with the Move to menu, the one-pointer alternative to a drag, and its Give to opens Give to… with that person chosen', async () => {
    const {fixture, board, cardEl, host} = await render();
    host.board().openMoveMenu(host.cards()[0], cardEl('T-1'));
    await fixture.whenStable();
    const menu = board.querySelector('.pop.menu') as HTMLElement;
    expect(menu.matches(':popover-open')).toBe(true);
    expect([...menu.querySelectorAll('.pick-group')].map((group) => group.textContent)).toEqual(['Column', 'Give to', 'Place']);
    [...menu.querySelectorAll('button')].find((button) => button.textContent === 'In progress')!.click();
    await fixture.whenStable();
    expect(menu.matches(':popover-open')).toBe(false);
    expect(host.moves.map((move) => [move.to.column, move.to.lane, move.how])).toEqual([['in_progress', 'ana', 'menu']]);
    host.board().openMoveMenu(host.cards()[0], cardEl('T-1'));
    await fixture.whenStable();
    [...menu.querySelectorAll('button')].find((button) => button.textContent === 'Ben Okafor')!.click();
    await fixture.whenStable();
    expect(host.gives).toEqual([['T-1', 'ben']]);
    expect(host.moves).toHaveLength(1);
  });

  it('marks where a dragged card can drop, and moves it on drop', async () => {
    const {fixture, board, cardEl, host} = await render();
    const transfer = new DataTransfer();
    cardEl('T-2').dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: transfer}));
    await fixture.whenStable();
    const cells = [...board.querySelectorAll('.wb-col')] as HTMLElement[];
    const benReady = cells.find((cell) => cell.getAttribute('aria-label') === 'Ready, Ben Okafor')!;
    const anaReview = cells.find((cell) => cell.getAttribute('aria-label') === 'In review, Ana Ruiz')!;
    benReady.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(benReady.dataset['drop']).toBe('no');
    anaReview.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(anaReview.dataset['drop']).toBe('ok');
    anaReview.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(host.moves.map((move) => [move.card.id, move.to.column, move.how])).toEqual([['T-2', 'in_review', 'drag']]);
    expect(anaReview.hasAttribute('data-drop')).toBe(false);
  });

  it('keeps a card dropped on a lane that only groups in its lane, and says why', async () => {
    const {fixture, board, cardEl, columnOf, host} = await render();
    host.laneMoves.set(false);
    await fixture.whenStable();
    const transfer = new DataTransfer();
    cardEl('T-1').dispatchEvent(new DragEvent('dragstart', {bubbles: true, dataTransfer: transfer}));
    await fixture.whenStable();
    const benReady = [...board.querySelectorAll<HTMLElement>('.wb-col')].find((cell) => cell.getAttribute('aria-label') === 'Ready, Ben Okafor')!;
    benReady.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(benReady.dataset['drop']).toBe('no');
    benReady.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: transfer}));
    await fixture.whenStable();
    expect(host.moves).toEqual([]);
    expect(columnOf('T-1')).toBe('Ready, Ana Ruiz');
    expect(cardEl('T-1').querySelector('.refused')?.textContent?.trim()).toBe('Interview two DE acquirers stays in its lane: lanes here only group the cards. Give to… changes who does it.');
  });

  it('moves a card to Nobody yet from Move to, where the other people open Give to…', async () => {
    const {fixture, board, cardEl, host} = await render();
    host.lanes.set([NOBODY, ...LANES]);
    await fixture.whenStable();
    host.board().openMoveMenu(host.cards()[0], cardEl('T-1'));
    await fixture.whenStable();
    const menu = board.querySelector('.pop.menu') as HTMLElement;
    const giveTo = [...menu.querySelectorAll('button')].map((button) => button.textContent);
    expect(giveTo.slice(giveTo.indexOf('In progress') + 1, giveTo.indexOf('Top of Ready'))).toEqual(['Nobody yet', 'Ben Okafor']);
    [...menu.querySelectorAll('button')].find((button) => button.textContent === 'Nobody yet')!.click();
    await fixture.whenStable();
    expect(menu.matches(':popover-open')).toBe(false);
    expect(host.moves.map((move) => [move.card.id, move.to.column, move.to.lane, move.how])).toEqual([['T-1', 'ready', 'unassigned', 'menu']]);
    expect(host.gives).toEqual([]);
  });

  it('collapses a lane from its head', async () => {
    const {fixture, board} = await render();
    const head = board.querySelector('.wb-lane-head') as HTMLButtonElement;
    head.click();
    await fixture.whenStable();
    expect(head.getAttribute('aria-expanded')).toBe('false');
    expect((board.querySelector(`#${head.getAttribute('aria-controls')}`) as HTMLElement).hidden).toBe(true);
  });

  it('cannot be moved while it shows a past moment', async () => {
    const {fixture, cardEl, host, press} = await render();
    host.readOnly.set(true);
    await fixture.whenStable();
    expect(cardEl('T-1').hasAttribute('tabindex')).toBe(false);
    expect(cardEl('T-1').querySelector('.grab')).toBeNull();
    cardEl('T-1').querySelector<HTMLButtonElement>('.wlink')!.focus();
    await press(' ');
    expect(host.moves).toEqual([]);
  });
});
