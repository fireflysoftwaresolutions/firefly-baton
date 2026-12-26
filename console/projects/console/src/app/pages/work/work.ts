import {Component, DestroyRef, Injector, ViewEncapsulation, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  CopyDetails,
  Banner,
  GiveDialog,
  Icon,
  PageHeader,
  ReasonDialog,
  Sheet,
  Skeleton,
  StateChip,
  Toasts,
  WorkBoard,
  chipFor,
  moveMessage,
  saidFor,
  type AssigneeWrite,
  type Board,
  type GivePerson,
  type ProjectGrant,
  type GiveSubject,
  type GiveTeam,
  type Given,
  type Trail,
  type BoardMove as MoveRequest,
  type ReasonDialogResult,
  type Said,
  type WorkCard,
  type WorkMove,
} from 'baton-ui';
import {StartRunDialog} from './start-run-dialog';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {LiveStream} from '../../core/live-stream';
import {liveLink, workLink} from '../../core/routes';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {AddItemDialog, type AddedItem} from '../../ui/add-item/add-item-dialog';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {TimeControlButton} from '../../ui/time-control';
import {rememberColumns, rememberedColumns} from './board-columns';
import {DEFAULT_COLUMNS, allCards, assigneeWords, cardsOf, columnsFrom, columnsOf, columnsParam, hiddenColumns, hiddenNote, kindOf, lanesOf, shortDate, workContext} from './work-model';
import {givePeople, giveTeams, type GiveSources} from './give-choices';
import {WorkTabs} from './work-tabs';

type GroupBy = 'person' | 'team' | 'plan' | 'milestone' | 'none';
const GROUP_WORDS: Record<GroupBy, string> = {person: 'Person', team: 'Team', plan: 'Plan', milestone: 'Milestone', none: 'No lanes'};

/** A move that waits for a reason before it is sent: blocking, asking for changes, or giving someone's work to another. */
interface PendingMove {
  readonly move: WorkMove;
  readonly request: MoveRequest;
  readonly heading: string;
  readonly lead: string;
  /** A second line under the lead, such as who is told. */
  readonly detail?: string;
  readonly label: string;
  readonly action: string;
  /** The button that keeps things as they were; "Keep it where it was" when unnamed. */
  readonly safe?: string;
  /** The toast once the move went through, in place of the board's usual one. */
  readonly toast?: string;
  /** What the toast's Undo sends to give the card back to whom the move took it from. */
  readonly back?: GiveBack;
}

/**
 * Giving a card back by Undo: to whom, the start of the reason that names it an undo, and the toast after, which names
 * the column the card went back to when the move had changed it too.
 */
interface GiveBack {
  readonly responsible: AssigneeWrite;
  readonly reason: string;
  readonly toast: (column: string | null) => string;
}

/** The longest reason baton keeps for an assignment (R54.4). */
const REASON_MAXIMUM = 500;

/** "Undo of the move to Nobody yet: Ben moved to the pricing study", cut to the reason's maximum. */
function undoReason(start: string, reason: string): string {
  const text = `${start}${reason}`;
  return text.length <= REASON_MAXIMUM ? text : `${text.slice(0, REASON_MAXIMUM - 1).trimEnd()}…`;
}

/**
 * Work, Board (console.md, Work): what is open in the project, who has it, and what is in the way. Columns by item
 * state, a lane per person, cards moved by drag, keyboard or Move to; Give to… on every card and in its sheet is the
 * one way to change who does it (D249). Each move is sent to baton at once, shown in place and confirmed with Undo,
 * and a refusal puts the card back and says why.
 */
