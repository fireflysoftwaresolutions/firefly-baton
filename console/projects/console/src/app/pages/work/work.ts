import {Component, DestroyRef, Injector, ViewEncapsulation, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  Banner,
  Icon,
  PageHeader,
  ReasonDialog,
  Skeleton,
  Toasts,
  WorkBoard,
  moveMessage,
  problemSentence,
  type AssigneeWrite,
  type Board,
  type BoardMove as MoveRequest,
  type ReasonDialogResult,
  type WorkCard,
  type WorkMove,
} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {AddItemDialog, type AddedItem} from '../../ui/add-item/add-item-dialog';
import {TimeControlButton} from '../../ui/time-control';
import {rememberColumns, rememberedColumns} from './board-columns';
import {DEFAULT_COLUMNS, allCards, cardsOf, columnsFrom, columnsOf, columnsParam, hiddenColumns, hiddenNote, lanesOf, workContext} from './work-model';

type GroupBy = 'person' | 'team' | 'plan' | 'milestone' | 'none';
const GROUP_WORDS: Record<GroupBy, string> = {person: 'Person', team: 'Team', plan: 'Plan', milestone: 'Milestone', none: 'No lanes'};

/** A move that waits for a reason before it is sent: blocking, asking for changes, or giving someone's work to another. */
interface PendingMove {
  readonly move: WorkMove;
  readonly request: MoveRequest;
  readonly heading: string;
  readonly lead: string;
  readonly label: string;
  readonly action: string;
}

/**
 * The work board (console.md, Work): what is open, who has it, and what is in the way. Columns by item state, a
 * lane per person, cards moved by drag, keyboard or Move to; each move is sent to baton at once, shown in place and
 * confirmed with Undo, and a refusal puts the card back and says why.
 */
@Component({
  selector: 'bt-work-page',
  imports: [AddItemDialog, Banner, Icon, PageHeader, ReasonDialog, RouterLink, Skeleton, TimeControlButton, WorkBoard],
  templateUrl: './work.html',
  // The loading board draws with the work board's classes before the first board is created.
  styleUrls: ['./work.css', '../../../../../baton-ui/src/lib/board/board.css'],
  encapsulation: ViewEncapsulation.None,
})
export class WorkPage {
  /** Route parameters and query parameters (router input binding). */
  readonly owner = input<string | undefined>(undefined);
  readonly repo = input<string | undefined>(undefined);
  readonly by = input<string | undefined>(undefined);
  /** The shown columns, `columns=backlog,ready,…` (D165). */
  readonly columns = input<string | undefined>(undefined);
  /** `view=list` opens the same work as the list. */
  readonly view = input<string | undefined>(undefined);
  readonly milestone = input<string | undefined>(undefined);
  readonly responsible = input<string | undefined>(undefined);
  readonly overdue = input<string | undefined>(undefined);
  readonly blocked = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly toasts = inject(Toasts);
  private readonly session = inject(ConsoleSession);
  protected readonly projects = inject(Projects);
  protected readonly time = inject(TimeControl);
  private readonly reasonDialog = viewChild<ReasonDialog>('reason');
  private readonly addDialog = viewChild<AddItemDialog>('addItem');
  private readonly injector = inject(Injector);

  protected readonly board = signal<Board | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly refusals = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly pending = signal<PendingMove | null>(null);
  protected readonly busy = signal(false);
  private generation = 0;

