import {Component, DestroyRef, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {Banner, CopyDetails, Icon, PageHeader, Skeleton, type Milestone, type Plan, type PlanRevision, type PlanWork, type Trail} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {pageTitle} from '../../core/page-title';
import {Projects} from '../../core/projects';
import {projectLink, workLink} from '../../core/routes';
import {ConsoleSession} from '../../core/session';
import {PlanChanges} from './plan-changes';
import {nobodyCount, planContext} from './plan-model';
import {PlanSettings} from './plan-settings';
import {PlanText} from './plan-text';
import {WhoDoesWhat} from './who-does-what';

export type PlanTab = 'who' | 'text' | 'changes';

/**
 * A plan (console.md, Plans and Who does what): its header with who owns it and its approval, Plan settings and,
 * for its owner, the one primary action Distribute…; then the page tabs Who does what, The plan and Changes.
 * A plan of kind adr or doc holds no work, so it shows only its text.
 */
@Component({
  selector: 'bt-plan-page',
  imports: [Banner, CopyDetails, Icon, PageHeader, PlanChanges, PlanSettings, PlanText, RouterLink, Skeleton, WhoDoesWhat],
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
  template: `
    <header bt-page-header [heading]="heading()" [trail]="trail()" [context]="context()" [busy]="!plan() && !failure()">
      @if (plan(); as plan) {
        @if (mayChangeSettings()) {
          <bt-plan-settings [plan]="plan" [work]="work()" [milestones]="milestones()" (saved)="reload()" />
        }
        @if (shownTab() === 'who' && canDistribute()) {
          <button class="btn primary" type="button" (click)="who()?.openDistribute()"><bt-icon name="split" />Distribute…</button>
        }
      }
    </header>
    @if (plan(); as plan) {
      <nav class="tabs" aria-label="Plan">
        @if (holdsWork()) {
          <a [routerLink]="['/plans', plan.id]" [attr.aria-current]="shownTab() === 'who' ? 'page' : null"
            >Who does what
            @if (nobody(); as nobody) {
              <span class="count" [attr.aria-label]="nobody + ' with nobody'">{{ nobody }}</span>
            }
          </a>
        }
        <a [routerLink]="['/plans', plan.id, 'text']" [attr.aria-current]="shownTab() === 'text' ? 'page' : null">The plan</a>
        @if (holdsWork()) {
          <a [routerLink]="['/plans', plan.id, 'changes']" [attr.aria-current]="shownTab() === 'changes' ? 'page' : null">Changes</a>
        }
      </nav>
    }

    @if (failure(); as failure) {
      <!-- The page's own banner names the page; Who does what failing alone keeps its words and Retry, in its tab. -->
      <bt-banner tone="danger" live="alert" [heading]="failure.status === 404 ? 'This plan is not one you can see' : 'baton could not load this plan'">
        {{ failure.status === 404 ? 'Check the id; ids never change once given. The plans you can see are in each project’s Plans.' : 'Nothing changed. The work board still shows each item with its responsible.' }}
        @if (failure.status !== 404) {
          <button actions type="button" class="btn" (click)="reload()">Try again</button>
        }
        <bt-copy-details actions [failure]="failure" />
      </bt-banner>
    } @else if (plan(); as plan) {
      @if (superseded()) {
        <bt-banner tone="info" icon="replace" [heading]="'This plan is superseded'">
          Its open work moved to {{ successorTitle() ?? plan.superseded_by }}. Nothing here changes.
          <a actions class="btn" [routerLink]="['/plans', plan.superseded_by]">Open {{ successorTitle() ?? plan.superseded_by }}</a>
        </bt-banner>
      }
      @switch (shownTab()) {
        @case ('who') {
          @if (work(); as work) {
            <bt-who-does-what [plan]="plan" [work]="work" [project]="project()" [readOnly]="superseded()" (changed)="reloadWork()" />
          } @else if (workFailure(); as workFailure) {
            <bt-banner tone="danger" live="alert" heading="Who does what could not load">
              Nothing changed. The work board still shows each item with its responsible.
              <button actions type="button" class="btn" (click)="reloadWork()">Retry</button>
              <bt-copy-details actions [failure]="workFailure" />
            </bt-banner>
          } @else {
            <div class="grid plan-grid" btSkeleton>
              <section class="card list units span-8">
                <header><div class="t"><h2 class="title">Work in this plan</h2><p class="meta">Loading the work</p></div></header>
                <div class="row-list lined">
                  @for (row of [1, 2, 3, 4]; track row) {
                    <div class="row-item"><span class="cell"><span class="trunc">A work item</span></span><span class="cell"><span class="chip">State</span></span><span class="cell"><span class="avatar sm"></span><span class="trunc">A person</span></span><span class="cell"><span class="trunc">A person</span></span><span class="cell"></span></div>
                  }
                </div>
              </section>
              <section class="card list span-4"><header><div class="t"><h2 class="title">People on this plan</h2><p class="meta">Loading</p></div></header></section>
            </div>
          }
        }
        @case ('text') {
          <bt-plan-text [current]="plan" [version]="version()" />
        }
        @case ('changes') {
          @if (work(); as work) {
            <bt-plan-changes [work]="work" />
          }
        }
      }
    }
  `,
})
export class PlanPage {
  /** Route parameter: the plan's id. */
  readonly id = input.required<string>();
  /** Route data: which page tab. */
  readonly tab = input<PlanTab>('who');
  /** Query parameter: a past version of the text. */
  readonly version = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly live = inject(LiveStream);
  protected readonly plan = signal<Plan | null>(null);
  protected readonly work = signal<PlanWork | null>(null);
  protected readonly milestones = signal<readonly Milestone[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly workFailure = signal<ApiError | null>(null);
  protected readonly successorTitle = signal<string | null>(null);
  /** A draft's revisions, which say whether a revision reset its approval: the server clears the approved version then. */
  private readonly revisions = signal<readonly PlanRevision[]>([]);
  protected readonly who = viewChild(WhoDoesWhat);
  private planGeneration = 0;
  private workGeneration = 0;

  protected readonly project = computed(() => {
    const id = this.plan()?.project;
    return id ? (this.projects.byId(id) ?? null) : null;
  });
  protected readonly holdsWork = computed(() => !!this.plan()?.settings && this.plan()?.kind !== 'doc' && this.plan()?.kind !== 'adr');
  /** A plan that holds no work opens on its text. */
  protected readonly shownTab = computed<PlanTab>(() => (this.holdsWork() ? this.tab() : 'text'));
  protected readonly superseded = computed(() => this.plan()?.state === 'superseded');
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly isOwner = computed(() => !!this.readerId() && this.plan()?.owner?.id === this.readerId());
  protected readonly mayChangeSettings = computed(() => this.holdsWork() && !this.superseded() && (this.isOwner() || this.project()?.your_role === 'maintainer' || this.session.isAdmin()));
  protected readonly canDistribute = computed(() => this.holdsWork() && !this.superseded() && this.isOwner() && !!this.work());
  protected readonly nobody = computed(() => {
    const work = this.work();
    return work ? nobodyCount(work) : 0;
  });
  /** An object page's trail: the place, then the module (console.md, Screen anatomy). */
  protected readonly trail = computed<Trail>(() => {
    const project = this.project();
    return project ? [{label: project.name, link: projectLink(project.key)}, {label: 'Work', link: workLink(project.key, 'plans')}] : [];
  });
  protected readonly heading = computed(() => this.plan()?.title ?? (this.failure() ? 'Plan' : 'Loading the plan…'));
  protected readonly context = computed(() => {
    const plan = this.plan();
    if (this.failure()) return 'The plan could not load';
    if (!plan) return 'Loading who does what…';
    return planContext(plan, this.readerId(), this.successorTitle(), this.revisions());
  });

  constructor() {
    // The place block follows the plan's project while the plan is open.
    effect(() => {
      const project = this.project();
      if (project) untracked(() => this.projects.follow(project.key));
    });
    pageTitle(() => this.plan()?.title);
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
    const subscription = this.live
      .on('item.', 'step.', 'plan.', 'request.', 'distribution.')
      .pipe(debounceTime(400))
      .subscribe(() => void this.loadWork(this.id(), true));
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  protected reload(): void {
    void this.load(this.id());
  }

  protected reloadWork(): void {
    void this.loadWork(this.id(), true);
  }

  private async load(id: string): Promise<void> {
    const generation = ++this.planGeneration;
    this.failure.set(null);
    try {
      const plan = await firstValueFrom(this.api.get('/v1/plans/{planId}', {path: {planId: id}}));
      if (generation !== this.planGeneration) return;
      this.plan.set(plan);
      this.revisions.set([]);
      if (plan.state === 'draft' && plan.kind !== 'doc') {
        void firstValueFrom(this.api.get('/v1/plans/{planId}/revisions', {path: {planId: id}, query: {limit: 200}}))
          .then((page) => {
            if (generation === this.planGeneration) this.revisions.set(page.items);
          })
          .catch(() => this.revisions.set([]));
      }
      if (plan.superseded_by) {
        void firstValueFrom(this.api.get('/v1/plans/{planId}', {path: {planId: plan.superseded_by}}))
          .then((next) => this.successorTitle.set(next.title))
          .catch(() => this.successorTitle.set(null));
      }
      if (plan.project) {
        void firstValueFrom(this.api.get('/v1/projects/{projectId}/milestones', {path: {projectId: plan.project}}))
          .then((page) => this.milestones.set(page.items))
          .catch(() => this.milestones.set([]));
      }
      if (plan.settings && plan.kind !== 'doc' && plan.kind !== 'adr') await this.loadWork(id);
    } catch (error) {
      if (generation !== this.planGeneration) return;
      this.failure.set(toApiError(error));
    }
  }

  private async loadWork(id: string, quiet = false): Promise<void> {
    if (!this.holdsWork() && this.plan()) return;
    const generation = ++this.workGeneration;
    if (!quiet) this.workFailure.set(null);
    try {
      const work = await firstValueFrom(this.api.get('/v1/plans/{planId}/work', {path: {planId: id}, query: {limit: 500}}));
      if (generation !== this.workGeneration) return;
      this.work.set(work);
      this.workFailure.set(null);
    } catch (error) {
      if (generation !== this.workGeneration) return;
      if (!quiet || !this.work()) this.workFailure.set(toApiError(error));
    }
  }
}