@Component({
  selector: 'bt-work-page',
  imports: [CopyDetails, AddItemDialog, Banner, GiveDialog, Icon, PageHeader, ProjectUnavailable, ReasonDialog, RouterLink, Sheet, Skeleton, StartRunDialog, StateChip, TimeControlButton, WorkBoard, WorkTabs],
  templateUrl: './work.html',
  // The loading board draws with the work board's classes before the first board is created.
  styleUrls: ['./work.css', '../../../../../baton-ui/src/lib/board/board.css'],
  encapsulation: ViewEncapsulation.None,
})
export class WorkPage {
  /** Route parameters and query parameters (router input binding). */
  readonly org = input.required<string>();
  readonly project = input.required<string>();
  readonly by = input<string | undefined>(undefined);
  /** The shown columns, `columns=backlog,ready,…` (D165). */
  readonly columns = input<string | undefined>(undefined);
  /** `view=list` opens the same work as the list. */
  readonly view = input<string | undefined>(undefined);
  readonly milestone = input<string | undefined>(undefined);
  readonly responsible = input<string | undefined>(undefined);
  /** The item type the board shows only, `type=research`. */
  readonly type = input<string | undefined>(undefined);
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
  private readonly startRunDialog = viewChild<StartRunDialog>('startRun');
  private readonly giveDialog = viewChild<GiveDialog>('give');
  private readonly workBoard = viewChild(WorkBoard);
  private readonly directory = inject(Directory);
  private readonly injector = inject(Injector);

  protected readonly board = signal<Board | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly refusals = signal<ReadonlyMap<string, string | Said>>(new Map());
  protected readonly pending = signal<PendingMove | null>(null);
  protected readonly busy = signal(false);
  private generation = 0;

  protected readonly projectKey = computed(() => `${this.org()}/${this.project()}`);
  protected readonly record = computed(() => this.projects.byKey(this.projectKey()) ?? null);
  /** An address naming no project the reader can see, or a project list that did not load: Work reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.projectKey()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.projectKey())]);
  protected readonly liveLink = computed(() => liveLink(this.projectKey()));
  protected readonly groupBy = computed<GroupBy>(() => {
    const by = this.by();
    return by === 'team' || by === 'plan' || by === 'milestone' || by === 'none' ? by : 'person';
  });
  protected readonly groupWords = computed(() => GROUP_WORDS[this.groupBy()]);
  protected readonly groupOptions = (Object.keys(GROUP_WORDS) as GroupBy[]).map((key) => ({key, label: GROUP_WORDS[key]}));
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  /** Whose board and which: the reader's columns are remembered per person and project. */
  private readonly scopeKey = computed(() => this.projectKey());
  private readonly rememberedVersion = signal(0);
  private readonly remembered = computed(() => {
    this.rememberedVersion();
    return rememberedColumns(this.readerId(), this.scopeKey());
  });
  /** The columns shown: the address's, else the ones this person last chose here, else Ready to Done (D165). */
  protected readonly shown = computed(() => columnsFrom(this.columns()) ?? columnsFrom(this.remembered()) ?? DEFAULT_COLUMNS);
  protected readonly hidden = computed(() => hiddenColumns(this.shown()));
  private readonly shownCanceled = computed(() => this.shown().has('canceled'));
  protected readonly filtered = computed(() => !!(this.type() || this.milestone() || this.responsible() || this.overdue() || this.blocked()));
  protected readonly scopeName = computed(() => this.projects.knownName(this.projectKey()) ?? 'this project');
  /** Contributors, maintainers and admins add work; not at a past moment, and not to an archived project. */
  protected readonly canAdd = computed(() => {
    if (this.time.moment() || this.board()?.read_only) return false;
    const writable = (one: {your_role: string; status: string; archived?: unknown}) => one.your_role !== 'viewer' && one.status !== 'archived' && !one.archived;
    const project = this.record();
    return !!project && writable(project);
  });
  protected readonly plansLink = computed(() => workLink(this.projectKey(), 'plans'));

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
    if (this.unavailable() === 'missing') return `No project ${this.projectKey()} that you can see`;
    if (this.unavailable() === 'failed') return 'baton could not load your projects';
    const board = this.board();
    if (this.loading() && !board) return 'Loading the work board…';
    if (this.failure() && !board) return 'The work board could not load';
    if (!board) return '';
    if (board.read_only_reason === 'archived_project') return `${this.scopeName()} is archived: its board is read-only`;
    return workContext(board, this.scopeName(), false, this.filtered(), this.time.moment());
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
  /** The organization's work item types by name, for the Type filter; the address's type stays offered if the list did not load. */
  private readonly itemTypes = signal<readonly {readonly key: string; readonly name: string}[]>([]);
  protected readonly typeOptions = computed(() => {
    const listed = [...this.itemTypes()].sort((a, b) => a.name.localeCompare(b.name, 'en-US'));
    const type = this.type();
    return type && !listed.some((one) => one.key === type) ? [...listed, {key: type, name: kindOf(type).word}] : listed;
  });
  protected readonly people = computed(() =>
    (this.board()?.lanes ?? []).filter((lane) => lane.kind === 'person' && lane.holder?.member).map((lane) => ({id: lane.holder!.member!.id, name: lane.holder!.member!.display_name})),
  );
  protected readonly filterChips = computed(() => {
    const chips: {label: string; param: string}[] = [];
    const type = this.type();
    if (type) chips.push({label: `Type: ${this.typeOptions().find((one) => one.key === type)?.name ?? kindOf(type).word}`, param: 'type'});
    const milestone = this.milestone();
    if (milestone) chips.push({label: `Milestone: ${this.milestones().find((one) => one.id === milestone)?.name ?? 'a milestone'}`, param: 'milestone'});
    const responsible = this.responsible();
    if (responsible) chips.push({label: `Responsible: ${responsible === 'unassigned' ? 'Nobody yet' : responsible === 'me' ? 'Me' : (this.people().find((one) => one.id === responsible)?.name ?? 'someone')}`, param: 'responsible'});
    if (this.overdue()) chips.push({label: 'Overdue', param: 'overdue'});
    if (this.blocked()) chips.push({label: 'Blocked', param: 'blocked'});
    return chips;
  });
  protected readonly listLink = computed(() => workLink(this.projectKey(), 'list'));