  protected readonly mine = computed(() => !this.owner());
  protected readonly project = computed(() => {
    const owner = this.owner();
    return owner ? (this.projects.byKey(`${owner}/${this.repo()}`) ?? null) : null;
  });
  protected readonly projectKey = computed(() => (this.owner() ? `${this.owner()}/${this.repo()}` : null));
  protected readonly groupBy = computed<GroupBy>(() => {
    const by = this.by();
    return by === 'team' || by === 'plan' || by === 'milestone' || by === 'none' ? by : this.mine() ? 'none' : 'person';
  });
  protected readonly groupWords = computed(() => GROUP_WORDS[this.groupBy()]);
  protected readonly groupOptions = (Object.keys(GROUP_WORDS) as GroupBy[]).map((key) => ({key, label: GROUP_WORDS[key]}));
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  /** Whose board and which: the reader's columns are remembered per person and project. */
  private readonly scopeKey = computed(() => (this.mine() ? 'mine' : this.projectKey()));
  private readonly rememberedVersion = signal(0);
  private readonly remembered = computed(() => {
    this.rememberedVersion();
    return rememberedColumns(this.readerId(), this.scopeKey());
  });
  /** The columns shown: the address's, else the ones this person last chose here, else Ready to Done (D165). */
  protected readonly shown = computed(() => columnsFrom(this.columns()) ?? columnsFrom(this.remembered()) ?? DEFAULT_COLUMNS);
  protected readonly hidden = computed(() => hiddenColumns(this.shown()));
  private readonly shownCanceled = computed(() => this.shown().has('canceled'));
  protected readonly filtered = computed(() => !!(this.milestone() || this.responsible() || this.overdue() || this.blocked()));
  protected readonly scopeName = computed(() => (this.mine() ? 'your work' : (this.project()?.name ?? this.projectKey() ?? 'this project')));
  /** Contributors, maintainers and admins add work; not at a past moment, and not to an archived project. */
  protected readonly canAdd = computed(() => {
    if (this.time.moment() || this.board()?.read_only) return false;
    const writable = (one: {your_role: string; status: string; archived?: unknown}) => one.your_role !== 'viewer' && one.status !== 'archived' && !one.archived;
    if (this.mine()) return this.projects.all().some(writable);
    const project = this.project();
    return !!project && writable(project);
  });
  protected readonly plansLink = computed(() => (this.projectKey() ? ['/p', ...this.projectKey()!.split('/'), 'plans'] : null));

  protected readonly boardColumns = computed(() => {
    const board = this.board();
    return board ? columnsOf(board, this.hidden()) : [];
  });
  protected readonly lanes = computed(() => {
    const board = this.board();
    return board ? lanesOf(board, this.readerId()) : [];
  });
  protected readonly cards = computed(() => {
    const board = this.board();
    return board ? cardsOf(board, this.hidden()) : [];
  });
  protected readonly empty = computed(() => {
    const board = this.board();
    return !!board && allCards(board).length === 0;
  });
  protected readonly context = computed(() => {
    const board = this.board();
    if (this.loading() && !board) return 'Loading the work board…';
    if (this.failure() && !board) return 'The work board could not load';
    if (!board) return '';
    if (board.read_only_reason === 'archived_project') return `${this.scopeName()} is archived: its board is read-only`;
    return workContext(board, this.mine() ? 'your work' : this.scopeName(), this.mine(), this.filtered(), this.time.moment());
  });
  protected readonly hiddenLine = computed(() => {
    const board = this.board();
    return board && !this.empty() ? hiddenNote(board, this.hidden()) : null;
  });
  protected readonly milestones = computed(() => {
    const seen = new Map<string, string>();
    for (const card of allCards(this.board() ?? ({lanes: []} as unknown as Board))) if (card.milestone) seen.set(card.milestone.id, card.milestone.name);
    return [...seen.entries()].map(([id, name]) => ({id, name}));
  });
  protected readonly people = computed(() =>
    (this.board()?.lanes ?? []).filter((lane) => lane.kind === 'person' && lane.holder?.member).map((lane) => ({id: lane.holder!.member!.id, name: lane.holder!.member!.display_name})),
  );
  protected readonly filterChips = computed(() => {
    const chips: {label: string; param: string}[] = [];
    const milestone = this.milestone();
    if (milestone) chips.push({label: `Milestone: ${this.milestones().find((one) => one.id === milestone)?.name ?? 'a milestone'}`, param: 'milestone'});
    const responsible = this.responsible();
    if (responsible) chips.push({label: `Responsible: ${responsible === 'unassigned' ? 'Nobody yet' : responsible === 'me' ? 'Me' : (this.people().find((one) => one.id === responsible)?.name ?? 'someone')}`, param: 'responsible'});
    if (this.overdue()) chips.push({label: 'Overdue', param: 'overdue'});
    if (this.blocked()) chips.push({label: 'Blocked', param: 'blocked'});
    return chips;
  });
  protected readonly listLink = computed(() => (this.projectKey() ? ['/p', ...this.projectKey()!.split('/'), 'items'] : null));

