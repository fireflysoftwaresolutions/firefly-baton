import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {
  Banner,
  Command,
  Empty,
  Icon,
  Markdown,
  StateChip,
  Time,
  count,
  type JournalEntry,
  type Plan,
  type PlanAnchor,
  type PlanRevision,
} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {PageHead} from '../../ui/page-head';
import {KIND_LABELS, approvalLine, planChipState, planOutline, plansAnswer, shortSha} from './plans-model';
import {pageTitle} from '../../core/page-title';

const RETRY_MS = 10_000;
const KINDS = (Object.keys(KIND_LABELS) as Plan['kind'][]).map((value) => ({value, label: KIND_LABELS[value]}));
const STATES: readonly {readonly value: NonNullable<Plan['state']>; readonly label: string}[] = [
  {value: 'draft', label: 'Draft'},
  {value: 'approved', label: 'Approved'},
  {value: 'superseded', label: 'Superseded'},
];

interface Detail {
  readonly plan: Plan;
  /** The plan as it is now, when a past version is shown. */
  readonly current: Plan;
  readonly revisions: readonly PlanRevision[];
  readonly anchors: readonly PlanAnchor[];
  readonly drift: JournalEntry | null;
}

/**
 * Plans (console.md): what a plan says, which version is approved, and what implements it. The list and the plan
 * side by side on wide screens; the body in the reading measure with its outline, requirement anchors that open
 * the trace, and its revisions, each readable as it was.
 */
@Component({
  selector: 'bt-plans-page',
  imports: [Banner, Command, Empty, Icon, Markdown, PageHead, RouterLink, StateChip, Time],
  templateUrl: './plans.html',
  styleUrl: './plans.css',
})
export class PlansPage {
  /** The list route, /p/:owner/:repo/plans. */
  readonly owner = input<string | undefined>(undefined);
  readonly repo = input<string | undefined>(undefined);
  /** The plan route, /plans/:id. */
  readonly id = input<string | undefined>(undefined);
  readonly version = input<string | undefined>(undefined);
  readonly kind = input<string | undefined>(undefined);
  readonly state = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  private readonly router = inject(Router);

  protected readonly kinds = KINDS;
  protected readonly states = STATES;
  protected readonly list = signal<readonly Plan[] | null>(null);
  protected readonly listFailure = signal<ApiError | null>(null);
  protected readonly detail = signal<Detail | null>(null);
  protected readonly detailFailure = signal<ApiError | null>(null);
  protected readonly detailLoading = signal(false);
  private listGeneration = 0;
  private detailGeneration = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  /** The project of the page: the route's, or the plan's own. */
  protected readonly project = computed(() => {
    const owner = this.owner();
    const repo = this.repo();
    if (owner && repo) return this.projects.byKey(`${owner}/${repo}`) ?? null;
    const projectId = this.detail()?.plan.project;
    return projectId ? this.projects.byId(projectId) ?? null : null;
  });
  protected readonly key = computed(() => (this.owner() && this.repo() ? `${this.owner()}/${this.repo()}` : this.project()?.key ?? null));
  protected readonly name = computed(() => this.project()?.name ?? this.key() ?? 'this project');
  protected readonly filtered = computed(() => !!(this.kind() || this.state()));
  /** The plan the page reads: the route's, or on the list route the first one listed. */
  protected readonly selectedId = computed(() => this.id() ?? this.list()?.[0]?.id ?? null);
  protected readonly onPlanRoute = computed(() => !!this.id());
  protected readonly denied = computed(() => this.listFailure()?.status === 403 || this.detailFailure()?.status === 403);
  protected readonly notFound = computed(() => this.detailFailure()?.status === 404);
  protected readonly answer = computed(() => {
    if (this.projects.loaded() && this.owner() && !this.project()) return `No project ${this.key()} that you can see.`;
    if (this.denied()) return `${this.name()} is visible to its team only.`;
    if (this.notFound()) return `No plan ${this.id()} that you can see. Check the id; ids never change once given.`;
    const list = this.list();
    if (this.listFailure() && !list) return 'baton could not load the plans.';
    if (!list) return 'Loading the plans…';
    return plansAnswer(list, this.name(), this.filtered());
  });
  protected readonly plan = computed(() => this.detail()?.plan ?? null);
  protected readonly isPast = computed(() => {
    const detail = this.detail();
    return !!detail && detail.plan.version !== detail.current.version;
  });
  protected readonly outline = computed(() => {
    const plan = this.plan();
    return plan?.body ? planOutline(plan.body.text) : [];
  });
  protected readonly anchorsShown = computed(() => {
    const detail = this.detail();
    if (!detail || detail.plan.kind === 'doc') return [];
    return detail.anchors.filter((anchor) => anchor.first_version <= detail.plan.version && (anchor.last_version == null || anchor.last_version >= detail.plan.version));
  });
  protected readonly traceHref = computed(() => {
    const plan = this.plan();
    if (!plan || plan.kind === 'doc') return null;
    return (anchor: string) => `/trace?from=${encodeURIComponent(`plan:${plan.id}#${anchor}`)}`;
  });
  protected readonly approval = computed(() => {
    const detail = this.detail();
    return detail ? approvalLine(detail.current) : '';
  });
  protected readonly planHeading = computed(() => this.plan()?.title ?? this.id() ?? 'Plans');
  /** The outline starts open beside the plan from 760 px up, and closed above it on a phone, so the text comes first. */
  private readonly wideQuery = matchMedia('(min-width: 760px)');
  protected readonly outlineOpen = signal(this.wideQuery.matches);
  protected readonly sections = (amount: number) => count(amount, 'section');
  protected readonly kindLabel = (plan: Plan) => KIND_LABELS[plan.kind];
  protected readonly chipState = planChipState;
  protected readonly shortSha = shortSha;