  // ------------------------------------------------------------ the card's sheet and Give to…

  /** The card whose sheet is open beside the board. */
  protected readonly sheetCard = signal<WorkCard | null>(null);
  /** The card Give to… is open for, and the person or team the Move to menu chose. */
  protected readonly giving = signal<{readonly card: WorkCard; readonly to: string | null} | null>(null);
  protected readonly sheetFacts = computed(() => {
    const card = this.sheetCard();
    const api = card ? this.apiCard(card.id) : undefined;
    if (!card || !api) return null;
    const kind = kindOf(api.type);
    return {
      id: api.id,
      kind: kind.word,
      icon: kind.icon,
      chip: chipFor('item', api.state),
      who: this.holderOf(api)?.name ?? 'Nobody yet',
      due: api.due_date ? shortDate(api.due_date) : 'No due date',
      /** The item has a run: its sheet opens it too. */
      run: !!api.steps,
    };
  });
  protected readonly giveSubject = computed<GiveSubject>(() => {
    const giving = this.giving();
    const api = giving ? this.apiCard(giving.card.id) : undefined;
    return {title: giving?.card.title ?? '', holder: api ? this.holderOf(api) : null};
  });
  /** Who Give to… offers: the same people and teams as on a plan (give-choices.ts). */
  private readonly giveSources = computed<GiveSources>(() => {
    const giving = this.giving();
    return {
      lanes: this.board()?.lanes ?? [],
      team: this.record()?.team ?? null,
      teams: this.directory.teams(),
      grants: this.grants(),
      members: this.directory.memberById(),
      holder: giving ? (this.apiCard(giving.card.id)?.responsible?.member ?? null) : null,
      readerId: this.readerId(),
    };
  });
  protected readonly givePeople = computed<GivePerson[]>(() => givePeople(this.giveSources()));
  /** The project's grants, for the people Give to… offers. */
  private readonly grants = signal<readonly ProjectGrant[]>([]);
  protected readonly giveTeams = computed<GiveTeam[]>(() => giveTeams(this.giveSources()));
  protected readonly givePreselected = computed(() => {
    const to = this.giving()?.to;
    if (!to) return null;
    const lane = this.board()?.lanes.find((one) => one.key === to);
    if (lane?.kind === 'team' && lane.holder?.team) return `team:${lane.holder.team.id}`;
    if (lane?.holder?.member) return `person:${lane.holder.member.id}`;
    return null;
  });

