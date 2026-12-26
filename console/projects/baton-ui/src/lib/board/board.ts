import {ChangeDetectionStrategy, Component, DestroyRef, ElementRef, Injector, ViewEncapsulation, afterNextRender, computed, inject, input, output, signal} from '@angular/core';
import {Icon} from '../icon/icon';
import {AgentMark, Avatar, TeamMark} from '../identity/identity';
import {FailureLine} from '../problem/failure-line';
import type {Said} from '../problem/said';
import {StateChip} from '../state-chip/state-chip';
import {Tips} from '../tooltip/tooltip';
import {
  type WorkCard,
  type WorkColumn,
  type WorkLane,
  type WorkMove,
  type CardPlace,
  type MoveRule,
  columnLoad,
  defaultRefusal,
  moveMenu,
  stepFrom,
} from './board-model';

let next = 0;

interface Held {
  readonly id: string;
  readonly origin: CardPlace;
  readonly at: CardPlace;
}

/**
 * The work board (DESIGN.md, Work board): columns by item state with their counts and limits, swimlanes by who does
 * the work, and cards you move by dragging, by the keyboard (Space picks a card up, the arrows move it, Space drops
 * it, Escape puts it back) or with its "Move to…" menu. A move the rules refuse springs back and says why in the
 * card; a column over its limit warns and never blocks. The page sends the move to baton and confirms it with Undo.
 */