  constructor() {
    pageTitle(() => this.plan()?.title);
    effect(() => {
      const key = this.key();
      if (key) untracked(() => this.projects.follow(key));
    });
    effect(() => {
      const project = this.project();
      this.kind();
      this.state();
      if (!project) return;
      untracked(() => void this.loadList(project.id));
    });
    effect(() => {
      const id = this.selectedId();
      const version = this.version();
      if (!id) return;
      untracked(() => void this.loadDetail(id, version ? Number(version) : null));
    });
    const subscription = this.live
      .on('plan.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.project();
        if (project) void this.loadList(project.id, true);
        const id = this.selectedId();
        if (id) void this.loadDetail(id, this.version() ? Number(this.version()) : null, true);
      });
    const onWidth = (event: MediaQueryListEvent) => this.outlineOpen.set(event.matches);
    this.wideQuery.addEventListener('change', onWidth);
    inject(DestroyRef).onDestroy(() => {
      this.wideQuery.removeEventListener('change', onWidth);
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  private async loadList(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.listGeneration;
    if (!quiet) this.list.set(null);
    try {
      const page = await firstValueFrom(
        this.api.get('/v1/plans', {query: {project: projectId, kind: this.kind() as Plan['kind'] | undefined, state: this.state() as NonNullable<Plan['state']> | undefined, limit: 200}}),
      );
      if (generation !== this.listGeneration) return;
      // The server lists plans by their latest change (x-baton-sort); the console keeps its order.
      this.list.set(page.items);
      this.listFailure.set(null);
    } catch (error) {
      if (generation !== this.listGeneration) return;
      const failure = toApiError(error);
      this.listFailure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    }
  }

  private async loadDetail(id: string, version: number | null, quiet = false): Promise<void> {
    const generation = ++this.detailGeneration;
    if (!quiet) this.detailLoading.set(true);
    try {
      const path = {planId: id};
      const current = await firstValueFrom(this.api.get('/v1/plans/{planId}', {path}));
      const [plan, revisions, anchors, drift] = await Promise.all([
        version && version !== current.version ? firstValueFrom(this.api.get('/v1/plans/{planId}', {path, query: {version}})) : Promise.resolve(current),
        firstValueFrom(this.api.get('/v1/plans/{planId}/revisions', {path, query: {limit: 200}})).then((page) => page.items).catch(() => [] as PlanRevision[]),
        firstValueFrom(this.api.get('/v1/plans/{planId}/anchors', {path})).catch(() => [] as PlanAnchor[]),
        this.driftOf(current),
      ]);
      if (generation !== this.detailGeneration) return;
      this.detail.set({plan, current, revisions: [...revisions].sort((a, b) => b.version - a.version), anchors, drift});
      this.detailFailure.set(null);
    } catch (error) {
      if (generation !== this.detailGeneration) return;
      this.detail.set(null);
      this.detailFailure.set(toApiError(error));
    } finally {
      if (generation === this.detailGeneration) this.detailLoading.set(false);
    }
  }

  /** A body that changed outside a revision (R26.6): the journal's latest drift entry for this plan, if any. */
  private async driftOf(plan: Plan): Promise<JournalEntry | null> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/journal/entries', {query: {project: plan.project ?? undefined, type: 'plan.body_drift_detected', limit: 50}}));
      return page.items.filter((entry) => entry.subject.id === plan.id || entry.subject.id === plan.uuid).find((entry) => entry.recorded_at >= plan.updated_at) ?? null;
    } catch {
      return null;
    }
  }

  protected retry(): void {
    const project = this.project();
    if (project) void this.loadList(project.id);
    const id = this.selectedId();
    if (id) void this.loadDetail(id, this.version() ? Number(this.version()) : null);
  }

  protected setParam(param: string, value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value || null}, queryParamsHandling: 'merge'});
  }

  protected planLink(plan: Plan): readonly string[] {
    return ['/plans', plan.id];
  }

  /** Requirement links in the body open the trace inside the console, without a page load. */
  protected onBodyClick(event: MouseEvent): void {
    const link = (event.target as Element).closest('a.trace');
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const href = link.getAttribute('href');
    if (!href?.startsWith('/')) return;
    event.preventDefault();
    void this.router.navigateByUrl(href);
  }

  protected revisionAuthor(revision: PlanRevision): string {
    return revision.attribution.member?.display_name ?? revision.reason.author?.display_name ?? 'Someone outside baton';
  }
}