  constructor() {
    effect(() => {
      this.projectKey();
      this.groupBy();
      this.shownCanceled();
      this.milestone();
      this.responsible();
      this.overdue();
      this.blocked();
      this.time.param();
      if (!this.mine() && !this.projects.loaded()) return;
      untracked(() => void this.load());
    });
    // A remembered choice goes into the address, so a link to this board opens the same columns.
    effect(() => {
      const remembered = this.remembered();
      if (this.columns() || !remembered || !columnsFrom(remembered) || remembered === columnsParam(DEFAULT_COLUMNS)) return;
      untracked(() => void this.router.navigate([], {queryParams: {columns: columnsParam(columnsFrom(remembered)!)}, queryParamsHandling: 'merge', replaceUrl: true}));
    });
    // The list is its own page: /work?view=list opens it with the same filters.
    effect(() => {
      const key = this.projectKey();
      if (this.view() !== 'list' || !key) return;
      untracked(() => void this.router.navigate(['/p', ...key.split('/'), 'items'], {queryParams: {view: null, by: null, columns: null}, queryParamsHandling: 'merge', replaceUrl: true}));
    });
    const live = inject(LiveStream)
      .on('item.', 'assignment.')
      .pipe(debounceTime(300))
      .subscribe(() => void this.load(true));
    inject(DestroyRef).onDestroy(() => live.unsubscribe());
  }

