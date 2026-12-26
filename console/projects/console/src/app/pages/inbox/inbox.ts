import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  CopyDetails,
  Banner,
  Clock,
  Icon,
  InboxItemRow,
  READER_TIME_ZONE,
  Rows,
  Sheet,
  Skeleton,
  StateChip,
  Time,
  Toasts,
  chipFor,
  inboxKind,
  type Handoff,
  type InboxItem,
  type Request,
  type Trail,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {InboxCount} from '../../core/inbox-count';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {Shortcuts} from '../../shell/shortcuts';
import {PageHead} from '../../ui/page-head';
import {InboxDetail, type InboxSelection, planSubject} from './inbox-detail';
import {type InboxRowView, type RowFacts, askedToTake, decisionTitle, handoffTitle, inboxAnswer, isWaiting, lessonsLine, lockTitle, sortRows, waitTitle} from './inbox-model';

const RETRY_MS = 10_000;

type Tab = 'to-you' | 'sent' | 'done';

/** A record the reader sent that still waits on someone, for the Sent by you tab. */
interface SentRow {
  readonly id: string;
  readonly kind: 'handoff' | 'request';
  readonly label: string;
  readonly to: string;
  readonly summary: string;
  readonly due: string;
  readonly dueWord: 'due' | 'expires';
  readonly state: string;
}

/**
 * The inbox (console.md): what waits for the reader and what they do about it. Tabs To you, Done and Sent by you;
 * one list card per kind of item, the ask first; the item opens in the side sheet beside the list (over it on
 * narrower screens); j and k move through it.
 */
@Component({
  selector: 'bt-inbox-page',
  imports: [CopyDetails, Banner, Icon, InboxDetail, InboxItemRow, PageHead, RouterLink, Rows, Sheet, Skeleton, StateChip, Time],
  templateUrl: './inbox.html',
  styleUrl: './inbox.css',
  // The rows are plain links (keyboard and middle-click work as links); a plain click opens the item in place.
  host: {'(click)': 'onListClick($event)'},
})
export class InboxPage {
  /** Route parameter: the open item (inb_…), or a sent handoff (hof_…) or request (req_…). */
  readonly id = input<string | undefined>(undefined);
  /** Query parameter: sent or done. */
  readonly tab = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly reader = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly router = inject(Router);
  private readonly count = inject(InboxCount);
  private readonly toasts = inject(Toasts);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  /** Set after the last answer (D167): the list takes focus once it has loaded again. */
  private focusList = false;
  protected readonly detail = viewChild(InboxDetail);

