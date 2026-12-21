import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {Banner, Clock, Command, Empty, Icon, LiveAnnouncer, StateChip, chipFor, type Label, type Member, type WorkItem} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {PageHead} from '../../ui/page-head';
import {BUCKETS, type Bucket, type SortDirection, type SortKey, dateLabel, isBlocked, itemsAnswer, newestClosedFirst, sortItems, withHierarchy} from './items-model';

const PAGE = 50;
const COUNT_LIMIT = 200;
const RETRY_MS = 10_000;
const COLUMNS: readonly {readonly key: SortKey; readonly label: string}[] = [
  {key: 'id', label: 'Item'},
  {key: 'title', label: 'Title'},
  {key: 'state', label: 'State'},
  {key: 'assignee', label: 'Assignee'},
  {key: 'lock', label: 'Lock'},
  {key: 'due', label: 'Due'},
];
const TYPES: readonly {readonly value: WorkItem['type']; readonly label: string}[] = [
  {value: 'task', label: 'Task'},
  {value: 'feature', label: 'Feature'},
  {value: 'bug', label: 'Bug'},
  {value: 'spike', label: 'Spike'},
];
const STATES: readonly {readonly value: WorkItem['state']; readonly label: string}[] = [
  {value: 'backlog', label: 'Backlog'},
  {value: 'ready', label: 'Ready'},
  {value: 'in_progress', label: 'In progress'},
  {value: 'blocked', label: 'Blocked'},
  {value: 'in_review', label: 'In review'},
];

/**
 * Work items (console.md): what is open in the project, who has it, and what is blocked. Buckets as tabs, filters
 * in the URL, a real table with sortable headers that becomes labeled cards on phones, and pages of 50.
 */
@Component({
  selector: 'bt-items-page',
  imports: [Banner, Command, Empty, Icon, PageHead, RouterLink, StateChip],
  templateUrl: './items.html',
  styleUrl: './items.css',
})
export class ItemsPage {
  readonly owner = input.required<string>();
  readonly repo = input.required<string>();
  readonly bucket = input<string | undefined>(undefined);
  readonly type = input<string | undefined>(undefined);
  readonly state = input<string | undefined>(undefined);
  readonly label = input<string | undefined>(undefined);
  readonly assignee = input<string | undefined>(undefined);
  readonly blocked = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  private readonly router = inject(Router);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly clock = inject(Clock);

  protected readonly columns = COLUMNS;
  protected readonly buckets = BUCKETS;
  protected readonly types = TYPES;
  protected readonly states = STATES;
  protected readonly key = computed(() => `${this.owner()}/${this.repo()}`);
  protected readonly project = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly name = computed(() => this.project()?.name ?? this.key());
  protected readonly currentBucket = computed<Bucket>(() => (BUCKETS.some((one) => one.id === this.bucket()) ? (this.bucket() as Bucket) : 'now'));
  protected readonly bucketLabel = computed(() => BUCKETS.find((one) => one.id === this.currentBucket())?.label ?? 'Now');
  protected readonly filtered = computed(() => !!(this.type() || this.state() || this.label() || this.assignee() || this.blocked()));