  private async load(quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (!quiet) this.loading.set(true);
    const project = this.project();
    const shownCanceled = this.shownCanceled();
    const query = {
      ...(this.mine() ? {mine: true} : {project: project?.id ?? undefined}),
      by: this.groupBy(),
      columns: shownCanceled ? '' : 'canceled',
      show_canceled: shownCanceled || undefined,
      milestone: this.milestone(),
      responsible: this.responsible(),
      overdue: this.overdue() === 'true' || undefined,
      blocked: this.blocked() === 'true' || undefined,
      as_of: this.time.param(),
    };
    try {
      const answer = await firstValueFrom(this.api.getWithHeaders('/v1/board', {query}));
      if (generation !== this.generation) return;
      this.time.answeredWith(answer.asOf, answer.position);
      this.board.set(answer.body as Board);
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      this.failure.set(toApiError(error));
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  protected retry(): void {
    void this.load();
  }

  protected setParam(param: string, value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value}, queryParamsHandling: 'merge'});
  }

  /** Shows or hides a column, remembers the choice for this person here, and puts it in the address. */
  protected toggleColumn(state: string, on: boolean): void {
    const shown = new Set<string>(this.shown());
    if (on) shown.add(state);
    else shown.delete(state);
    const param = columnsParam(columnsFrom(columnsParam(shown)) ?? DEFAULT_COLUMNS);
    const value = param === columnsParam(DEFAULT_COLUMNS) ? null : param;
    rememberColumns(this.readerId(), this.scopeKey(), value);
    this.rememberedVersion.update((one) => one + 1);
    this.setParam('columns', value ?? param);
  }

  protected openAddItem(): void {
    this.addDialog()?.open();
  }

  /** The item is added: the toast says where it went, the board shows it, and focus moves to its card. */
  protected async onAdded(added: AddedItem): Promise<void> {
    if (added.state === 'backlog' && this.hidden().has('backlog')) this.toasts.show(added.toast, {label: 'Show the backlog', run: () => this.toggleColumn('backlog', true)});
    else this.toasts.show(added.toast);
    await this.load(true);
    afterNextRender(() => document.querySelector<HTMLElement>(`bt-work-board [id$="-c-${added.item.id}"]`)?.focus(), {injector: this.injector});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {milestone: null, responsible: null, overdue: null, blocked: null}, queryParamsHandling: 'merge'});
  }

  protected openCard(card: WorkCard): void {
    void this.router.navigate(['/items', card.id]);
  }

  // ------------------------------------------------------------ moving a card

  /** A move from the board: sent at once, or first a reason when the move needs one. */
  protected onMove(move: WorkMove): void {
    const card = this.apiCard(move.card.id);
    if (!card) return;
    const request: MoveRequest = {base_version: card.version};
    if (move.top) {
      const first = this.cards().find((one) => one.column === move.to.column && one.lane === move.to.lane && one.id !== move.card.id);
      if (first) request.before = first.id;
      void this.send(move, {before: request.before});
      return;
    }
    let needsReason: {heading: string; lead: string; label: string; action: string} | null = null;
    if (move.to.column !== move.from.column) {
      const transition = card.moves.find((one) => one.to === move.to.column);
      if (!transition) return;
      request.event = transition.event;
      if (transition.needs_reason) {
        const to = this.boardColumns().find((one) => one.key === move.to.column)?.label ?? move.to.column;
        needsReason = {heading: `Move “${card.title}” to ${to}?`, lead: `${to} needs a reason, shown on the item.`, label: 'Reason', action: `Move to ${to}`};
      }
    }
    if (move.to.lane !== move.from.lane) {
      const lane = this.board()?.lanes.find((one) => one.key === move.to.lane);
      request.responsible = this.assigneeOf(lane);
      if (card.responsible && request.responsible !== null) {
        const name = lane?.label ?? 'them';
        needsReason ??= {heading: `Give “${card.title}” to ${name}?`, lead: `${card.responsible.member?.display_name ?? 'The team'} is told, with your reason.`, label: 'Why, shown to the people it changes', action: `Give it to ${name}`};
      }
    }
    if (needsReason) {
      this.pending.set({move, request, ...needsReason});
      afterNextRender(() => this.reasonDialog()?.open(), {injector: this.injector});
      return;
    }
    void this.send(move, request);
  }

  protected confirmReason(result: ReasonDialogResult): void {
    const pending = this.pending();
    if (!pending) return;
    const request = {...pending.request};
    if (request.event && pending.move.to.column !== pending.move.from.column) request.reason = result.reason;
    if (request.responsible !== undefined) request.assignment_reason = result.reason;
    this.reasonDialog()?.close();
    this.pending.set(null);
    void this.send(pending.move, request);
  }

  private assigneeOf(lane: Board['lanes'][number] | undefined): AssigneeWrite | null {
    if (!lane || lane.kind === 'unassigned') return null;
    if (lane.kind === 'team' && lane.holder?.team) return {team: lane.holder.team.id};
    if (lane.holder?.agent) return {agent: lane.holder.agent.id};
    return lane.holder?.member ? {member: lane.holder.member.id} : null;
  }

  private apiCard(id: string) {
    const board = this.board();
    return board ? allCards(board).find((card) => card.id === id) : undefined;
  }

  /** Shows the move at once, sends it, and confirms it with Undo; a refusal puts the card back and says why. */
  private async send(move: WorkMove, request: MoveRequest): Promise<void> {
    const before = this.board();
    if (!before) return;
    this.board.set(this.moved(before, move));
    this.refusals.update((now) => {
      const next = new Map(now);
      next.delete(move.card.id);
      return next;
    });
    try {
      const answer = await firstValueFrom(this.api.post('/v1/items/{itemId}:move', {path: {itemId: move.card.id}, body: request, idempotencyKey: newIdempotencyKey()}));
      const after = this.board();
      if (after) this.board.set(this.replace(after, answer.card));
      const warning = answer.warnings.find((one) => one.code === 'over_wip_limit')?.text;
      const message = moveMessage(move, this.boardColumns(), this.lanes(), this.cards());
      const words = warning && !message.includes(warning) ? `${message} ${warning}` : message;
      const undo = this.undoOf(move, answer.card.moves);
      if (undo) this.toasts.undoable(words, () => this.onMove(undo));
      else this.toasts.show(words);
    } catch (error) {
      this.board.set(before);
      const failure = toApiError(error);
      const said = failure.problem ? (failure.problem.detail ?? problemSentence(failure.problem, {})) : 'baton did not answer, so the card did not move. Try again in a moment.';
      this.refusals.update((now) => new Map(now).set(move.card.id, said));
    }
  }

  /** The move back, when the card's state machine allows it without a reason and nobody else's work changed hands. */
  private undoOf(move: WorkMove, moves: readonly {to: string; needs_reason: boolean}[]): WorkMove | null {
    if (move.top) return null;
    if (move.to.column !== move.from.column && !moves.some((one) => one.to === move.from.column && !one.needs_reason)) return null;
    if (move.to.lane !== move.from.lane) return null;
    const card = this.cards().find((one) => one.id === move.card.id) ?? move.card;
    return {card, from: move.to, to: move.from, how: move.how};
  }

  private moved(board: Board, move: WorkMove): Board {
    const card = allCards(board).find((one) => one.id === move.card.id);
    if (!card) return board;
    const lane = board.lanes.find((one) => one.key === move.to.lane);
    const next = {...card, state: move.to.column as typeof card.state, responsible: move.to.lane !== move.from.lane ? (lane?.holder ?? null) : card.responsible};
    return {
      ...board,
      lanes: board.lanes.map((one) => ({
        ...one,
        cells: one.cells.map((cell) => {
          const without = cell.cards.filter((other) => other.id !== card.id);
          if (one.key !== move.to.lane || cell.state !== move.to.column) return {...cell, cards: without, count: without.length};
          const cards = move.top ? [next, ...without] : [...without, next];
          return {...cell, cards, count: cards.length};
        }),
      })),
    };
  }

  private replace(board: Board, card: Board['lanes'][number]['cells'][number]['cards'][number]): Board {
    return {...board, lanes: board.lanes.map((lane) => ({...lane, cells: lane.cells.map((cell) => ({...cell, cards: cell.cards.map((one) => (one.id === card.id ? {...card} : one))}))}))};
  }
}
