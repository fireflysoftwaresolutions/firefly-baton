import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {Subscription, debounceTime, firstValueFrom} from 'rxjs';
import {
  AttributionLine,
  Banner,
  ClaimBar,
  Clock,
  Empty,
  FileTree,
  Icon,
  LiveAnnouncer,
  READER_TIME_ZONE,
  SHEET_BESIDE_QUERY,
  Sheet,
  StateChip,
  Time,
  absoluteTime,
  claimPattern,
  claimStyle,
  count,
  ordinal,
  type Claim,
  type ClaimsMapNode,
  type Handoff,
  type Policy,
  type SourceBinding,
  firstName,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {asOfRefusal} from '../../claims/as-of-words';
import {ClaimDetail} from '../../claims/claim-detail';
import {ClaimSheet} from '../../claims/claim-sheet';
import {PageHead} from '../../ui/page-head';
import {TimeControlButton} from '../../ui/time-control';
import {
  type BuiltTree,
  type MapEntry,
  type RowInfo,
  type ShowFilter,
  type SortKey,
  buildTree,
  claimCount,
  describeRow,
  entriesOf,
  expandable,
  inSource,
  mapAnswer,
  missingClaims,
  openForClaims,
  policyNote,
  sortClaims,
} from './claims-map-model';

const RETRY_MS = 10_000;
const SLOW_MS = 10_000;
const DEPTH = 3;

/**
 * The claims map (console.md): who holds what in a repository and who waits for it. The tree of claimed and
 * recently touched paths with their batons, Find a path, Show, the claims table, and the claim's panel beside the
 * tree (a sheet on narrow screens), with Release, Ask for a handoff and Break a claim.
 */
@Component({
  selector: 'bt-claims-map-page',
  imports: [AttributionLine, Banner, ClaimBar, ClaimDetail, ClaimSheet, Empty, FileTree, Icon, PageHead, Sheet, StateChip, Time, TimeControlButton],
  templateUrl: './claims-map.html',
  styleUrl: './claims-map.css',
  host: {'(keydown.f6)': 'switchPane($event)'},
})
export class ClaimsMapPage {
  /** Route parameters and query parameters (router input binding). */
  readonly owner = input.required<string>();
  readonly repo = input.required<string>();
  readonly source = input<string | undefined>(undefined);
  readonly find = input<string | undefined>(undefined);
  readonly show = input<string | undefined>(undefined);
  readonly view = input<string | undefined>(undefined);
  readonly node = input<string | undefined>(undefined);
  readonly claim = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly reader = inject(ConsoleSession);
  private readonly live = inject(LiveStream);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly router = inject(Router);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);
  protected readonly time = inject(TimeControl);
  /** The past moment the URL names (`as_of`), sent with every read of the map. */
  private readonly asOf = computed(() => {
    const asOf = this.time.asOf();
    return !asOf ? undefined : asOf.kind === 'time' ? asOf.at.toISOString() : String(asOf.position);
  });
  /** A refusal of the past moment, said instead of the generic failure. */
  protected readonly refusal = computed(() => asOfRefusal(this.failure(), this.time.moment(), 'the claims map', this.clock.now(), this.zone));
  private readonly tree = viewChild(FileTree);
  private readonly paneDetail = viewChild<ClaimDetail>('paneDetail');
  private readonly paneHeading = viewChild<ElementRef<HTMLElement>>('paneHeading');

  protected readonly key = computed(() => `${this.owner()}/${this.repo()}`);
  protected readonly project = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly projectName = computed(() => this.project()?.name ?? this.key());
  protected readonly bindings = signal<readonly SourceBinding[]>([]);
  protected readonly mapNodes = signal<ReadonlyMap<string, ClaimsMapNode>>(new Map());
  protected readonly claims = signal<ReadonlyMap<string, Claim>>(new Map());
  protected readonly handoffs = signal<ReadonlyMap<string, Handoff>>(new Map());
  protected readonly policy = signal<Policy | null>(null);
  protected readonly loading = signal(true);
  protected readonly slow = signal(false);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly expanded = signal<ReadonlySet<string>>(new Set());
  protected readonly findText = signal('');
  protected readonly sortKey = signal<SortKey>('path');
  protected readonly sortDirection = signal<'ascending' | 'descending'>('ascending');
  protected readonly wide = signal(matchMedia(SHEET_BESIDE_QUERY).matches);
  private loadedOnce = false;
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private findTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly unders = new Set<string>();

  protected readonly showFilter = computed<ShowFilter>(() => (this.show() === 'claimed' || this.show() === 'waiting' ? this.show() as ShowFilter : 'all'));
  protected readonly asTable = computed(() => this.view() === 'table');
  protected readonly binding = computed(() => this.bindings().find((one) => one.source.id === this.source()) ?? this.bindings()[0] ?? null);
  protected readonly sourceUrl = computed(() => this.binding()?.source.display_url ?? '');
  protected readonly allClaims = computed(() => [...this.claims().values()]);
  protected readonly sourceClaims = computed(() => {
    const binding = this.binding();
    return inSource(this.allClaims(), binding ? binding.source : null).filter((claim) => claim.state === 'granted' || claim.state === 'waiting');
  });
  protected readonly entries = computed(() => entriesOf([...this.mapNodes().values()], this.claims()));
  /** The map's root: the repository root of the source. */
  protected readonly root = computed(() => '');
  protected readonly built = computed<BuiltTree>(() =>
    buildTree(this.entries(), this.root(), this.showFilter(), this.findText(), (row) => describeRow(row, this.clock.now(), this.zone, this.expanded().has(row.entry.path))),
  );
  protected readonly treeExpanded = computed<ReadonlySet<string>>(() => new Set([...this.expanded(), ...this.built().openForMatches]));
  protected readonly archived = computed(() => this.project()?.status === 'archived');
  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly empty = computed(() => !this.loading() && !this.failure() && this.mapNodes().size === 0);
  /** Other sources that have claims while this one has none: "No claims in …-docs. 3 claims in …". */
  protected readonly elsewhere = computed(() => {
    if (this.sourceClaims().some((claim) => claim.state === 'granted') || this.bindings().length < 2) return null;
    for (const binding of this.bindings()) {
      if (binding.source.id === this.binding()?.source.id) continue;
      const there = claimCount(inSource(this.allClaims(), binding.source));
      if (there) return {binding, count: there};
    }
    return null;
  });
  protected readonly answer = computed(() => {
    if (this.loading() && !this.loadedOnce) return 'Loading the claims map…';
    if (this.denied()) return `${this.projectName()} is visible to its team only`;
    const refusal = this.refusal();
    if (refusal) return refusal;
    if (this.failure() && !this.loadedOnce) return 'The claims map could not load';
    const elsewhere = this.elsewhere();
    if (elsewhere) return `No claims in ${this.sourceUrl()}; ${count(elsewhere.count, 'claim')} in ${elsewhere.binding.source.display_url}`;
    if (this.empty()) return `Nothing is claimed or edited in ${this.projectName()} lately`;
    const answer = mapAnswer(this.sourceClaims(), this.projectName());
    const past = this.time.moment();
    return past ? `At ${past}: ${answer}` : answer;
  });
  protected readonly rowOf = (id: string): RowInfo | undefined => this.built().rows.get(id);
  protected readonly selectedEntry = computed<MapEntry | null>(() => {
    const node = this.node();
    return node ? this.entries().get(node) ?? null : null;
  });
  protected readonly tableClaims = computed(() => sortClaims(this.sourceClaims(), this.sortKey(), this.sortDirection()));
  protected readonly policyNoteOf = (path: string) => {
    const document = this.policy()?.effective;
    return document ? policyNote(path, document.exempt_paths, document.shared_paths) : null;
  };
  protected readonly holdersOf = (row: RowInfo, claim: Claim) => (claim.mode === 'shared' ? row.holders.get(claim.resource_key) : undefined);
  protected readonly labelOf = (row: RowInfo, claim: Claim) => row.labels.get(claim.id);
  /** "Ben, Lea": who holds a shared claim on the row, so the bar names them instead of counting twice. */
  protected readonly holderNamesOf = (row: RowInfo, claim: Claim) =>
    claim.mode === 'shared' ? row.entry.claims.filter((one) => one.resource_key === claim.resource_key).map((one) => firstName(one.holder.member?.display_name ?? 'someone')) : undefined;
  protected readonly claimPattern = claimPattern;
  protected readonly count = count;
  protected readonly ordinal = ordinal;
  protected readonly claimStyle = claimStyle;
  protected readonly touchedText = (at: string) => `touched ${absoluteTime(new Date(at), this.clock.now(), this.zone)}`;
  protected readonly belowText = (amount: number) => `${count(amount, 'claim')} below`;

  constructor() {
    const destroy = inject(DestroyRef);
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
    effect(() => {
      // The URL's Find a path fills the field; typing updates the URL in turn.
      const find = this.find() ?? '';
      untracked(() => {
        if (find !== this.findText()) this.findText.set(find);
      });
    });
    effect(() => {
      const project = this.project();
      this.source();
      this.asOf();
      if (!project) return;
      untracked(() => void this.load());
    });
    const media = matchMedia(SHEET_BESIDE_QUERY);
    const onMedia = () => this.wide.set(media.matches);
    media.addEventListener('change', onMedia);
    const subscriptions: Subscription[] = [
      this.live
        .on('claim.', 'handoff.')
        .pipe(debounceTime(300))
        .subscribe(() => void this.load(true)),
      this.live.reloads.subscribe(() => void this.load(true).then(() => this.live.caughtUp())),
    ];
    destroy.onDestroy(() => {
      media.removeEventListener('change', onMedia);
      subscriptions.forEach((subscription) => subscription.unsubscribe());
      if (this.retryTimer) clearTimeout(this.retryTimer);
      if (this.findTimer) clearTimeout(this.findTimer);
    });
  }

  private async load(live = false): Promise<void> {
    const project = this.project();
    if (!project) return;
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!live) {
      this.loading.set(true);
      this.slow.set(false);
    }
    const slowTimer = setTimeout(() => this.slow.set(true), SLOW_MS);
    const before = this.claims();
    try {
      const [bindings, claimPage, policy] = await Promise.all([
        firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId: project.id}})),
        firstValueFrom(this.api.get('/v1/claims', {query: {project: project.id, live: true, limit: 500, as_of: this.asOf()}})),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: project.id}})).catch(() => null),
      ]);
      if (generation !== this.generation) return;
      this.bindings.set(bindings);
      this.policy.set(policy);
      const binding = bindings.find((one) => one.source.id === this.source()) ?? bindings[0];
      const unders = live ? ['', ...this.unders] : [''];
      if (!live) this.unders.clear();
      const maps = await Promise.all(
        unders.map((under) =>
          firstValueFrom(
            this.api.get('/v1/projects/{projectId}/claims-map', {
              path: {projectId: project.id},
              query: {source: binding?.source.id, under: under || undefined, depth: under ? 2 : DEPTH, as_of: this.asOf()},
            }),
          ),
        ),
      );
      if (generation !== this.generation) return;
      const nodes = new Map<string, ClaimsMapNode>();
      for (const map of maps) for (const node of map.nodes) nodes.set(node.path, node);
      const claims = new Map(claimPage.items.map((claim) => [claim.id, claim]));
      for (const id of missingClaims([...nodes.values()], claims)) {
        try {
          claims.set(id, await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId: id}})));
        } catch {
          // A claim that ended between the two reads leaves the map at the next read.
        }
      }
      await this.loadHandoffs([...claims.values()], generation);
      if (generation !== this.generation) return;
      this.mapNodes.set(nodes);
      this.claims.set(claims);
      this.failure.set(null);
      if (!this.loadedOnce) this.expanded.set(openForClaims(entriesOf([...nodes.values()], claims)));
      this.loadedOnce = true;
      if (live) this.announceChanges(before, claims);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404 && failure.status !== 422) this.retryTimer = setTimeout(() => void this.load(), RETRY_MS);
    } finally {
      clearTimeout(slowTimer);
      if (generation === this.generation) {
        this.loading.set(false);
        this.slow.set(false);
      }
    }
  }

  /** The handoffs that carry or parked claims of the map, for "in a handoff to Lea Park until 02:00". */
  private async loadHandoffs(claims: readonly Claim[], generation: number): Promise<void> {
    const ids = [...new Set(claims.flatMap((claim) => [claim.carried_by, claim.parked_from_handoff]).filter((id): id is string => !!id))].sort();
    const found = new Map<string, Handoff>();
    await Promise.all(
      ids.map(async (id) => {
        try {
          found.set(id, await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId: id}})));
        } catch {
          // The reader may not see the handoff; the claim then shows without it.
        }
      }),
    );
    if (generation === this.generation) this.handoffs.set(found);
  }

  private announceChanges(before: ReadonlyMap<string, Claim>, after: ReadonlyMap<string, Claim>): void {
    const key = (claim: Claim) => `${claim.state}|${claim.queue_length}|${claim.lease_end?.at ?? ''}|${claim.holder.member?.id ?? ''}`;
    let changed = 0;
    for (const [id, claim] of after) if (before.get(id) === undefined || key(before.get(id)!) !== key(claim)) changed++;
    for (const id of before.keys()) if (!after.has(id)) changed++;
    if (changed) this.announcer.summarize(`Claims map updated: ${count(changed, 'claim')} changed.`);
    this.paneDetail()?.refresh();
  }

  protected async loadChildren(path: string): Promise<void> {
    const project = this.project();
    if (!project) return;
    this.unders.add(path);
    try {
      const map = await firstValueFrom(
        this.api.get('/v1/projects/{projectId}/claims-map', {path: {projectId: project.id}, query: {source: this.binding()?.source.id, under: path, depth: 2, as_of: this.asOf()}}),
      );
      const nodes = new Map(this.mapNodes());
      for (const node of map.nodes) nodes.set(node.path, node);
      this.mapNodes.set(nodes);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected retry(): void {
    void this.load();
  }

  protected setParam(param: string, value: string | null, replaceUrl = false): void {
    void this.router.navigate([], {queryParams: {[param]: value}, queryParamsHandling: 'merge', replaceUrl});
  }

  /** Switches between the tree and the claims table; the selection belongs to the view it was made in. */
  protected setView(view: 'table' | null): void {
    void this.router.navigate([], {queryParams: {view, node: null, claim: null}, queryParamsHandling: 'merge'});
  }

  protected onFind(value: string): void {
    this.findText.set(value);
    if (this.findTimer) clearTimeout(this.findTimer);
    this.findTimer = setTimeout(() => this.setParam('find', value.trim() || null, true), 250);
  }

  /** Enter in Find a path selects the first match. */
  protected selectFirstMatch(event: Event): void {
    event.preventDefault();
    const first = this.built().matchOrder[0];
    if (first) this.activate(first);
  }

  protected expandAll(): void {
    this.expanded.set(new Set([...this.expanded(), ...expandable(this.entries())]));
  }

  protected onExpanded(next: ReadonlySet<string>): void {
    // While a filter opens branches, closing one of them closes it for the reader too.
    this.expanded.set(new Set(next));
  }

  /** Enter or a click on a node: one claim opens the claim; several open the node's list; none, the node. */
  protected activate(path: string): void {
    const entry = this.entries().get(path);
    const only = entry?.claims.length === 1 ? entry.claims[0] : null;
    void this.router.navigate([], {queryParams: {node: path, claim: only ? only.id : null}, queryParamsHandling: 'merge'});
  }

  protected selectClaim(claim: Claim): void {
    this.setParam('claim', claim.id);
  }

  protected closeClaim(): void {
    void this.router.navigate([], {queryParams: {claim: null}, queryParamsHandling: 'merge'});
  }

  protected closeNode(): void {
    void this.router.navigate([], {queryParams: {node: null, claim: null}, queryParamsHandling: 'merge'});
  }

  protected onChanged(): void {
    void this.load(true).then(() => {
      const node = this.node();
      if (node) afterNextRender(() => this.tree()?.focusRow(node), {injector: this.injector});
    });
  }

  /** F6 moves focus between the tree and the pane beside it. */
  protected switchPane(event: Event): void {
    if (!this.wide() || this.asTable()) return;
    event.preventDefault();
    const inTree = (document.activeElement as HTMLElement | null)?.closest('bt-file-tree');
    if (inTree) {
      if (!this.paneDetail()?.focusHeading()) this.paneHeading()?.nativeElement.focus();
    } else {
      this.tree()?.focusCurrent();
    }
  }

  protected readonly columns: readonly (readonly [SortKey, string])[] = [
    ['path', 'Path'],
    ['mode', 'Mode'],
    ['holder', 'Holder'],
    ['until', 'Until'],
    ['waiting', 'Waiting'],
  ];

  /** The phone's "Sort by" select: the header buttons are gone there. */
  protected sortByKey(key: SortKey): void {
    this.sortKey.set(key);
    this.sortDirection.set('ascending');
  }

  protected sortBy(key: SortKey): void {
    if (this.sortKey() === key) this.sortDirection.set(this.sortDirection() === 'ascending' ? 'descending' : 'ascending');
    else {
      this.sortKey.set(key);
      this.sortDirection.set('ascending');
    }
  }

  protected ariaSort(key: SortKey): 'ascending' | 'descending' | 'none' {
    return this.sortKey() === key ? this.sortDirection() : 'none';
  }

  protected modeWord(claim: Claim): string {
    return claim.state === 'waiting' ? 'Waiting' : claim.mode === 'exclusive' ? 'Exclusive' : claim.mode === 'shared' ? 'Shared' : 'Intent';
  }

  /** "in a handoff to Lea Park until 02:00" for a carried claim, or null. */
  protected handoffText(claim: Claim): string | null {
    const handoff = claim.carried_by ? this.handoffs().get(claim.carried_by) : null;
    if (!handoff) return null;
    const receiver = handoff.receiver.member?.id === this.reader.me()?.member.id ? 'you' : handoff.receiver.member?.display_name ?? handoff.receiver.team?.name ?? 'someone';
    return `in a handoff to ${receiver} until ${absoluteTime(new Date(handoff.expires_at.at), this.clock.now(), this.zone)}`;
  }

  protected readonly paneTitle = computed(() => {
    const entry = this.selectedEntry();
    return entry ? entry.path : 'Choose a path';
  });
}