  protected readonly items = signal<readonly WorkItem[] | null>(null);
  protected readonly cursor = signal<string | null>(null);
  protected readonly counts = signal<Partial<Record<Bucket, string>>>({});
  protected readonly anyItems = signal(true);
  protected readonly parents = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly labels = signal<readonly Label[]>([]);
  protected readonly people = signal<readonly Member[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loading = signal(true);
  protected readonly loadingMore = signal(false);
  protected readonly filtersOpen = signal(false);
  protected readonly sort = signal<{key: SortKey; direction: SortDirection} | null>(null);
  protected readonly sortStatus = signal('');
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly rows = computed(() => {
    const items = this.items() ?? [];
    const sort = this.sort();
    if (sort) return sortItems(items, sort.key, sort.direction).map((item) => ({item, child: false}));
    return withHierarchy(items);
  });
  protected readonly answer = computed(() => {
    if (this.projects.loaded() && !this.project()) return `No project ${this.key()} that you can see.`;
    if (this.denied()) return `${this.name()} is visible to its team only.`;
    if (this.failure() && !this.items()) return 'baton could not load the work items.';
    const items = this.items();
    if (!items) return 'Loading the work items…';
    return itemsAnswer(items, this.currentBucket(), this.name(), this.filtered(), this.anyItems());
  });
  protected readonly caption = computed(() => `Work items in ${this.bucketLabel()}, ${this.name()}`);
  protected readonly filterChips = computed(() => {
    const chips: {label: string; param: string}[] = [];
    const type = this.type();
    if (type) chips.push({label: `Type: ${TYPES.find((one) => one.value === type)?.label ?? type}`, param: 'type'});
    const state = this.state();
    if (state) chips.push({label: `State: ${STATES.find((one) => one.value === state)?.label ?? state}`, param: 'state'});
    const label = this.label();
    if (label) chips.push({label: `Label: ${label}`, param: 'label'});
    const assignee = this.assignee();
    if (assignee) chips.push({label: `Assignee: ${assignee === 'me' ? 'me' : this.people().find((one) => one.id === assignee)?.display_name ?? 'a person'}`, param: 'assignee'});
    if (this.blocked() === 'true') chips.push({label: 'Has a blocker', param: 'blocked'});
    return chips;
  });
  protected readonly chip = (item: WorkItem) => chipFor('item', item.state);
  protected readonly isBlocked = isBlocked;

  constructor() {
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
    effect(() => {
      const project = this.project();
      this.currentBucket();
      this.type();
      this.state();
      this.label();
      this.assignee();
      this.blocked();
      if (!project) {
        if (this.projects.loaded()) this.loading.set(false);
        return;
      }
      untracked(() => {
        this.sort.set(null);
        void this.load(project.id);
      });
    });
    effect(() => {
      const project = this.project();
      if (project) untracked(() => void this.loadChoices());
    });
    const subscription = this.live
      .on('item.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.project();
        if (project) void this.load(project.id, true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  private query(projectId: string, extra: Record<string, string | number | boolean | undefined> = {}) {
    return {
      project: projectId,
      type: this.type() as WorkItem['type'] | undefined,
      state: this.state() as WorkItem['state'] | undefined,
      label: this.label(),
      assignee: this.assignee(),
      blocked: this.blocked() === 'true' ? true : undefined,
      limit: PAGE,
      ...extra,
    };
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) {
      this.loading.set(true);
      this.items.set(null);
    }
    try {
      const bucket = this.currentBucket();
      let items: WorkItem[];
      let cursor: string | null = null;
      if (bucket === 'done') {
        const [done, canceled] = await Promise.all(
          (['done', 'canceled'] as const).map((state) => firstValueFrom(this.api.get('/v1/items', {query: {...this.query(projectId), state, limit: COUNT_LIMIT}}))),
        );
        items = newestClosedFirst([...done.items, ...canceled.items]);
      } else {
        const page = await firstValueFrom(this.api.get('/v1/items', {query: this.query(projectId, {bucket})}));
        items = page.items;
        cursor = page.next_cursor;
      }
      const counts = await this.loadCounts(projectId);
      if (generation !== this.generation) return;
      this.items.set(items);
      this.cursor.set(cursor);
      this.counts.set(counts.labels);
      this.anyItems.set(counts.any || items.length > 0);
      this.failure.set(null);
      void this.loadParents(items);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  /** The count of each open bucket, for the tabs; "200+" beyond what one page holds. */
  private async loadCounts(projectId: string): Promise<{labels: Partial<Record<Bucket, string>>; any: boolean}> {
    const buckets = ['now', 'next', 'later'] as const;
    const pages = await Promise.all(
      buckets.map((bucket) => firstValueFrom(this.api.get('/v1/items', {query: {project: projectId, bucket, limit: COUNT_LIMIT}})).catch(() => null)),
    );
    const labels: Partial<Record<Bucket, string>> = {};
    let any = false;
    pages.forEach((page, index) => {
      if (!page) return;
      if (page.items.length) any = true;
      labels[buckets[index]] = page.next_cursor ? `${page.items.length}+` : String(page.items.length);
    });
    return {labels, any};
  }

  /** The titles of parents that are not in the list, for "in Refunds API" under a child. */
  private async loadParents(items: readonly WorkItem[]): Promise<void> {
    const listed = new Map(items.map((item) => [item.id, item.title]));
    const missing = [...new Set(items.map((item) => item.parent).filter((parent): parent is string => !!parent && !listed.has(parent)))].slice(0, 20);
    const found = await Promise.all(missing.map((id) => firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: id}})).catch(() => null)));
    const titles = new Map(listed);
    for (const item of found) if (item) titles.set(item.id, item.title);
    this.parents.set(titles);
  }

  private async loadChoices(): Promise<void> {
    const [labels, people] = await Promise.all([
      firstValueFrom(this.api.get('/v1/labels', {query: {limit: 200}})).catch(() => null),
      firstValueFrom(this.api.get('/v1/members', {query: {status: 'active', limit: 200}})).catch(() => null),
    ]);
    this.labels.set(labels?.items ?? []);
    this.people.set([...(people?.items ?? [])].sort((a, b) => a.display_name.localeCompare(b.display_name)));
  }

  protected async more(): Promise<void> {
    const project = this.project();
    const cursor = this.cursor();
    if (!project || !cursor) return;
    this.loadingMore.set(true);
    try {
      const page = await firstValueFrom(this.api.get('/v1/items', {query: this.query(project.id, {bucket: this.currentBucket(), cursor})}));
      this.items.set([...(this.items() ?? []), ...page.items]);
      this.cursor.set(page.next_cursor);
      void this.loadParents(this.items() ?? []);
    } catch (error) {
      this.failure.set(toApiError(error));
    } finally {
      this.loadingMore.set(false);
    }
  }

  protected retry(): void {
    const project = this.project();
    if (project) void this.load(project.id);
  }

  protected bucketLink(bucket: Bucket) {
    return {bucket: bucket === 'now' ? null : bucket};
  }

  protected setParam(param: string, value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value || null}, queryParamsHandling: 'merge'});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {type: null, state: null, label: null, assignee: null, blocked: null}, queryParamsHandling: 'merge'});
  }

  /** Sorts by a column: ascending first, then each press toggles; the status line says what happened. */
  protected sortBy(key: SortKey): void {
    const current = this.sort();
    const direction: SortDirection = current?.key === key && current.direction === 'ascending' ? 'descending' : 'ascending';
    this.sort.set({key, direction});
    const label = COLUMNS.find((column) => column.key === key)?.label ?? key;
    this.sortStatus.set(`Sorted by ${label}, ${direction}, ${this.items()?.length ?? 0} rows`);
  }

  protected sortFromSelect(value: string): void {
    if (!value) {
      this.sort.set(null);
      this.announcer.announce('Sorted as baton lists them: priority, then the latest change.');
      return;
    }
    const [key, direction] = value.split(':') as [SortKey, SortDirection];
    this.sort.set({key, direction});
    this.announcer.announce(`Sorted by ${COLUMNS.find((column) => column.key === key)?.label ?? key}, ${direction}.`);
  }

  protected ariaSort(key: SortKey): 'ascending' | 'descending' | null {
    const sort = this.sort();
    return sort?.key === key ? sort.direction : null;
  }

  protected sortValue(): string {
    const sort = this.sort();
    return sort ? `${sort.key}:${sort.direction}` : '';
  }

  protected assigneeName(item: WorkItem): string | null {
    return item.assignee?.member?.display_name ?? item.assignee?.team?.name ?? item.assignee?.agent?.label ?? null;
  }

  protected due(item: WorkItem): string | null {
    return item.due_date ? dateLabel(item.due_date, this.clock.now()) : null;
  }
}