  constructor() {
    effect(() => {
      this.projectKey();
      this.groupBy();
      this.shownCanceled();
      this.type();
      this.milestone();
      this.responsible();
      this.overdue();
      this.blocked();
      this.time.param();
      if (this.unavailable()) untracked(() => this.loading.set(false));
      if (!this.record()) return;
      untracked(() => void this.load());
    });
    // A remembered choice goes into the address, so a link to this board opens the same columns.
    effect(() => {
      const remembered = this.remembered();
      if (this.columns() || !remembered || !columnsFrom(remembered) || remembered === columnsParam(DEFAULT_COLUMNS)) return;
      untracked(() => void this.router.navigate([], {queryParams: {columns: columnsParam(columnsFrom(remembered)!)}, queryParamsHandling: 'merge', replaceUrl: true}));
    });
    // The list is its own view: …/work?view=list opens it with the same filters.
    effect(() => {
      const key = this.projectKey();
      if (this.view() !== 'list') return;
      untracked(() => void this.router.navigate(workLink(key, 'list'), {queryParams: {view: null, by: null, columns: null}, queryParamsHandling: 'merge', replaceUrl: true}));
    });
    void this.directory.load();
    void this.loadTypes();
    effect(() => {
      const project = this.record();
      if (!project) return;
      untracked(() => void this.loadGrants(project.id));
    });
    const live = inject(LiveStream)
      .on('item.', 'assignment.')
      .pipe(debounceTime(300))
      .subscribe(() => void this.load(true));
    inject(DestroyRef).onDestroy(() => live.unsubscribe());
  }

  private async loadGrants(projectId: string): Promise<void> {
    try {
      this.grants.set(await firstValueFrom(this.api.get('/v1/projects/{projectId}/grants', {path: {projectId}})));
    } catch {
      // Give to… then offers the team and the board's people only.
      this.grants.set([]);
    }
  }

  private async loadTypes(): Promise<void> {
    try {
      this.itemTypes.set(await firstValueFrom(this.api.get('/v1/item-types', {})));
    } catch {
      // The Type filter then offers only the type the address names.
      this.itemTypes.set([]);
    }
  }

  private async load(quiet = false): Promise<void> {
    // Never a read without the project the address names: it would answer for the whole organization.
    const project = this.record();
    if (!project) return;
    const generation = ++this.generation;
    if (!quiet) this.loading.set(true);
    const shownCanceled = this.shownCanceled();
    const query = {
      project: project.id,
      by: this.groupBy(),
      columns: shownCanceled ? '' : 'canceled',
      show_canceled: shownCanceled || undefined,
      type: this.type(),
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

  /** Start a run…: a run with its goal in this project, from the person's console sign-in session (D1122). */
  protected openStartRun(): void {
    this.startRunDialog()?.open();
  }

  /** The item is added: the toast says where it went, the board shows it, and focus moves to its card. */
  protected async onAdded(added: AddedItem): Promise<void> {
    if (added.state === 'backlog' && this.hidden().has('backlog')) this.toasts.show(added.toast, {label: 'Show the backlog', run: () => this.toggleColumn('backlog', true)});
    else this.toasts.show(added.toast);
    await this.load(true);
    afterNextRender(() => document.querySelector<HTMLElement>(`bt-work-board [id$="-c-${added.item.id}"]`)?.focus(), {injector: this.injector});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {type: null, milestone: null, responsible: null, overdue: null, blocked: null}, queryParamsHandling: 'merge'});
  }

