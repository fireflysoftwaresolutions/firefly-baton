import {Component, DestroyRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChildren} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {Subscription, debounceTime, firstValueFrom} from 'rxjs';
import {
  CopyDetails,
  Banner,
  Clock,
  Empty,
  Icon,
  LiveAnnouncer,
  PartTree,
  READER_TIME_ZONE,
  count,
  type Claim,
  type ClaimsMapClaim,
  type ClaimsMapNode,
  type Policy,
  type Source,
  type SourceBinding,
  type Trail,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {TimeControl} from '../../core/time-control';
import {asOfRefusal} from '../../claims/as-of-words';
import {ClaimSheet} from '../../claims/claim-sheet';
import {PageHead} from '../../ui/page-head';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {TimeControlButton} from '../../ui/time-control';
import {inUseLink, projectLink} from '../../core/routes';
import {LiveTabs} from '../live/live-tabs';
import {
  type CardTree,
  type PartRow,
  type ShowFilter,
  type SourceCard,
  OTHER_CARDS,
  cardOf,
  cardTree,
  entriesOf,
  mapAnswer,
  missingClaims,
  partsFromClaims,
  partsFromPaths,
  placeClaims,
  policyNote,
  rootClaimsOf,
} from './in-use-model';

const RETRY_MS = 10_000;
const SLOW_MS = 10_000;
const DEPTH = 3;

interface ShownCard {
  readonly card: SourceCard;
  readonly tree: CardTree;
}

/**
 * Live, In use (console.md, In use; D263): who holds which part of the work, and who waits for it. One card per
 * source, the source and its part first: a document and its sections, a corpus's questions and topics, a dataset's
 * tables, a folder's or a repository's paths, each part with its holders as pills and its last change. A part with a
 * claim opens the claim's sheet beside the map, with Release, Ask for a handoff and Break a claim.
 */
@Component({
  selector: 'bt-in-use-page',
  imports: [CopyDetails, Banner, ClaimSheet, Empty, Icon, LiveTabs, PageHead, PartTree, ProjectUnavailable, RouterLink, TimeControlButton],
  templateUrl: './in-use.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/claims.css',
  host: {'(keydown.f6)': 'switchPane($event)'},
})
export class InUsePage {
  /** Route parameters and query parameters (router input binding). */
  /** The project in the address; none in All projects, where In use asks for one. */
  readonly org = input<string | undefined>(undefined);
  readonly project = input<string | undefined>(undefined);
  readonly find = input<string | undefined>(undefined);
  readonly show = input<string | undefined>(undefined);
  readonly node = input<string | undefined>(undefined);
  readonly claim = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly router = inject(Router);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);
  protected readonly time = inject(TimeControl);
  private readonly trees = viewChildren(PartTree);
  private readonly sheet = viewChildren(ClaimSheet);

  /** The past moment the URL names (`as_of`), sent with every read of the map. */
  private readonly asOf = computed(() => {
    const asOf = this.time.asOf();
    return !asOf ? undefined : asOf.kind === 'time' ? asOf.at.toISOString() : String(asOf.position);
  });
  /** A refusal of the past moment, said instead of the generic failure. */
  protected readonly refusal = computed(() => asOfRefusal(this.failure(), this.time.moment(), 'the claims map', this.clock.now(), this.zone));

  protected readonly key = computed(() => (this.org() && this.project() ? `${this.org()}/${this.project()}` : null));
  protected readonly record = computed(() => {
    const key = this.key();
    return key ? (this.projects.byKey(key) ?? null) : null;
  });
  /** An address naming no project the reader can see, or a project list that did not load: In use reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.key()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  protected readonly projectName = computed(() => {
    const key = this.key();
    return key ? (this.projects.knownName(key) ?? 'this project') : 'All projects';
  });
  protected readonly trail = computed<Trail>(() => {
    const key = this.key();
    return key ? [this.projects.trailStep(key)] : [{label: 'All projects', icon: 'layers'}];
  });
  protected readonly sourcesLink = computed(() => {
    const key = this.key();
    return key ? projectLink(key, 'settings', 'sources') : ['/inbox'];
  });
  protected readonly inUseOf = (key: string) => inUseLink(key);
  /** The things in use the tab counts: one per claimed resource. */
  protected readonly inUseCount = computed(() => new Set(this.liveClaims().filter((claim) => claim.state === 'granted').map((claim) => claim.resource_key)).size);
  protected readonly bindings = signal<readonly SourceBinding[]>([]);
  /** The claims map's paths of each repository and folder, by card. */
  protected readonly paths = signal<ReadonlyMap<string, ReadonlyMap<string, ClaimsMapNode>>>(new Map());
  /** The claims over the whole of each repository and folder, which no path shows (D188). */
  protected readonly roots = signal<ReadonlyMap<string, readonly ClaimsMapClaim[]>>(new Map());
  protected readonly claims = signal<ReadonlyMap<string, Claim>>(new Map());
  /** The titles of the work items locked here, by id, so a lock reads as its item (partsFromClaims). */
  private readonly itemTitles = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly policy = signal<Policy | null>(null);
  protected readonly loading = signal(true);
  protected readonly slow = signal(false);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly expanded = signal<ReadonlySet<string>>(new Set());
  protected readonly findText = signal('');
  private loadedOnce = signal(false);
  private readonly opened = new Set<string>();
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private findTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly unders = new Map<string, Set<string>>();

  /** The view the address names: Needs attention, or All parts for any other value (no alias, D267). */
  protected readonly showFilter = computed<ShowFilter>(() => (this.show() === 'attention' ? 'attention' : 'all'));
  protected readonly past = computed(() => this.time.active());
  protected readonly sources = computed<readonly Source[]>(() => this.bindings().map((binding) => binding.source));
  /** The project's live claims: held and waited for. */
  protected readonly liveClaims = computed(() => [...this.claims().values()].filter((claim) => claim.state === 'granted' || claim.state === 'waiting'));
  private readonly placed = computed(() => placeClaims(this.liveClaims(), this.sources()));
  /** Every card: the bound sources in their order, then the cards for what no source names, when they hold claims. */
  protected readonly cards = computed<readonly SourceCard[]>(() => [...this.sources().map(cardOf), ...OTHER_CARDS.filter((card) => this.placed().has(card.id))]);
  private readonly noteOf = (path: string) => {
    const document = this.policy()?.effective;
    return document ? policyNote(path, document.exempt_paths, document.shared_paths) : null;
  };
  private treeOf(card: SourceCard, show: ShowFilter, find: string): CardTree {
    const now = this.clock.now();
    if (card.paths) {
      const nodes = [...(this.paths().get(card.id)?.values() ?? [])];
      const parts = partsFromPaths(card.id, entriesOf(nodes, this.claims()), this.noteOf, rootClaimsOf(this.roots().get(card.id) as ClaimsMapClaim[] | undefined, this.claims()), card.name);
      return cardTree(parts, show, find, now, this.zone, this.past());
    }
    return cardTree(partsFromClaims(card.id, this.placed().get(card.id) ?? [], this.itemTitles()), show, find, now, this.zone, this.past());
  }
  /** The cards as the map shows them: while a filter is on, only those with a matching part. */
  protected readonly shown = computed<readonly ShownCard[]>(() => {
    const show = this.showFilter();
    const find = this.findText();
    const filtering = show !== 'all' || !!find.trim();
    return this.cards()
      .map((card) => ({card, tree: this.treeOf(card, show, find)}))
      .filter((one) => !filtering || one.tree.nodes.length > 0);
  });
  private readonly rows = computed(() => {
    const rows = new Map<string, PartRow>();
    for (const one of this.shown()) for (const [id, row] of one.tree.rows) rows.set(id, row);
    return rows;
  });
  protected readonly rowOf = (id: string): PartRow | undefined => this.rows().get(id);
  protected readonly treeExpanded = computed<ReadonlySet<string>>(() => {
    const filtering = this.showFilter() !== 'all' || !!this.findText().trim();
    if (!filtering) return this.expanded();
    return new Set([...this.expanded(), ...this.shown().flatMap((one) => [...one.tree.open])]);
  });
  protected readonly filtering = computed(() => this.showFilter() !== 'all' || !!this.findText().trim());
  /** The parts Needs attention lists, each once: the view switch counts them as the tabs count theirs. */
  protected readonly attentionCount = computed(() => this.cards().reduce((sum, card) => sum + this.treeOf(card, 'attention', '').matchOrder.length, 0));
  /**
   * The view's name with its count, "Needs attention, 2 parts", as one phrase: a hidden span after the badge would be
   * read with a space before its comma. No count, no label: the link's own words name it.
   */
  protected readonly attentionName = computed(() => {
    const parts = this.attentionCount();
    return parts ? `Needs attention, ${count(parts, 'part')}` : null;
  });
  /** What the map says when no card is left: no match for the words found, or nothing that needs attention. */
  protected readonly nothing = computed(() => {
    const find = this.findText().trim();
    if (this.showFilter() !== 'attention') return `No part matches “${find}”.`;
    if (find) return `No part that needs attention matches “${find}”.`;
    const past = this.time.moment();
    return past ? `Nobody waited for any part as of ${past}.` : 'Nothing needs attention: nobody waits, and every holder’s session is live.';
  });
  /** Now, with nothing that needs attention and no words found, the way back to every part. */
  protected readonly offersAll = computed(() => this.showFilter() === 'attention' && !this.findText().trim() && !this.past());
  protected readonly archived = computed(() => this.record()?.status === 'archived');
  protected readonly denied = computed(() => this.failure()?.status === 403);
  /** Nothing claimed, and nothing saved in a repository or a folder lately. */
  protected readonly empty = computed(() => this.loadedOnce() && !this.liveClaims().length && [...this.paths().values()].every((nodes) => nodes.size === 0));
  protected readonly answer = computed(() => {
    if (!this.key()) return 'Choose a project to see what is in use';
    if (this.unavailable() === 'missing') return `No project ${this.key()} that you can see`;
    if (this.unavailable() === 'failed') return 'baton could not load your projects';
    if (this.loading() && !this.loadedOnce()) {
      const key = this.key();
      if (key && !this.projects.knownName(key)) return 'Loading what is in use here…';
      return `Loading what is in use in ${this.projectName()}…`;
    }
    if (this.denied()) return `${this.projectName()} is visible to its team only`;
    const refusal = this.refusal();
    if (refusal) return refusal;
    if (this.failure() && !this.loadedOnce()) return 'In use could not load';
    const answer = mapAnswer(this.liveClaims(), this.cards(), this.sources(), this.projectName(), this.time.active() ? null : {now: this.clock.now(), zone: this.zone});
    const past = this.time.moment();
    return past ? `At ${past}: ${answer}` : answer;
  });

  constructor() {
    const destroy = inject(DestroyRef);
    effect(() => {
      // The URL's Find a part fills the field; typing updates the URL in turn.
      const find = this.find() ?? '';
      untracked(() => {
        if (find !== this.findText()) this.findText.set(find);
      });
    });
    effect(() => {
      const project = this.record();
      this.asOf();
      // Nothing to read across projects or for an address that cannot be used: the page is not loading.
      if (this.unavailable() || !this.key()) untracked(() => this.loading.set(false));
      if (!project) return;
      untracked(() => void this.load());
    });
    const subscriptions: Subscription[] = [
      this.live
        .on('claim.', 'handoff.')
        .pipe(debounceTime(300))
        .subscribe(() => void this.load(true)),
      this.live.reloads.subscribe(() => void this.load(true).then(() => this.live.caughtUp())),
    ];
    destroy.onDestroy(() => {
      subscriptions.forEach((subscription) => subscription.unsubscribe());
      if (this.retryTimer) clearTimeout(this.retryTimer);
      if (this.findTimer) clearTimeout(this.findTimer);
    });
  }

  private async load(live = false): Promise<void> {
    const project = this.record();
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
      // Repositories and folders have paths; the claims map reads each, with the folders the reader opened.
      const pathSources = bindings.map((binding) => binding.source).filter((source) => cardOf(source).paths);
      if (!live) this.unders.clear();
      const maps = await Promise.all(
        pathSources.map(async (source) => {
          const unders = ['', ...(live ? (this.unders.get(source.id) ?? []) : [])];
          const answers = await Promise.all(
            unders.map((under) =>
              firstValueFrom(
                this.api.get('/v1/projects/{projectId}/claims-map', {
                  path: {projectId: project.id},
                  query: {source: source.id, under: under || undefined, depth: under ? 2 : DEPTH, as_of: this.asOf()},
                }),
              ),
            ),
          );
          return {source, answers};
        }),
      );
      if (generation !== this.generation) return;
      const paths = new Map<string, Map<string, ClaimsMapNode>>();
      const roots = new Map<string, readonly ClaimsMapClaim[]>();
      for (const {source, answers} of maps) {
        const nodes = new Map<string, ClaimsMapNode>();
        for (const answer of answers) for (const node of answer.nodes) nodes.set(node.path, node);
        paths.set(source.id, nodes);
        roots.set(source.id, answers[0]?.root_claims ?? []);
      }
      const claims = new Map(claimPage.items.map((claim) => [claim.id, claim]));
      const allNodes = [...paths.values()].flatMap((nodes) => [...nodes.values()]);
      for (const id of missingClaims(allNodes, claims, [...roots.values()].flat())) {
        try {
          claims.set(id, await firstValueFrom(this.api.get('/v1/claims/{claimId}', {path: {claimId: id}})));
        } catch {
          // A claim that ended between the two reads leaves the map at the next read.
        }
      }
      // Each locked work item by its title; one the reader cannot read keeps its id.
      const titles = new Map(this.itemTitles());
      const locked = [...new Set([...claims.values()].flatMap((claim) => (claim.resource.kind === 'item' && claim.resource.item ? [claim.resource.item] : [])))].filter((id) => !titles.has(id));
      await Promise.all(
        locked.map((itemId) =>
          firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId}}))
            .then((item) => titles.set(itemId, item.title))
            .catch(() => undefined),
        ),
      );
      if (generation !== this.generation) return;
      this.itemTitles.set(titles);
      this.bindings.set(bindings);
      this.policy.set(policy);
      this.paths.set(paths);
      this.roots.set(roots);
      this.claims.set(claims);
      this.failure.set(null);
      this.openNewClaims();
      this.loadedOnce.set(true);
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

  /** Opens the parts that have claims under them, once each: a part the reader closed stays closed. */
  private openNewClaims(): void {
    const next = new Set(this.expanded());
    for (const card of this.cards()) {
      for (const id of this.treeOf(card, 'all', '').open) {
        if (this.opened.has(id)) continue;
        this.opened.add(id);
        next.add(id);
      }
    }
    this.expanded.set(next);
  }

  private announceChanges(before: ReadonlyMap<string, Claim>, after: ReadonlyMap<string, Claim>): void {
    const key = (claim: Claim) => `${claim.state}|${claim.queue_length}|${claim.lease_end?.at ?? ''}|${claim.holder.member?.id ?? ''}`;
    let changed = 0;
    for (const [id, claim] of after) if (before.get(id) === undefined || key(before.get(id)!) !== key(claim)) changed++;
    for (const id of before.keys()) if (!after.has(id)) changed++;
    if (changed) this.announcer.summarize(`In use updated: ${count(changed, 'claim')} changed.`);
    this.sheet()[0]?.refresh();
  }

  /** A repository's or a folder's part, opened for the first time: the claims map reads what is under it. */
  protected async loadChildren(card: SourceCard, id: string): Promise<void> {
    const project = this.record();
    if (!project || !card.paths) return;
    const path = id.slice(card.id.length + 1);
    const unders = this.unders.get(card.id) ?? new Set<string>();
    unders.add(path);
    this.unders.set(card.id, unders);
    try {
      const map = await firstValueFrom(
        this.api.get('/v1/projects/{projectId}/claims-map', {path: {projectId: project.id}, query: {source: card.id, under: path, depth: 2, as_of: this.asOf()}}),
      );
      const all = new Map(this.paths());
      const nodes = new Map(all.get(card.id) ?? []);
      for (const node of map.nodes) nodes.set(node.path, node);
      all.set(card.id, nodes);
      this.paths.set(all);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected retry(): void {
    void this.load();
  }

  protected onFind(value: string): void {
    this.findText.set(value);
    if (this.findTimer) clearTimeout(this.findTimer);
    this.findTimer = setTimeout(() => void this.router.navigate([], {queryParams: {find: value.trim() || null}, queryParamsHandling: 'merge', replaceUrl: true}), 250);
  }

  /** Enter in Find a part opens the first match. */
  protected selectFirstMatch(event: Event): void {
    event.preventDefault();
    const first = this.shown().flatMap((one) => one.tree.matchOrder)[0];
    if (first) this.activate(first);
  }

  protected onExpanded(next: ReadonlySet<string>): void {
    this.expanded.set(new Set(next));
  }

  /** Enter or a click on a part: a part with a claim opens the claim's sheet; another part is only selected. */
  protected activate(id: string): void {
    const opens = this.rowOf(id)?.opens ?? null;
    void this.router.navigate([], {queryParams: {node: id, claim: opens ? opens.id : null}, queryParamsHandling: 'merge'});
  }

  protected closeClaim(): void {
    void this.router.navigate([], {queryParams: {claim: null}, queryParamsHandling: 'merge'});
  }

  protected onChanged(): void {
    void this.load(true).then(() => {
      const node = this.node();
      if (node) afterNextRender(() => this.trees().find((tree) => tree.shows(node))?.focusRow(node), {injector: this.injector});
    });
  }

  /** F6 moves focus from one source's tree to the next, then to the claim's sheet, and round again. */
  protected switchPane(event: Event): void {
    const trees = this.trees().filter((tree) => tree.nodes().length > 0);
    // Below 1100 px the sheet is modal and the map behind it inert: F6 has nowhere else to go.
    if (!trees.length || document.querySelector('dialog.sheet:modal')) return;
    event.preventDefault();
    const at = trees.findIndex((tree) => tree.hasFocus());
    const sheetHeading = document.querySelector<HTMLElement>('dialog.sheet[open] h2');
    if (at >= 0 && at < trees.length - 1) trees[at + 1].focusCurrent();
    else if (at === trees.length - 1 && sheetHeading) sheetHeading.focus();
    else trees[0].focusCurrent();
  }
}
