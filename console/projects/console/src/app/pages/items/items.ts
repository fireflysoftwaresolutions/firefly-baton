import {Component, DestroyRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {BusyButton, CopyDetails, AgentMark, Avatar, Banner, Clock, Icon, LiveAnnouncer, PageHeader, StateChip, TeamMark, Toasts, chipFor, type Board, type BoardCard, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {workLink} from '../../core/routes';
import {WorkTabs} from '../work/work-tabs';
import {AddItemDialog, type AddedItem} from '../../ui/add-item/add-item-dialog';
import {assigneeWords, kindOf, listContext} from '../work/work-model';
import {COLUMNS, PRIORITY_WORDS, dateLabel, listRows, matches, partialCells, sortRows, type SortDirection, type SortKey} from './items-model';

const PER_CELL = 100;

/**
 * The work list (console.md, Work, as a list): the same question as the board, what is open, who has it and what is
 * in the way, as one sortable table of the open items and the backlog, never Done. Work, State, Responsible,
 * Priority (not on the card face, D166), Due and Milestone; filters in the address, a search by title or id.
 */
@Component({
  selector: 'bt-items-page',
  imports: [BusyButton, CopyDetails, AddItemDialog, AgentMark, Avatar, Banner, Icon, PageHeader, RouterLink, StateChip, TeamMark, WorkTabs],
  templateUrl: './items.html',
  styleUrl: './items.css',
})
export class ItemsPage {
  readonly org = input.required<string>();
  readonly project = input.required<string>();
  readonly milestone = input<string | undefined>(undefined);
  readonly responsible = input<string | undefined>(undefined);
  readonly overdue = input<string | undefined>(undefined);
  readonly blocked = input<string | undefined>(undefined);
  readonly q = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  private readonly router = inject(Router);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  private readonly clock = inject(Clock);
  private readonly addDialog = viewChild<AddItemDialog>('addDialog');

  protected readonly columns = COLUMNS;
  protected readonly key = computed(() => `${this.org()}/${this.project()}`);
  protected readonly record = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly name = computed(() => this.record()?.name ?? this.key());
  protected readonly boardLink = computed(() => workLink(this.key()));
  protected readonly plansLink = computed(() => workLink(this.key(), 'plans'));
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.key())]);
  protected readonly filtered = computed(() => !!(this.milestone() || this.responsible() || this.overdue() || this.blocked()));

  protected readonly board = signal<Board | null>(null);
  /** The rest of cells the board answered in part, read with "Show the rest". */
  private readonly extra = signal<readonly BoardCard[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly loadingRest = signal(false);
  protected readonly search = signal('');
  protected readonly sort = signal<{key: SortKey; direction: SortDirection} | null>(null);
  protected readonly sortStatus = signal('');
  private generation = 0;

  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly canAdd = computed(() => {
    const project = this.record();
    return !!project && project.your_role !== 'viewer' && project.status !== 'archived' && !project.archived && !this.board()?.read_only;
  });
  private readonly listed = computed(() => {
    const board = this.board();
    if (!board) return [];
    const seen = new Set<string>();
    return [...listRows(board), ...this.extra()].filter((card) => !seen.has(card.id) && !!seen.add(card.id));
  });
  protected readonly rows = computed(() => {
    const shown = this.listed().filter((card) => matches(card, this.search()));
    const sort = this.sort();
    return sort ? sortRows(shown, sort.key, sort.direction) : shown;
  });
  protected readonly rest = computed(() => {
    const board = this.board();
    if (!board || this.extra().length) return null;
    const cells = partialCells(board);
    if (!cells.length) return null;
    const missing = cells.reduce((sum, cell) => sum + cell.count - cell.shown, 0);
    return {cells, missing};
  });
  protected readonly empty = computed(() => !!this.board() && this.listed().length === 0);
  protected readonly context = computed(() => {
    if (this.projects.loaded() && !this.record()) return `No project ${this.key()} that you can see`;
    if (this.denied()) return `${this.name()} is visible to its team only`;
    if (this.failure() && !this.board()) return 'The work list could not load';
    if (!this.board()) return 'Loading the work…';
    const query = this.search().trim();
    if (query && !this.rows().length) return `No open item matches “${query}”`;
    return listContext(this.listed(), this.name(), this.filtered());
  });

  protected readonly milestones = computed(() => {
    const seen = new Map<string, string>();
    for (const card of this.listed()) if (card.milestone) seen.set(card.milestone.id, card.milestone.name);
    return [...seen].map(([id, name]) => ({id, name}));
  });
  protected readonly people = computed(() => {
    const seen = new Map<string, string>();
    for (const card of this.listed()) if (card.responsible?.member) seen.set(card.responsible.member.id, card.responsible.member.display_name);
    return [...seen].map(([id, name]) => ({id, name})).sort((a, b) => a.name.localeCompare(b.name));
  });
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

  protected readonly chip = (card: BoardCard) => chipFor('item', card.state);
  protected readonly kind = (card: BoardCard) => kindOf(card.type);
  protected readonly whoWords = (card: BoardCard) => assigneeWords(card.responsible);
  protected readonly priorityWords = (card: BoardCard) => PRIORITY_WORDS[card.priority];
  protected readonly due = (card: BoardCard) => (card.due_date ? dateLabel(card.due_date, this.clock.now()) : null);

  constructor() {
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
    effect(() => this.search.set(this.q() ?? ''));
    effect(() => {
      const project = this.record();
      this.milestone();
      this.responsible();
      this.overdue();
      this.blocked();
      if (!project) {
        if (this.projects.loaded()) this.loading.set(false);
        return;
      }
      untracked(() => void this.load(project.id));
    });
    const subscription = this.live
      .on('item.', 'assignment.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.record();
        if (project) void this.load(project.id, true);
      });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  /** The list's scope and filters, as the board and its cells read them. */
  private filters(projectId: string) {
    return {
      project: projectId,
      by: 'none' as const,
      milestone: this.milestone(),
      responsible: this.responsible(),
      overdue: this.overdue() === 'true' || undefined,
      blocked: this.blocked() === 'true' || undefined,
    };
  }

  private query(projectId: string) {
    return {...this.filters(projectId), columns: 'done,canceled', per_cell: PER_CELL};
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (!quiet) this.loading.set(true);
    try {
      const board = await firstValueFrom(this.api.get('/v1/board', {query: this.query(projectId)}));
      if (generation !== this.generation) return;
      this.board.set(board);
      this.extra.set([]);
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      this.failure.set(toApiError(error));
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  protected retry(): void {
    const project = this.record();
    if (project) void this.load(project.id);
  }

  /** Reads the cards the board did not send, cell by cell, page by page (listBoardCards). */
  protected async showRest(): Promise<void> {
    const project = this.record();
    const rest = this.rest();
    if (!project || !rest) return;
    this.loadingRest.set(true);
    try {
      const found: BoardCard[] = [];
      for (const cell of rest.cells) {
        let cursor: string | null = cell.cursor;
        while (cursor) {
          const filters = this.filters(project.id);
          const page: {items: BoardCard[]; next_cursor: string | null} = await firstValueFrom(this.api.get('/v1/board/cards', {query: {...filters, lane: cell.lane, state: cell.state, cursor, limit: PER_CELL}}));
          found.push(...page.items);
          cursor = page.next_cursor;
        }
      }
      this.extra.set(found);
      this.announcer.announce(`Showing all ${this.listed().length} items.`);
    } catch (error) {
      this.failure.set(toApiError(error));
    } finally {
      this.loadingRest.set(false);
    }
  }

  protected setParam(param: string, value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value || null}, queryParamsHandling: 'merge'});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {milestone: null, responsible: null, overdue: null, blocked: null}, queryParamsHandling: 'merge'});
  }

  /** The search filters at once and goes into the address, so a link keeps it. */
  protected find(value: string): void {
    this.search.set(value);
    void this.router.navigate([], {queryParams: {q: value.trim() || null}, queryParamsHandling: 'merge', replaceUrl: true});
  }

  protected clearSearch(): void {
    this.find('');
  }

  /** Sorts by a column: ascending first, then each press toggles; the status line says what happened. */
  protected sortBy(key: SortKey): void {
    const current = this.sort();
    const direction: SortDirection = current?.key === key && current.direction === 'ascending' ? 'descending' : 'ascending';
    this.sort.set({key, direction});
    this.sortStatus.set(`Sorted by ${COLUMNS.find((column) => column.key === key)?.label ?? key}, ${direction}, ${this.rows().length} rows`);
  }

  protected sortFromSelect(value: string): void {
    if (!value) {
      this.sort.set(null);
      this.sortStatus.set('Sorted by state, then the board’s order.');
      return;
    }
    const [key, direction] = value.split(':') as [SortKey, SortDirection];
    this.sort.set({key, direction});
    this.sortStatus.set(`Sorted by ${COLUMNS.find((column) => column.key === key)?.label ?? key}, ${direction}, ${this.rows().length} rows`);
  }

  protected ariaSort(key: SortKey): 'ascending' | 'descending' | null {
    const sort = this.sort();
    return sort?.key === key ? sort.direction : null;
  }

  protected sortValue(): string {
    const sort = this.sort();
    return sort ? `${sort.key}:${sort.direction}` : '';
  }

  protected openAddItem(): void {
    this.addDialog()?.open();
  }

  /** The item is added: the toast says where it went, the list shows it, and focus moves to its row. */
  protected async onAdded(added: AddedItem): Promise<void> {
    this.toasts.show(added.toast);
    const project = this.record();
    if (project) await this.load(project.id, true);
    afterNextRender(() => document.querySelector<HTMLElement>(`.work-table [data-item="${added.item.id}"] .row-link`)?.focus(), {injector: this.injector});
  }
}