  /** A card's title opens its sheet beside the board (D167): Open the item, Move to… and Give to…. */
  protected openCard(card: WorkCard): void {
    this.sheetCard.set(card);
  }

  protected closeSheet(): void {
    const card = this.sheetCard();
    this.sheetCard.set(null);
    if (card) afterNextRender(() => document.querySelector<HTMLElement>(`bt-work-board [id$="-t-${CSS.escape(card.id)}"]`)?.focus(), {injector: this.injector});
  }

  /**
   * The card as the board shows it now: the sheet stays open while the board reloads or changes its lanes. Below
   * 1100 px the sheet is a modal dialog, which leaves everything outside it inert, the board's menu too: there the
   * sheet closes, and the menu opens from the card's title on the board, where the move then shows.
   */
  protected moveFromSheet(trigger: HTMLElement): void {
    const open = this.sheetCard();
    const card = open ? (this.cards().find((one) => one.id === open.id) ?? open) : null;
    if (!card) return;
    const modal = !!trigger.closest('dialog:modal');
    if (modal) this.sheetCard.set(null);
    this.workBoard()?.openMoveMenu(card, modal ? null : trigger);
  }

  protected openGive(card: WorkCard, to: string | null = null): void {
    this.giving.set({card, to});
    afterNextRender(() => this.giveDialog()?.open(), {injector: this.injector});
  }

  /** Give to… chose someone: the card moves to their lane at once, with the reason, and the toast says so. */
  protected onGiven(given: Given): void {
    const giving = this.giving();
    const card = giving ? this.apiCard(giving.card.id) : undefined;
    this.giveDialog()?.close();
    if (!giving || !card) return;
    const write: AssigneeWrite = given.to.kind === 'team' ? {team: given.to.id} : {member: given.to.id};
    // Lanes by plan, milestone or priority only group (lane_moves false): the card stays in its lane.
    const lanesMove = this.board()?.lane_moves ?? false;
    const lane = lanesMove
      ? this.board()?.lanes.find((one) => (given.to.kind === 'team' ? one.holder?.team?.id === given.to.id && one.kind === 'team' : one.kind === 'person' && one.holder?.member?.id === given.to.id))
      : undefined;
    const move: WorkMove = {card: giving.card, from: {column: giving.card.column, lane: giving.card.lane}, to: {column: giving.card.column, lane: lane?.key ?? giving.card.lane}, how: 'menu'};
    this.sheetCard.set(null);
    void this.send(move, {base_version: card.version, responsible: write, assignment_reason: given.reason || undefined}, given.toast).then((moved) => {
      // A refused give draws the card again on its own lane, so the Give to… that opened the dialog is gone: focus
      // goes to the new one, beside the refusal the card reads out, unless the reader went on elsewhere meanwhile.
      if (!moved && (!document.activeElement || document.activeElement === document.body)) this.workBoard()?.focusGive(giving.card.id);
    });
  }

