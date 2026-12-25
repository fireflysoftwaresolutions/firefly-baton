import {Component, DestroyRef, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  BusyButton,
  CopyDetails,
  AttributionLine,
  Banner,
  Clock,
  READER_TIME_ZONE,
  Command,
  Empty,
  Icon,
  PartTree,
  Sheet,
  Skeleton,
  StateChip,
  Time,
  Toasts,
  agentOnDevice,
  buildOutline,
  count,
  firstName,
  possessive,
  refId,
  traceTypeWord,
  trustChip,
  type IconName,
  type OutlineEntry,
  type Session,
  type TraceDirection,
  type TraceNode,
  type TracePage,
  type Result,
  type Trail,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {Projects} from '../../core/projects';
import {historyLink} from '../../core/routes';
import {SheetRoute} from '../../core/sheet-route';
import {TimeControl} from '../../core/time-control';
import {asOfRefusal} from '../../claims/as-of-words';
import {PageHead} from '../../ui/page-head';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {TimeControlButton} from '../../ui/time-control';
import {HistoryTabs} from './history-tabs';
import {outlineParts, recordsBeyond, restrictedOwner, resultRows, resultsContext, traceAnswer, traceChip, traceRef, typedOf, type ResultRow} from './history-model';

const MAX_LINKS = 5;
const DEFAULT_LINKS = 3;

interface Opened {
  readonly ref: string;
  readonly session: Session;
}

/** A start the empty page offers: a result first, then a dataset version, then a commit. */
interface Example {
  readonly ref: string;
  readonly label: string;
  readonly icon: IconName;
}

type Entry = OutlineEntry;

/**
 * The trace explorer (console.md, Trace explorer): who and what made this result? Start from a result, a document, a
 * dataset version, an item or a commit; the chain in one sentence; the walk as a tree in one card, each line after the
 * link that reaches it, each record's details in a sheet. Another member's older sessions open only for admins and
 * auditors, with a reason the journal keeps.
 */
@Component({
  selector: 'bt-history-page',
  imports: [BusyButton, CopyDetails, AttributionLine, Banner, Command, Empty, HistoryTabs, Icon, PageHead, PartTree, ProjectUnavailable, RouterLink, Sheet, Skeleton, StateChip, Time, TimeControlButton],
  templateUrl: './history.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/trace.css',
})
export class HistoryPage {
  /** Query parameters (router input binding). */
  /** The project in the address; none in All projects, which shows every project's results (D261). */
  readonly org = input<string | undefined>(undefined);
  readonly project = input<string | undefined>(undefined);
  readonly from = input<string | undefined>(undefined);
  readonly direction = input<string | undefined>(undefined);
  readonly hops = input<string | undefined>(undefined);
  readonly detail = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly reader = inject(ConsoleSession);
  private readonly toasts = inject(Toasts);
  private readonly sheets = inject(SheetRoute);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly time = inject(TimeControl);
  protected readonly projects = inject(Projects);
  protected readonly projectKey = computed(() => (this.org() && this.project() ? `${this.org()}/${this.project()}` : null));
  /** An address naming no project the reader can see, or a project list that did not load: History reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.projectKey()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  private readonly readable = computed(() => {
    const kind = this.projects.scopeOf(this.projectKey()).kind;
    return kind === 'all' || kind === 'project';
  });
  protected readonly scopeName = computed(() => {
    const key = this.projectKey();
    return key ? (this.projects.knownName(key) ?? 'this project') : (this.reader.me()?.organization.name ?? 'your projects');
  });
  protected readonly trail = computed<Trail>(() => {
    const key = this.projectKey();
    return key ? [this.projects.trailStep(key)] : [{label: 'All projects', icon: 'layers'}];
  });
  /** History's address, for Look up and Trace from here: the place's own History. */
  protected readonly here = computed(() => historyLink(this.projectKey()));
  /** History's home: the results of the last 14 days, newest first; null until read. */
  protected readonly results = signal<readonly ResultRow[] | null>(null);
  protected readonly resultsFailed = signal<ApiError | null>(null);
  protected readonly projectOf = (id: string | null | undefined) => (id ? this.projects.byId(id)?.name ?? null : null);
  /** The past moment the URL names (`as_of`): sent with the walk and kept on links between traces. */
  protected readonly asOf = computed(() => {
    const asOf = this.time.asOf();
    return !asOf ? null : asOf.kind === 'time' ? asOf.at.toISOString() : String(asOf.position);
  });

  protected readonly typed = signal('');
  protected readonly page = signal<TracePage | null>(null);
  /** The run step a result trace's start was recorded in, with the link that opens the run there. */
  protected readonly runLine = signal<{readonly recorded: string; readonly run: string; readonly step: number} | null>(null);
  protected readonly loading = signal(false);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly loadingMore = signal(false);
  protected readonly reasons = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly reasonDrafts = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly reasonErrors = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly opened = signal<ReadonlyMap<string, Opened>>(new Map());
  protected readonly opening = signal<string | null>(null);
  /** Records the reader closed in the tree; everything else the walk reached is open. */
  protected readonly collapsed = signal<ReadonlySet<string>>(new Set());
  private readonly tree = viewChild(PartTree);
  private generation = 0;

  protected readonly directions: readonly (readonly [TraceDirection, string])[] = [
    ['up', 'Back to what made it'],
    ['down', 'Forward to what uses it'],
    ['both', 'Both ways'],
  ];
  protected readonly examples: readonly Example[] = [
    {ref: 'item:DLV-ii8vx3n5p7rs', label: 'EU fee report', icon: 'package'},
    {ref: 'dataset:sales.orders@12', label: 'sales.orders v12', icon: 'database'},
    {ref: 'commit:c3d4e5f', label: 'c3d4e5f', icon: 'git-commit-horizontal'},
  ];

  protected readonly startRef = computed(() => this.from() ?? null);
  protected readonly way = computed<TraceDirection>(() => (this.direction() === 'up' || this.direction() === 'down' ? this.direction() as TraceDirection : 'both'));
  protected readonly links = computed(() => {
    const value = Number(this.hops());
    return Number.isInteger(value) && value >= 1 && value <= MAX_LINKS ? value : DEFAULT_LINKS;
  });
  protected readonly shownStart = computed(() => {
    const ref = this.startRef();
    return ref ? typedOf(ref) : '';
  });
  protected readonly canReadOlder = computed(() => this.reader.isAdmin() || this.reader.isAuditor());
  protected readonly organization = computed(() => this.reader.me()?.organization.name ?? 'your organization');
  protected readonly beyond = computed(() => {
    const page = this.page();
    if (!page || this.links() >= MAX_LINKS) return 0;
    return recordsBeyond(page, this.links());
  });
  protected readonly notFound = computed(() => this.failure()?.status === 404);
  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly answer = computed(() => {
    const start = this.shownStart();
    if (this.unavailable() === 'missing') return `No project ${this.projectKey()} that you can see`;
    if (this.unavailable() === 'failed') return 'baton could not load your projects';
    if (!this.startRef()) {
      const rows = this.results();
      if (this.resultsFailed() && !rows) return `The history of ${this.scopeName()} could not load`;
      if (!rows) {
        const key = this.projectKey();
        if (key && !this.projects.knownName(key)) return 'Loading this project’s history…';
        return `Loading the history of ${this.scopeName()}…`;
      }
      return resultsContext(rows, this.scopeName(), !this.projectKey());
    }
    if (this.loading() && !this.page()) return `Tracing ${start}…`;
    const refusal = asOfRefusal(this.failure(), this.time.moment(), start, this.clock.now(), this.zone);
    if (refusal) return refusal;
    if (this.notFound()) return `No record matches “${start}”`;
    if (this.denied()) return `You can trace only projects you can see. ${start} belongs to a project you cannot see.`;
    if (this.failure()) return 'The trace could not load';
    const page = this.page();
    return page ? traceAnswer(page, this.links()) : `Tracing ${start}…`;
  });
  protected readonly detailNode = computed<TraceNode | null>(() => {
    const ref = this.detail();
    const page = this.page();
    if (!ref || !page) return null;
    return [page.start, ...page.nodes].find((node) => node.ref === ref) ?? null;
  });
  protected readonly detailOpened = computed(() => {
    const ref = this.detail();
    return ref ? this.opened().get(ref) ?? null : null;
  });
  /** The walk as the tree draws it, to the links the reader follows. */
  protected readonly outline = computed<Entry | null>(() => {
    const page = this.page();
    return page ? buildOutline(page, this.way(), this.links()) : null;
  });
  protected readonly parts = computed(() => {
    const outline = this.outline();
    return outline ? outlineParts(outline) : [];
  });
  /** Every line of the tree by its key: what Enter on it opens, and what a "shown above" line points at. */
  private readonly entries = computed(() => {
    const entries = new Map<string, Entry>();
    const walk = (entry: Entry) => {
      entries.set(entry.key, entry);
      if (entry.kind === 'node') entry.children.forEach(walk);
    };
    const outline = this.outline();
    if (outline) walk(outline);
    return entries;
  });
  protected readonly rootKey = computed(() => this.outline()?.key ?? null);
  protected readonly entryOf = (key: string) => this.entries().get(key) ?? null;
  protected readonly keyOf = (ref: string) => [...this.entries().values()].find((entry) => entry.kind === 'node' && entry.node.ref === ref)?.key ?? null;
  protected readonly expanded = computed<ReadonlySet<string>>(() => {
    const collapsed = this.collapsed();
    return new Set([...this.entries().values()].filter((entry) => entry.kind === 'node' && entry.children.length && !collapsed.has(entry.key)).map((entry) => entry.key));
  });
  /** Sessions of other members that ended over 24 hours ago, which open only with a reason, under the tree. */
  protected readonly restricted = computed(() =>
    [...this.entries().values()].flatMap((entry) => (entry.kind === 'node' && entry.node.restricted ? [entry.node] : [])),
  );
  protected readonly wayWords = computed(() => (this.way() === 'up' ? 'back from' : this.way() === 'down' ? 'forward from' : 'both ways from'));
  protected readonly treeWords = computed(() => (this.way() === 'up' ? 'what made it' : this.way() === 'down' ? 'what uses it' : 'what it links to'));
  protected readonly chip = traceChip;
  protected readonly detailChip = computed(() => {
    const node = this.detailNode();
    return node ? traceChip(node) : null;
  });
  protected readonly trust = (node: TraceNode) => (node.unattributed ? null : trustChip(node.attribution?.trust));
  protected readonly typeWord = traceTypeWord;
  protected readonly refId = refId;
  protected readonly count = count;
  protected readonly followText = `Follow ${MAX_LINKS} links`;
  /** "3 more records lie more than 3 links away." */
  protected readonly beyondText = computed(() => {
    const amount = this.beyond();
    return `${count(amount, 'more record')} ${amount === 1 ? 'lies' : 'lie'} more than ${count(this.links(), 'link')} away.`;
  });

  constructor() {
    // History's home lists the place's results; it reloads when the place or the moment changes.
    effect(() => {
      this.projectKey();
      this.time.param();
      if (!this.readable()) return;
      untracked(() => void this.loadResults());
    });
    effect(() => {
      const ref = this.startRef();
      this.way();
      this.links();
      this.asOf();
      untracked(() => {
        this.typed.set(ref ? typedOf(ref) : '');
        if (ref && this.readable()) void this.walk(ref);
        else {
          this.page.set(null);
          this.failure.set(null);
        }
      });
    });
    inject(DestroyRef).onDestroy(() => this.generation++);
  }

  protected paramsFor(ref: string): Record<string, string | null> {
    return {from: ref, direction: this.way() === 'both' ? null : this.way(), hops: this.links() === DEFAULT_LINKS ? null : String(this.links()), detail: null, as_of: this.asOf()};
  }

  /**
   * A result recorded in a run's step says where (docs/design/run-view.md, How people reach it): "Recorded in step 5,
   * Extract findings with citations, of EU fee benchmarks’ run", with Open the run at step 5. A result of no step says nothing.
   */
  private async readRunLine(id: string, generation: number): Promise<void> {
    try {
      const result = await firstValueFrom(this.api.get('/v1/results/{resultId}', {path: {resultId: id}}));
      if (!result.run || !result.step || generation !== this.generation) return;
      const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: result.run}}));
      const step = run.steps.find((one) => one.id === result.step);
      if (!step || generation !== this.generation) return;
      this.runLine.set({recorded: `Recorded in step ${step.number}, ${step.name}, of ${possessive(run.goal.text)} run`, run: run.id, step: step.number});
    } catch {
      // The trace still shows the result; only the line to its run is left out.
    }
  }

  /** Walks one link further than the reader follows, so the page can say how many links lie beyond. */
  private async walk(ref: string): Promise<void> {
    const generation = ++this.generation;
    this.loading.set(true);
    this.failure.set(null);
    this.page.set(null);
    try {
      const page = await firstValueFrom(
        this.api.get('/v1/trace', {query: {node: ref, direction: this.way(), hops: Math.min(MAX_LINKS, this.links() + 1), limit: 200, as_of: this.asOf() ?? undefined}}),
      );
      if (generation !== this.generation) return;
      this.page.set(page);
      this.runLine.set(null);
      if (page.start.type === 'result' && ref.startsWith('result:')) void this.readRunLine(ref.slice('result:'.length), generation);
    } catch (error) {
      if (generation === this.generation) this.failure.set(toApiError(error));
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  protected async more(): Promise<void> {
    const page = this.page();
    const ref = this.startRef();
    if (!page?.next_cursor || !ref) return;
    this.loadingMore.set(true);
    try {
      const next = await firstValueFrom(
        this.api.get('/v1/trace', {query: {node: ref, direction: this.way(), hops: Math.min(MAX_LINKS, this.links() + 1), limit: 200, cursor: page.next_cursor, as_of: this.asOf() ?? undefined}}),
      );
      const known = new Set(page.nodes.map((node) => node.ref));
      this.page.set({
        start: page.start,
        nodes: [...page.nodes, ...next.nodes.filter((node) => !known.has(node.ref))],
        edges: [...page.edges, ...next.edges.filter((edge) => !page.edges.some((one) => one.id === edge.id))],
        next_cursor: next.next_cursor,
      });
    } catch (error) {
      this.failure.set(toApiError(error));
    } finally {
      this.loadingMore.set(false);
    }
  }

  private resultsTimer: ReturnType<typeof setTimeout> | null = null;

  /** The results of the place, newest first (GET /v1/results). */
  protected async loadResults(): Promise<void> {
    if (this.resultsTimer) clearTimeout(this.resultsTimer);
    // Never a read without the project the address names: it would answer for the whole organization.
    const scope = this.projects.scopeOf(this.projectKey());
    if (scope.kind !== 'all' && scope.kind !== 'project') return;
    const project = scope.kind === 'project' ? scope.project : null;
    try {
      const page = await firstValueFrom(this.api.get('/v1/results', {query: {project: project?.id, limit: 100, as_of: this.asOf() ?? undefined}}));
      this.results.set(resultRows(page.items as readonly Result[], this.clock.now()));
      this.resultsFailed.set(null);
    } catch (error) {
      this.resultsFailed.set(toApiError(error));
      this.resultsTimer = setTimeout(() => void this.loadResults(), 10_000);
    }
  }

  protected submit(event: Event, form: HTMLFormElement): void {
    event.preventDefault();
    const data = new FormData(form);
    const ref = traceRef(String(data.get('start') ?? ''));
    if (!ref) return;
    const direction = String(data.get('direction') ?? 'both');
    const hops = Number(data.get('hops') ?? DEFAULT_LINKS);
    void this.router.navigate(this.here(), {
      queryParams: {from: ref, direction: direction === 'both' ? null : direction, hops: hops === DEFAULT_LINKS ? null : String(hops), as_of: this.asOf()},
    });
  }

  protected followLinks(): void {
    void this.router.navigate([], {queryParams: {hops: String(MAX_LINKS)}, queryParamsHandling: 'merge'});
  }

  protected onExpanded(next: ReadonlySet<string>): void {
    const collapsed = new Set(this.collapsed());
    for (const entry of this.entries().values()) {
      if (entry.kind !== 'node' || !entry.children.length) continue;
      if (next.has(entry.key)) collapsed.delete(entry.key);
      else collapsed.add(entry.key);
    }
    this.collapsed.set(collapsed);
  }

  /** Enter on a line: a record opens its details; "shown above" moves to where the record first shows. */
  protected activate(key: string): void {
    const entry = this.entries().get(key);
    if (!entry || entry.kind === 'hidden') return;
    if (entry.kind === 'repeat') {
      this.tree()?.focusRow(entry.firstKey);
      return;
    }
    if (entry.node.restricted) {
      document.getElementById(`reason-${refId(entry.node.ref)}`)?.focus();
      return;
    }
    this.openDetails(entry.node);
  }

  protected openDetails(node: TraceNode): void {
    this.sheets.open('detail', node.ref);
  }

  protected closeDetails(): void {
    this.sheets.close('detail');
  }

  protected retry(): void {
    const ref = this.startRef();
    if (ref) void this.walk(ref);
  }

  // ------------------------------------------------------------ another member's older sessions (D51)

  protected ownerOf(node: TraceNode): string | null {
    const page = this.page();
    return page ? restrictedOwner(page, node.ref) : null;
  }

  protected reasonQuestion(node: TraceNode): string {
    const owner = this.ownerOf(node);
    return owner ? `Why do you open ${possessive(owner)} older session?` : 'Why do you open this older session?';
  }

  protected reasonNote(node: TraceNode): string {
    const owner = this.ownerOf(node);
    const recent = owner ? `${possessive(firstName(owner))} sessions from the last 24 hours open without a reason.` : 'Sessions from the last 24 hours open without a reason.';
    return `baton records this read and your reason in ${possessive(this.organization())} journal. ${recent}`;
  }

  protected visibleOnly(node: TraceNode): string {
    const owner = this.ownerOf(node);
    return owner
      ? `${possessive(owner)} sessions older than 24 hours are visible to admins and auditors only.`
      : 'Sessions of other members older than 24 hours are visible to admins and auditors only.';
  }

  /** The reason already given for this person on this visit, asked once per member per page visit. */
  protected knownReason(node: TraceNode): string | null {
    return this.reasons().get(this.ownerOf(node) ?? node.ref) ?? null;
  }

  protected draft(node: TraceNode): string {
    return this.reasonDrafts().get(node.ref) ?? '';
  }

  protected setDraft(node: TraceNode, value: string): void {
    this.reasonDrafts.set(new Map(this.reasonDrafts()).set(node.ref, value));
  }

  protected draftLeft(node: TraceNode): string {
    const length = this.draft(node).trim().length;
    return length < 10 ? `${10 - length} more ${10 - length === 1 ? 'character' : 'characters'}` : `${500 - length} left`;
  }

  protected reasonError(node: TraceNode): string | null {
    return this.reasonErrors().get(node.ref) ?? null;
  }

  protected async openSession(event: Event, node: TraceNode): Promise<void> {
    event.preventDefault();
    const owner = this.ownerOf(node) ?? node.ref;
    const reason = (this.knownReason(node) ?? this.draft(node)).trim();
    const errors = new Map(this.reasonErrors());
    if (reason.length < 10) {
      this.reasonErrors.set(errors.set(node.ref, 'Write at least 10 characters, so the journal says why.'));
      return;
    }
    errors.delete(node.ref);
    this.reasonErrors.set(errors);
    this.opening.set(node.ref);
    try {
      const session = await firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: refId(node.ref)}, headers: {'X-Baton-Access-Reason': reason}}));
      this.reasons.set(new Map(this.reasons()).set(owner, reason));
      this.opened.set(new Map(this.opened()).set(node.ref, {ref: node.ref, session}));
      const whose = this.ownerOf(node) ? `${possessive(this.ownerOf(node)!)} session` : 'the session';
      this.toasts.show(`Opened. Your read of ${whose} is in ${possessive(this.organization())} journal, with your reason.`);
      this.openDetails(node);
    } catch (error) {
      const failure = toApiError(error);
      const message =
        failure.status === 422
          ? 'Write at least 10 characters, so the journal says why.'
          : failure.status === 404 || failure.status === 403
            ? this.visibleOnly(node)
            : failure.unreachable
              ? 'baton did not answer, so the session did not open. Try again in a moment.'
              : 'baton could not open the session. Try again in a moment.';
      this.reasonErrors.set(new Map(this.reasonErrors()).set(node.ref, message));
    } finally {
      this.opening.set(null);
    }
  }

  protected sessionTitle(session: Session): string {
    return agentOnDevice(session.agent, session.device);
  }
}