  protected readonly items = signal<readonly InboxItem[] | null>(null);
  protected readonly done = signal<readonly InboxItem[] | null>(null);
  protected readonly facts = signal<ReadonlyMap<string, RowFacts>>(new Map());
  protected readonly sent = signal<readonly SentRow[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  /** Every item seen on this page, so an item answered here stays open while it moves to Done. */
  private readonly known = signal<ReadonlyMap<string, InboxItem>>(new Map());
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  /** What the reader answered on this page, so moving on never reopens it before the list reads it as done. */
  private readonly answeredHere = new Set<string>();

  protected readonly current = computed<Tab>(() => (this.tab() === 'sent' ? 'sent' : this.tab() === 'done' ? 'done' : 'to-you'));
  protected readonly rows = computed<InboxRowView[]>(() =>
    (this.items() ?? []).map((item) => {
      const facts = this.facts().get(item.id) ?? fallbackFacts(item);
      // The row's title from its record (console.md, Inbox); the server's summary only where the record adds nothing.
      return {item: {...item, summary: facts.title ?? askedToTake(item.summary, facts.who)}, waiting: isWaiting(item), facts};
    }),
  );
  protected readonly sorted = computed(() => sortRows(this.rows()));
  /** The server orders the inbox by who waits now, then what ends first, once its items carry those times (D196). */
  protected readonly serverOrder = computed(() => this.rows().some((row) => row.item.waiting_since || row.item.ends_at));
  protected readonly trail: Trail = [{label: 'You', icon: 'user'}];
  protected readonly answer = computed(() => {
    if (this.failure() && !this.items()) return 'Your inbox could not load';
    if (!this.items()) return 'Loading your inbox…';
    return inboxAnswer(this.sorted().waiting, this.clock.now(), this.zone);
  });
  protected readonly selection = computed<InboxSelection | null>(() => {
    const id = this.id();
    if (!id) return null;
    if (id.startsWith('hof_')) return {kind: 'sent-handoff', id};
    if (id.startsWith('req_')) return {kind: 'sent-request', id};
    const item = this.known().get(id);
    return item ? {kind: 'item', item} : null;
  });
  protected readonly missing = computed(() => !!this.id() && !!this.items() && !this.selection() && this.done() !== null);
  /** The ids of the current tab's list, in order, for j and k. */
  private readonly order = computed<string[]>(() => {
    switch (this.current()) {
      case 'sent':
        return (this.sent() ?? []).map((row) => row.id);
      case 'done':
        return (this.done() ?? []).map((item) => item.id);
      default:
        return [...this.sorted().waiting, ...this.sorted().information].map((row) => row.item.id);
    }
  });
  protected readonly chip = (kind: string, state: string) => chipFor(kind, state);
  /** The sheet's title: the open item's one heading once it has loaded, else the kind as its row names it. */
  protected readonly sheetTitle = computed(() => {
    const selection = this.selection();
    if (!selection) return 'Inbox item';
    const title = this.detail()?.title();
    if (title) return title;
    if (selection.kind === 'sent-handoff') return 'Handoff you sent';
    if (selection.kind === 'sent-request') return 'Request you sent';
    const facts = this.facts().get(selection.item.id);
    return facts?.label ?? inboxKind(selection.item.kind, selection.item.ref).label;
  });

  constructor() {
    const destroy = inject(DestroyRef);
    void this.load();
    const live = inject(LiveStream)
      .on('inbox.', 'handoff.', 'request.', 'decision.', 'result.', 'approval.')
      .pipe(debounceTime(300))
      .subscribe(() => void this.load());
    const removeKeys = inject(Shortcuts).usePageKeys({j: () => this.step(1), k: () => this.step(-1)});
    effect(() => {
      // A link to an item that is no longer open (done) looks in Done.
      const id = this.id();
      const loaded = this.items();
      untracked(() => {
        if (id?.startsWith('inb_') && loaded && !this.known().has(id) && !this.done()) void this.loadDone();
      });
    });
    effect(() => {
      // Sent and Done load when the reader opens them.
      const tab = this.current();
      untracked(() => {
        if (tab === 'sent' && !this.sent()) void this.loadSent();
        if (tab === 'done' && !this.done()) void this.loadDone();
      });
    });
    destroy.onDestroy(() => {
      live.unsubscribe();
      removeKeys();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected async load(): Promise<void> {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    try {
      const page = await firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, limit: 200}}));
      // The rows show once with who and when, already in their order, so nothing moves after they appear.
      await this.readFacts(page.items);
      this.items.set(page.items);
      this.remember(page.items);
      if (this.focusList) {
        this.focusList = false;
        afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('.inbox-lists a.row-link, #inbox-empty')?.focus(), {injector: this.injector});
      }
      this.failure.set(null);
      void this.count.refresh();
      if (this.sent()) void this.loadSent();
      if (this.done()) void this.loadDone();
    } catch (error) {
      this.failure.set(toApiError(error));
      this.retryTimer = setTimeout(() => void this.load(), RETRY_MS);
    }
  }

  /** Who and when, from the record behind each item, for its row and the answer. */
  private async readFacts(items: readonly InboxItem[]): Promise<void> {
    const found = new Map(this.facts());
    await Promise.all(
      items.map(async (item) => {
        try {
          const facts = await this.factsOf(item);
          // An ask past its due time stays open (D123): it says so, rather than due at a time that has passed.
          const late = facts.dueWord === 'due' && !!facts.due && new Date(facts.due).getTime() < this.clock.now().getTime();
          found.set(item.id, late ? {...facts, dueWord: 'overdue since'} : facts);
        } catch {
          found.set(item.id, fallbackFacts(item));
        }
      }),
    );
    this.facts.set(found);
  }

  private async factsOf(item: InboxItem): Promise<RowFacts> {
    switch (item.kind) {
      case 'handoff': {
        const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId: item.ref}}));
        // Its work by title; with none, its parts by their claim labels (AC-466).
        const items = await Promise.all((handoff.items ?? []).map((id) => firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: id}})).then((found) => found.title, () => null)));
        const sender = handoff.sender.member?.display_name ?? null;
        const titles = items.filter((title): title is string => !!title);
        return {who: sender, due: handoff.expires_at.at, dueWord: 'expires', label: 'Handoff', noun: 'handoff', title: handoffTitle(sender, titles, handoff.claims ?? [])};
      }
      case 'request':
        return this.requestFacts(item.ref);
      case 'decision': {
        const decision = await firstValueFrom(this.api.get('/v1/decisions/{decisionId}', {path: {decisionId: item.ref}}));
        // When it is due comes with the item (ends_at, D196), shown once on the row's line.
        return {who: decision.question.author?.display_name ?? null, due: item.ends_at ?? null, dueWord: 'due', label: 'Decision', noun: 'decision', title: decisionTitle(decision.question.text)};
      }
      case 'approval': {
        // A run step's approval names its step (ref step:<stp_>): the run's owner asks it (approveStep, D115).
        if (item.ref.startsWith('step:')) {
          const run = await firstValueFrom(this.api.get('/v1/runs', {query: {step: item.ref.slice('step:'.length), limit: 1}})).then((page) => page.items[0] ?? null);
          return {who: run?.owner.display_name ?? null, due: item.ends_at ?? null, dueWord: 'due', label: 'Approval of a step', noun: 'step approval'};
        }
        // An approval of anything but a step or a result, such as a plan's version, names the request it answers.
        if (item.ref.startsWith('req_')) return this.requestFacts(item.ref);
        const result = await firstValueFrom(this.api.get('/v1/results/{resultId}', {path: {resultId: item.ref}}));
        return {who: result.attribution?.member?.display_name ?? null, due: item.ends_at ?? null, dueWord: 'due', label: 'Approval', noun: 'approval'};
      }
      case 'lock_expiring': {
        // The reader's lock on a work item ends (R24.2): the item by its title, and when the lock ends.
        const work = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: item.ref}}));
        return {who: null, due: item.ends_at ?? null, dueWord: 'expires', label: 'Lock ends soon', noun: 'lock', title: lockTitle(work.title, item.ends_at, this.clock.now(), this.zone)};
      }
      case 'notice': {
        // Lessons a project's agents wait to have confirmed (D69): who wrote them, from the lessons that wait.
        if (!item.ref.startsWith('lessons') || !item.project) return fallbackFacts(item);
        const project = item.project.id;
        const [written, imported] = await Promise.all([
          firstValueFrom(this.api.get('/v1/lessons', {query: {project, shared: false, limit: 50}})).then((page) => page.items),
          firstValueFrom(this.api.get('/v1/lessons', {query: {project, shared: false, recorded_trust: 'imported', limit: 1}})).then((page) => page.items),
        ]);
        return {who: null, due: null, dueWord: 'due', label: 'Lessons to confirm', noun: 'lessons to confirm', line: lessonsLine(written, imported, this.reader.me()?.member.id ?? null)};
      }
      default:
        return fallbackFacts(item);
    }
  }

  /** A request's row: who asks, by when, and what kind of request it is; a waiting claim by its holder's words. */
  private async requestFacts(requestId: string): Promise<RowFacts> {
    const request = await firstValueFrom(this.api.get('/v1/requests/{requestId}', {path: {requestId}}));
    const noun = request.kind === 'handoff' ? 'request' : request.kind === 'take' ? 'request to take work' : planSubject(request.subject) ? 'plan approval request' : request.kind === 'review' ? 'review request' : request.kind === 'approval' ? 'approval request' : 'question';
    const label = request.kind === 'handoff' ? 'Handoff request' : request.kind === 'take' ? 'Request to take' : planSubject(request.subject) ? 'Plan approval' : request.kind === 'review' ? 'Review request' : request.kind === 'approval' ? 'Approval request' : 'Question';
    // Someone waits for a claim of the reader's: "Ben waits for 3 Fees by country", as Needs you says it.
    const claimId = request.kind === 'handoff' && request.subject?.startsWith('claim:') ? request.subject.slice('claim:'.length) : null;
    const claim = claimId ? await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId}})).catch(() => null) : null;
    const title = claim?.resource ? waitTitle(request.from.member?.display_name ?? null, claim) : null;
    return {who: request.from.member?.display_name ?? null, due: request.due_at, dueWord: 'due', label, noun, title};
  }

  private async loadSent(): Promise<void> {
    try {
      const [handoffs, requests] = await Promise.all([
        firstValueFrom(this.api.get('/v1/handoffs', {query: {direction: 'sent', pending: true, limit: 100}})).then((page) => page.items),
        firstValueFrom(this.api.get('/v1/requests', {query: {direction: 'sent', state: 'open', limit: 100}})).then((page) => page.items),
      ]);
      const rows: SentRow[] = [...handoffs.map(sentHandoff), ...requests.map(sentRequest)].sort((a, b) => a.due.localeCompare(b.due) || a.id.localeCompare(b.id));
      this.sent.set(rows);
    } catch {
      this.sent.set([]);
    }
  }

  private async loadDone(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/inbox', {query: {done: true, limit: 100}}));
      // Done holds only what is marked done, whatever else the server's filter lets through.
      this.remember(page.items);
      this.done.set([...page.items.filter((item) => !!item.done_at)].sort((a, b) => (b.done_at ?? b.created_at).localeCompare(a.done_at ?? a.created_at)));
    } catch {
      this.done.set([]);
    }
  }

  private remember(items: readonly InboxItem[]): void {
    const next = new Map(this.known());
    for (const item of items) next.set(item.id, item);
    this.known.set(next);
  }

  /** The project of an item by its name, as the place block names it. */
  protected projectName(item: InboxItem): string | null {
    return item.project ? this.projects.knownName(item.project.key) : null;
  }

  protected href(id: string): string {
    const tab = this.current();
    return `/inbox/${encodeURIComponent(id)}${tab === 'to-you' ? '' : `?tab=${tab}`}`;
  }

  /** Opens list links in place; a modified click still opens a new tab. */
  protected onListClick(event: MouseEvent): void {
    const link = (event.target as Element).closest<HTMLAnchorElement>('a[href^="/inbox/"]');
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    void this.router.navigateByUrl(link.getAttribute('href')!).then(() => this.opened());
  }

  /** Closed by the reader: the list where it was, focus on the item's row, or the next one when it left the list. */
  protected close(): void {
    const tab = this.current();
    const closed = this.id();
    const order = this.order();
    void this.router.navigate(['/inbox'], {queryParams: tab === 'to-you' ? {} : {tab}}).then(() => {
      const at = closed ? order.indexOf(closed) : -1;
      const nearest = at < 0 ? [] : [...order.slice(at), ...order.slice(0, at).reverse()];
      afterNextRender(() => this.rowOf(nearest)?.focus(), {injector: this.injector});
    });
  }

  /** The sheet shows the item: its heading takes focus, and its row stays in view as the list narrows beside it. */
  private opened(): void {
    queueMicrotask(() => this.detail()?.focusHeading());
    const id = this.id();
    if (id) afterNextRender(() => this.rowOf([id])?.scrollIntoView({block: 'nearest'}), {injector: this.injector});
  }

  /** The first row of the list among these items. */
  private rowOf(ids: readonly string[]): HTMLAnchorElement | null {
    for (const id of ids) {
      const row = this.host.nativeElement.querySelector<HTMLAnchorElement>(`.inbox-lists a.row-link[href="${CSS.escape(this.href(id))}"]`);
      if (row) return row;
    }
    return null;
  }

  /** j and k: the next or previous item of the list. */
  private step(by: 1 | -1): void {
    const order = this.order();
    if (!order.length) return;
    const index = order.indexOf(this.id() ?? '');
    const next = order[index < 0 ? (by > 0 ? 0 : order.length - 1) : Math.min(order.length - 1, Math.max(0, index + by))];
    void this.router.navigateByUrl(this.href(next)).then(() => this.opened());
  }

  protected onChanged(): void {
    void this.load();
  }

  /**
   * After an answer to something that waited (D167): the sheet opens the next item of Waiting for you, its heading
   * focused so it is announced; after the last one the sheet closes, focus goes back to the list, and the toast adds
   * that nothing else waits.
   */
  protected async onAnswered(toast: string): Promise<void> {
    const answered = this.id();
    if (answered) this.answeredHere.add(answered);
    const waiting = this.sorted().waiting.map((row) => row.item.id);
    const at = waiting.indexOf(answered ?? '');
    // The next one down the list, else one above it; never one answered here already while the list catches up.
    const next = [...waiting.slice(at + 1), ...waiting.slice(0, Math.max(at, 0))].find((id) => !this.answeredHere.has(id));
    if (next) {
      this.toasts.show(toast);
      await this.router.navigateByUrl(this.href(next));
      this.opened();
      void this.load();
      return;
    }
    this.toasts.show(`${toast} Nothing else waits for you.`);
    await this.router.navigate(['/inbox']);
    this.focusList = true;
    void this.load();
  }

}

function fallbackFacts(item: InboxItem): RowFacts {
  return {who: null, due: null, dueWord: 'due', label: inboxKind(item.kind, item.ref).label, noun: item.kind.replace(/_/g, ' ')};
}

function sentHandoff(handoff: Handoff): SentRow {
  const to = handoff.receiver.member?.display_name ?? (handoff.receiver.team ? `the ${handoff.receiver.team.name} team` : 'someone');
  return {
    id: handoff.id,
    kind: 'handoff',
    label: `Handoff to ${to}`,
    to,
    summary: `${handoff.claims.length} ${handoff.claims.length === 1 ? 'claim' : 'claims'}${handoff.items.length ? `, ${handoff.items.join(', ')}` : ''}`,
    due: handoff.expires_at.at,
    dueWord: 'expires',
    state: handoff.state,
  };
}

function sentRequest(request: Request): SentRow {
  const to = request.to.member?.display_name ?? request.to.team?.name ?? 'someone';
  return {id: request.id, kind: 'request', label: `Request to ${to}`, to, summary: request.text.text, due: request.due_at, dueWord: 'due', state: request.state};
}