  /** Who has a card now: a person (with an away date) or a team. */
  private holderOf(card: Board['lanes'][number]['cells'][number]['cards'][number]): GiveSubject['holder'] {
    const who = card.responsible;
    if (!who) return null;
    if (who.team) return {kind: 'team', id: who.team.id, name: /team$/i.test(who.team.name) ? who.team.name : `${who.team.name} team`};
    if (who.member) {
      // A card may not repeat the away date its person's lane carries.
      const lane = this.board()?.lanes.find((one) => one.kind === 'person' && one.holder?.member?.id === who.member!.id);
      const away = who.away_until ?? lane?.holder?.away_until ?? null;
      return {kind: 'person', id: who.member.id, name: who.member.display_name, away: away ? shortDate(away) : null};
    }
    return null;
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
    let needsReason: Omit<PendingMove, 'move' | 'request'> | null = null;
    if (move.to.column !== move.from.column) {
      const transition = card.moves.find((one) => one.to === move.to.column);
      if (!transition) return;
      request.event = transition.event;
      if (transition.needs_reason) {
        const to = this.columnLabel(move.to.column);
        needsReason = {heading: `Move “${card.title}” to ${to}?`, lead: `${to} needs a reason, shown on the item.`, label: 'Reason', action: `Move to ${to}`};
      }
    }
    if (move.to.lane !== move.from.lane) {
      const lane = this.board()?.lanes.find((one) => one.key === move.to.lane);
      request.responsible = this.assigneeOf(lane);
      const holder = card.responsible ? (card.responsible.member?.display_name ?? card.responsible.team?.name ?? 'The team') : null;
      if (holder && request.responsible !== null) {
        const name = lane?.label ?? 'them';
        needsReason ??= this.isReaderLane(lane)
          ? {heading: `Take “${card.title}”?`, lead: `${holder} is told, with your reason. If you may not give it to yourself, it becomes your request to take it.`, label: 'Why, shown to the people it changes', action: 'Take it'}
          : {heading: `Give “${card.title}” to ${name}?`, lead: `${holder} is told, with your reason.`, label: 'Why, shown to the people it changes', action: `Give it to ${name}`};
      } else if (holder) {
        // To Nobody yet: the responsible's own hand back, or someone else's work taken from them; both need a reason (R54.11).
        const scope = this.scopeName();
        const own = !!card.responsible?.member && card.responsible.member.id === this.readerId();
        needsReason ??= own
          ? {heading: `Hand back “${card.title}”?`, lead: `It goes back to nobody, and anyone in ${scope} can ask to take it.`, label: 'Why, shown to the people it changes', action: 'Hand it back'}
          : this.toNobody(card.title, holder, card.responsible?.member ? holder.split(' ')[0] : holder, lane?.label ?? 'Nobody yet', scope, this.assigneeOf(this.board()?.lanes.find((one) => one.key === move.from.lane)), move.to.column !== move.from.column ? this.columnLabel(move.to.column) : null);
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
    const back = pending.back;
    void this.send(pending.move, request, pending.toast, back ? {request: {responsible: back.responsible, assignment_reason: undoReason(back.reason, result.reason)}, toast: back.toast} : undefined);
  }

  /**
   * Moving a card someone has to Nobody yet asks first, like any move that takes a card from its responsible (D1045):
   * "Move Fee cap tests for DE and NL to Nobody yet?", and the toast names who is told, and the column when the drag
   * changed it too (`column`). Its Undo gives the card back to them with the move's own reason, named as an undo.
   */
  private toNobody(title: string, holder: string, short: string, nobody: string, scope: string, from: AssigneeWrite | null, column: string | null): Omit<PendingMove, 'move' | 'request'> {
    return {
      back: from ? {responsible: from, reason: `Undo of the move to ${nobody}: `, toast: (back) => `Gave “${title}” back to ${holder}${back ? `, in ${back}` : ''}.`} : undefined,
      heading: `Move ${title} to ${nobody}?`,
      lead: `It waits in ${nobody}; anyone in ${scope} can ask to take it.`,
      detail: `${holder} is told, with your reason.`,
      label: 'Why, shown to the people it changes',
      action: `Move it to ${nobody}`,
      safe: `Keep it with ${short}`,
      toast: `Moved “${title}” to ${column ? `${column}, ` : ''}${nobody}. ${holder} is told.`,
    };
  }

  /** The reader's own lane: a move into it takes the work, or asks to take it. */
  private isReaderLane(lane: Board['lanes'][number] | undefined): boolean {
    return lane?.kind === 'person' && !!lane.holder?.member && lane.holder.member.id === this.readerId();
  }

  private assigneeOf(lane: Board['lanes'][number] | undefined): AssigneeWrite | null {
    if (!lane || lane.kind === 'unassigned') return null;
    if (lane.kind === 'team' && lane.holder?.team) return {team: lane.holder.team.id};
    if (lane.holder?.agent) return {agent: lane.holder.agent.id};
    return lane.holder?.member ? {member: lane.holder.member.id} : null;
  }

  /** A column's name on this board: "In progress". */
  private columnLabel(column: string): string {
    return this.boardColumns().find((one) => one.key === column)?.label ?? column;
  }

  private apiCard(id: string) {
    const board = this.board();
    return board ? allCards(board).find((card) => card.id === id) : undefined;
  }

  /**
   * Shows the move at once, sends it, and confirms it with Undo; a refusal puts the card back and says why. `back`
   * is the Undo of a move that took the card from someone: it gives the card back with its own request and toast.
   * Answers false when baton refused the move.
   */
  private async send(move: WorkMove, request: MoveRequest, toast?: string, back?: {readonly request: Pick<MoveRequest, 'responsible' | 'assignment_reason'>; readonly toast: GiveBack['toast']}): Promise<boolean> {
    const before = this.board();
    if (!before) return false;
    this.board.set(this.moved(before, move));
    this.refusals.update((now) => {
      const next = new Map(now);
      next.delete(move.card.id);
      return next;
    });
    try {
      const answer = await firstValueFrom(this.api.post('/v1/items/{itemId}:move', {path: {itemId: move.card.id}, body: request, idempotencyKey: newIdempotencyKey()}));
      // A move into the reader's own lane that the assignment rule does not allow opened a take request instead: the
      // card stays where it was, marked, and the toast names who decides.
      if (answer.take_request) {
        const holder = allCards(before).find((one) => one.id === move.card.id)?.responsible;
        this.board.set(this.replace(before, answer.card));
        const to = answer.take_request.to;
        const decider = to.member?.display_name ?? to.team?.name ?? 'The one who answers for it';
        const until = holder ? `it stays with ${assigneeWords(holder)}` : 'nobody has it';
        // A decider skipped on the way (away, or without the role now) is named, so the mover knows why it went on (R56.3).
        const skipped = (answer.take_request.take?.passed_over ?? []).map(({member, reason, until: back}) =>
          reason === 'away' ? `${member.display_name} is away${back ? ` until ${shortDate(back)}` : ''}.` : `${member.display_name} no longer decides it.`,
        );
        this.toasts.show(
          skipped.length
            ? `You asked to take “${move.card.title}”. ${decider} has your request. ${skipped.join(' ')} Until then ${until}.`
            : `You asked to take “${move.card.title}”. ${decider} decides; until then ${until}.`,
        );
        return true;
      }
      const after = this.board();
      if (after) this.board.set(this.replace(after, answer.card));
      const warning = answer.warnings.find((one) => one.code === 'over_wip_limit')?.text;
      const message = toast ?? moveMessage(move, this.boardColumns(), this.lanes(), this.cards());
      const words = warning && !message.includes(warning) ? `${message} ${warning}` : message;
      if (back) {
        // A move that changed the column too goes back whole, column and person in one move, when the card's state
        // machine allows the way back without a reason; otherwise it has no Undo, as undoOf.
        const moved = move.to.column !== move.from.column;
        const event = moved ? answer.card.moves.find((one) => one.to === move.from.column && !one.needs_reason)?.event : undefined;
        if (moved && !event) {
          this.toasts.show(words);
          return true;
        }
        const reverse: WorkMove = {card: move.card, from: move.to, to: move.from, how: move.how};
        const giveBack = {base_version: answer.card.version, ...(event ? {event} : {}), ...back.request};
        this.toasts.undoable(words, () => void this.send(reverse, giveBack, back.toast(event ? this.columnLabel(move.from.column) : null)));
        return true;
      }
      const undo = this.undoOf(move, answer.card.moves);
      if (undo) this.toasts.undoable(words, () => this.onMove(undo));
      else this.toasts.show(words);
    } catch (error) {
      this.board.set(before);
      const failure = toApiError(error);
      const why = saidFor(failure, 'baton did not answer, so the card did not move. Try again in a moment.', {project: this.scopeName()});
      this.refusals.update((now) => new Map(now).set(move.card.id, why));
      return false;
    }
    return true;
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