@Component({
  selector: 'bt-work-board',
  imports: [AgentMark, Avatar, FailureLine, Icon, StateChip, TeamMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  // The board's classes are the design system's (.wb, .wcard), loaded with the first board rather than with every page.
  encapsulation: ViewEncapsulation.None,
  styleUrl: './board.css',
  template: `
    <p class="vh" [id]="id + '-help'">Press Space to pick the card up, the arrow keys to move it, Space to drop it, Escape to put it back. Or use Move to.</p>
    <p class="vh" role="status" aria-live="polite">{{ announcement() }}</p>
    <div class="wb-heads">
      @for (column of columns(); track column.key) {
        <div class="wb-head">
          <h3>{{ column.label }}</h3>
          <span class="wip" [class.over]="load(column).over">
            @if (load(column).over) {
              <bt-icon name="triangle-alert" [size]="14" />
            }
            @if (load(column).limit !== null) {
              <span>{{ load(column).count }}<span class="vh"> cards,</span> of<span class="vh"> a limit of</span> {{ load(column).limit }}@if (load(column).over) {<span class="vh">, over the limit</span>}</span>
            } @else {
              <span>{{ load(column).count }}<span class="vh"> cards</span></span>
            }
          </span>
          @if (column.laneLimit) {
            <span class="lane-limit">At most {{ column.laneLimit }}<span class="vh"> cards</span> per lane</span>
          }
        </div>
      }
    </div>
    @for (lane of lanes(); track lane.key) {
      <div class="wb-lane">
        @if (laneHeads()) {
          <button class="wb-lane-head" type="button" [attr.aria-expanded]="!collapsed().has(lane.key)" [attr.aria-controls]="id + '-lane-' + lane.key" (click)="toggleLane(lane)">
            <bt-icon class="tw" name="chevron-down" />
            @switch (lane.mark.kind) {
              @case ('person') {
                <bt-avatar size="sm" [name]="$any(lane.mark).name" />
              }
              @case ('team') {
                <bt-team-mark [name]="$any(lane.mark).name" />
              }
              @case ('group') {
                <span class="kind-tile" aria-hidden="true"><bt-icon [name]="$any(lane.mark).icon" /></span>
              }
              @default {
                <span class="nobody" aria-hidden="true"></span>
              }
            }
            <span>{{ lane.name }}</span>
            <span class="muted">{{ laneCount(lane) }}</span>
            @if (lane.note; as note) {
              <span class="lane-note" [class.warn-text]="note.warn" [class.muted]="!note.warn">
                @if (note.warn) {
                  <bt-icon name="plane" [size]="14" />
                }
                {{ note.text }}
              </span>
            }
          </button>
        }
        <div class="wb-lane-cols" [id]="id + '-lane-' + lane.key" [hidden]="collapsed().has(lane.key)">
          @for (column of columns(); track column.key) {
            <div
              class="wb-col"
              role="group"
              [attr.aria-label]="column.label + (laneHeads() ? ', ' + lane.name : '')"
              [attr.data-column]="column.label"
              [attr.data-drop]="dropState(column.key, lane.key)"
              (dragover)="onDragOver($event, column.key, lane.key)"
              (dragleave)="onDragLeave($event, column.key, lane.key)"
              (drop)="onDrop($event, column.key, lane.key)"
            >
              @for (card of cardsIn(column.key, lane.key); track card.id) {
                <article
                  class="wcard"
                  [id]="id + '-c-' + card.id"
                  [attr.tabindex]="readOnly() ? null : 0"
                  [attr.draggable]="readOnly() ? null : 'true'"
                  [attr.aria-roledescription]="readOnly() ? null : 'draggable card'"
                  [attr.aria-labelledby]="id + '-t-' + card.id"
                  [attr.aria-describedby]="id + '-d-' + card.id + (readOnly() ? '' : ' ' + id + '-help')"
                  [attr.data-held]="held()?.id === card.id ? '' : null"
                  [class.is-dragging]="dragging() === card.id"
                  [class.settled]="settled() === card.id"
                  (keydown)="onCardKey($event, card)"
                  (dragstart)="onDragStart($event, card)"
                  (dragend)="onDragEnd()"
                >
                  <p class="wtitle"><button class="wlink" type="button" [id]="id + '-t-' + card.id" (click)="opened.emit(card)">{{ card.title }}</button></p>
                  <span class="vh" [id]="id + '-d-' + card.id">{{ card.description }}</span>
                  <p class="meta">
                    <bt-icon [name]="card.meta.icon" />
                    <span class="trunc">{{ card.meta.kind }}, <span [class.key]="card.meta.key">{{ card.meta.source }}</span></span>
                  </p>
                  @for (note of card.notes ?? []; track note.text) {
                    <p class="note" [class.warn-text]="note.warn" [class.muted]="!note.warn"><bt-icon [name]="note.icon" [size]="14" /><span>{{ note.text }}</span></p>
                  }
                  @if (refusalOf(card); as why) {
                    <p class="refused"><bt-icon name="circle-x" [size]="14" /><bt-failure-line quiet [said]="why" /></p>
                  }
                  @if (card.chips?.length) {
                    <p class="chips">
                      @for (chip of card.chips!.slice(0, 2); track $index) {
                        @if (chip.kind === 'state') {
                          <bt-state-chip [group]="chip.group" [state]="chip.state" [label]="chip.label" />
                        } @else {
                          <span class="raci" [attr.data-role]="chip.role"><b>{{ chip.role }}</b><span>{{ chip.name }}</span></span>
                        }
                      }
                    </p>
                  }
                  <footer>
                    @if (card.responsible; as who) {
                      @if ($any(who).team) {
                        <bt-team-mark [name]="$any(who).team" [decorative]="false" />
                      } @else if ($any(who).agent) {
                        <bt-agent-mark [person]="$any(who).person" [agent]="$any(who).agent" [decorative]="false" />
                      } @else {
                        <bt-avatar size="sm" [name]="$any(who).person" [decorative]="false" />
                      }
                    } @else {
                      <span class="nobody" role="img" aria-label="Nobody yet"></span>
                    }
                    @if (card.due; as due) {
                      <span class="due" [class.warn-text]="due.overdue">
                        @if (due.overdue) {
                          <bt-icon name="calendar-clock" [size]="14" />
                        }
                        {{ due.text }}
                      </span>
                    }
                  </footer>
                  @if (!readOnly()) {
                    <div class="grab">
                      <button class="btn quiet icon" type="button" [attr.aria-label]="'Give ' + card.title + ' to…'" data-tip="Give to…" (click)="give.emit({card, to: null})">
                        <bt-icon name="arrow-right-left" />
                      </button>
                    </div>
                  }
                </article>
              }
            </div>
          }
        </div>
      </div>
    }
    <div class="pop menu" popover [id]="id + '-menu'" role="group" [attr.aria-label]="menuCard() ? 'Move ' + menuCard()!.title + ' to' : 'Move to'">
      @if (menu(); as menu) {
        @if (menu.columns.length) {
          <p class="pick-group">Column</p>
          @for (column of menu.columns; track column.key) {
            <button type="button" (click)="fromMenu({column: column.key, lane: menuCard()!.lane})">{{ column.label }}</button>
          }
        }
        @if (menu.lanes.length) {
          <p class="pick-group">Give to</p>
          @for (lane of menu.lanes; track lane.key) {
            @if (lane.mark.kind === 'nobody') {
              <button type="button" (click)="fromMenu({column: menuCard()!.column, lane: lane.key})">{{ lane.name }}</button>
            } @else {
              <button type="button" (click)="giveFromMenu(lane.key)">{{ lane.name }}</button>
            }
          }
        }
        @if (menu.top) {
          <p class="pick-group">Place</p>
          <button type="button" (click)="toTop()">Top of {{ menu.top.label }}</button>
        }
      }
    </div>
  `,
  host: {
    class: 'wb',
    'data-workboard': '',
    '[style.--wb-count]': 'columns().length',
    '[attr.data-fits]': "fits() ? '' : null",
  },
})
export class WorkBoard {
  readonly columns = input.required<readonly WorkColumn[]>();
  readonly lanes = input.required<readonly WorkLane[]>();
  readonly cards = input.required<readonly WorkCard[]>();
  /** False when lanes only group the cards (by plan, milestone, priority): no lane moves, no Give to. */
  readonly laneMoves = input(true);
  /** False for one lane of all work: no lane heads. */
  readonly laneHeads = input(true);
  readonly readOnly = input(false);
  /** The page's own rules on top of the state machine and the lock; null allows the move. */
  readonly rule = input<MoveRule | null>(null);
  /** Refusals the server gave, by card id, shown in the card in danger ink; Copy details beside one the console has no sentence for. */
  readonly refusals = input<ReadonlyMap<string, string | Said>>(new Map());

  readonly moved = output<WorkMove>();
  readonly opened = output<WorkCard>();
  /** Give to… (console.md, Work): the card, and the lane the Move to menu chose, if it did. */
  readonly give = output<{readonly card: WorkCard; readonly to: string | null}>();

  protected readonly id = `bt-wb-${next++}`;
  protected readonly held = signal<Held | null>(null);
  protected readonly dragging = signal<string | null>(null);
  protected readonly drop = signal<{column: string; lane: string; ok: boolean} | null>(null);
  protected readonly settled = signal<string | null>(null);
  protected readonly announcement = signal('');
  protected readonly collapsed = signal<ReadonlySet<string>>(new Set());
  protected readonly menuCard = signal<WorkCard | null>(null);
  private readonly refused = signal<ReadonlyMap<string, string>>(new Map());
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly injector = inject(Injector);
  private readonly tips = inject(Tips);
  /** Every column fits the board's width: it need not scroll sideways, so its heads can stay in view (board.css). */
  protected readonly fits = signal(false);

  constructor() {
    const sizes = new ResizeObserver(() => {
      const heads = this.host.querySelector<HTMLElement>(':scope > .wb-heads');
      this.fits.set(!!heads && heads.offsetWidth <= this.host.clientWidth);
    });
    afterNextRender(() => {
      sizes.observe(this.host);
      const heads = this.host.querySelector<HTMLElement>(':scope > .wb-heads');
      if (heads) sizes.observe(heads);
    });
    inject(DestroyRef).onDestroy(() => sizes.disconnect());
  }

  private readonly refusal = computed<MoveRule>(() => {
    const own = this.rule();
    const base = defaultRefusal(this.columns(), this.laneMoves());
    return (card, to) => base(card, to) ?? own?.(card, to) ?? null;
  });
  protected readonly menu = computed(() => {
    const card = this.menuCard();
    return card ? moveMenu(card, this.columns(), this.lanes(), this.laneMoves()) : null;
  });

  protected load(column: WorkColumn) {
    return columnLoad(this.cards(), column);
  }

  protected laneCount(lane: WorkLane): string {
    const count = this.cards().filter((card) => card.lane === lane.key).length;
    return `${count} ${count === 1 ? 'card' : 'cards'}`;
  }

  protected cardsIn(column: string, lane: string): readonly WorkCard[] {
    const held = this.held();
    return this.cards().filter((card) => {
      const at = held?.id === card.id ? held.at : card;
      return at.column === column && at.lane === lane;
    });
  }

  protected refusalOf(card: WorkCard): string | Said | null {
    return this.refused().get(card.id) ?? this.refusals().get(card.id) ?? null;
  }

  protected dropState(column: string, lane: string): 'ok' | 'no' | null {
    const drop = this.drop();
    return drop && drop.column === column && drop.lane === lane ? (drop.ok ? 'ok' : 'no') : null;
  }

  protected toggleLane(lane: WorkLane): void {
    this.collapsed.update((now) => {
      const next = new Set(now);
      if (next.has(lane.key)) next.delete(lane.key);
      else next.add(lane.key);
      return next;
    });
  }

  // ------------------------------------------------------------ the keyboard: pick up, move, drop, put back

  protected onCardKey(event: KeyboardEvent, card: WorkCard): void {
    if (event.target !== event.currentTarget || this.readOnly()) return;
    const held = this.held();
    if (!held) {
      if (event.key === 'Enter') {
        event.preventDefault();
        this.opened.emit(card);
      } else if (event.key === ' ') {
        event.preventDefault();
        const place = {column: card.column, lane: card.lane};
        this.held.set({id: card.id, origin: place, at: place});
        this.say(`Picked up “${card.title}”. Arrows move it, Space drops it, Escape puts it back.`);
      }
      return;
    }
    if (held.id !== card.id) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      this.held.set(null);
      this.say('Put back.');
      this.refocus(card);
      return;
    }
    if (event.key === ' ' || event.key === 'Enter') {
      event.preventDefault();
      this.held.set(null);
      if (held.at.column === held.origin.column && held.at.lane === held.origin.lane) this.say('Dropped where it was.');
      else this.attempt(card, held.at, 'keyboard');
      this.refocus(card);
      return;
    }
    const to = stepFrom(held.at, event.key, this.columns(), this.lanes(), this.laneMoves());
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    if (!to) return;
    this.held.set({...held, at: to});
    const column = this.columns().find((one) => one.key === to.column)?.label ?? to.column;
    const lane = this.laneHeads() ? `, ${this.lanes().find((one) => one.key === to.lane)?.name ?? to.lane}` : '';
    this.say(`${column}${lane}.${this.refusal()(card, to) ? ' It cannot be dropped here.' : ''}`);
    this.refocus(card);
  }

  // ------------------------------------------------------------ dragging

  protected onDragStart(event: DragEvent, card: WorkCard): void {
    if (this.readOnly()) return;
    this.dragging.set(card.id);
    event.dataTransfer?.setData('text/plain', card.id);
    if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
  }

  protected onDragEnd(): void {
    this.dragging.set(null);
    this.drop.set(null);
  }

  protected onDragOver(event: DragEvent, column: string, lane: string): void {
    const card = this.draggedCard();
    if (!card) return;
    event.preventDefault();
    const ok = !this.refusal()(card, {column, lane});
    const now = this.drop();
    if (!now || now.column !== column || now.lane !== lane || now.ok !== ok) this.drop.set({column, lane, ok});
  }

  protected onDragLeave(event: DragEvent, column: string, lane: string): void {
    const into = event.relatedTarget;
    if (into instanceof Node && (event.currentTarget as Node).contains(into)) return;
    const now = this.drop();
    if (now && now.column === column && now.lane === lane) this.drop.set(null);
  }

  protected onDrop(event: DragEvent, column: string, lane: string): void {
    const card = this.draggedCard();
    this.onDragEnd();
    if (!card) return;
    event.preventDefault();
    if (card.column === column && card.lane === lane) return;
    this.attempt(card, {column, lane}, 'drag');
  }

  private draggedCard(): WorkCard | null {
    const id = this.dragging();
    return id ? (this.cards().find((card) => card.id === id) ?? null) : null;
  }

  // ------------------------------------------------------------ Move to…

  /** Opens the Move to menu for a card, tethered to the control that asked for it (the card's sheet), or to the card's title. */
  openMoveMenu(card: WorkCard, trigger: HTMLElement | null = null): void {
    this.menuCard.set(card);
    const menu = this.host.querySelector<HTMLElement>(`#${this.id}-menu`);
    if (!menu || menu.matches(':popover-open')) return;
    afterNextRender(() => {
      const source = trigger ?? this.host.querySelector<HTMLElement>(`#${this.id}-t-${CSS.escape(card.id)}`) ?? undefined;
      (menu as HTMLElement & {showPopover(options?: {source?: HTMLElement}): void}).showPopover({source});
    }, {injector: this.injector});
  }

  /**
   * Puts keyboard focus on a card's Give to…, once the board has drawn it: a give baton refused draws the card anew on
   * its own lane, so the button that opened Give to… is gone.
   */
  focusGive(card: string): void {
    afterNextRender(() => this.host.querySelector<HTMLElement>(`#${this.id}-c-${CSS.escape(card)} .grab button`)?.focus(), {injector: this.injector});
  }

  /** The menu's Give to group opens Give to… with that person or team chosen; its Nobody yet is a move to that lane. */
  protected giveFromMenu(lane: string): void {
    const card = this.menuCard();
    this.closeMenu();
    if (card) this.give.emit({card, to: lane});
  }

  protected fromMenu(to: CardPlace): void {
    const card = this.menuCard();
    this.closeMenu();
    if (!card) return;
    this.attempt(card, to, 'menu');
    this.refocus(card);
  }

  protected toTop(): void {
    const card = this.menuCard();
    this.closeMenu();
    if (!card) return;
    const place = {column: card.column, lane: card.lane};
    this.moved.emit({card, from: place, to: place, how: 'menu', top: true});
    this.refocus(card);
  }

  private closeMenu(): void {
    const menu = this.host.querySelector<HTMLElement>(`#${this.id}-menu`);
    if (menu?.matches(':popover-open')) menu.hidePopover();
  }

  // ------------------------------------------------------------ a move: refused in place, or sent to the page

  private attempt(card: WorkCard, to: CardPlace, how: WorkMove['how']): void {
    const why = this.refusal()(card, to);
    if (why) {
      this.refused.update((now) => new Map(now).set(card.id, why));
      this.say(why);
      // The tip of the card's cut meta line, opened when the card took focus, would cover the refusal under it.
      this.tips.hide();
      return;
    }
    if (this.refused().has(card.id)) {
      this.refused.update((now) => {
        const next = new Map(now);
        next.delete(card.id);
        return next;
      });
    }
    this.settled.set(card.id);
    this.moved.emit({card, from: {column: card.column, lane: card.lane}, to, how});
  }

  private say(text: string): void {
    this.announcement.set(text);
  }

  private refocus(card: WorkCard): void {
    afterNextRender(() => this.host.querySelector<HTMLElement>(`#${this.id}-c-${CSS.escape(card.id)}`)?.focus(), {injector: this.injector});
  }
}
