import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {Avatar, Banner, Command, Icon, PageHeader, Rows, Skeleton, StateChip, Time, type Plan, type Trail} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {WorkTabs} from '../work/work-tabs';
import {nobodyCount} from '../plan/plan-model';
import {approvalReset, coverageWords, planChipState, plansContext, type Coverage} from './plans-model';

const RETRY_MS = 10_000;

/**
 * Plans (console.md, Plans and Who does what): which plans the project follows and whether each is covered. One row
 * list, each plan with its state, its owner, whether everyone has their part, and its last change; a plan opens on
 * its Who does what. Plans are written with an agent and baton (or devkit), so the page has no New plan.
 */
@Component({
  selector: 'bt-plans-page',
  imports: [Avatar, Banner, Command, Icon, PageHeader, RouterLink, Rows, Skeleton, StateChip, Time, WorkTabs],
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
  template: `
    <header bt-page-header heading="Work" [trail]="trail()" [context]="context()" [busy]="!list() && !failure()"></header>
    <bt-work-tabs [project]="key()" current="plans" />

    @if (missing()) {
      <section class="empty" aria-labelledby="pl-missing">
        <h2 id="pl-missing">This project is not one you can see</h2>
        <p>The link may name another organization’s project, or one that was renamed. Projects you can see are in the place menu at the top of the sidebar.</p>
      </section>
    } @else if (denied()) {
      <section class="empty" aria-labelledby="pl-denied">
        <h2 id="pl-denied">{{ name() }} is visible to its team only</h2>
        <p>Ask its lead, or an admin, to give you access. Projects you can see are in the place menu at the top of the sidebar.</p>
      </section>
    } @else if (failure() && !list()) {
      <bt-banner tone="danger" live="alert" heading="baton could not load the plans">
        Nothing changed, and your agents keep working; the list retries in 10 seconds.
        <button actions type="button" class="btn" (click)="retry()">Retry now</button>
      </bt-banner>
    } @else if (list(); as list) {
      @if (list.length) {
        <section class="card list plans" [attr.aria-label]="'Plans in ' + name()">
          <div class="row-head" aria-hidden="true"><span>Plan</span><span>State</span><span>Owner</span><span>Who does what</span><span class="end">Changed</span></div>
          <div class="row-list lined" btRows>
            @for (plan of list; track plan.id) {
              @let covered = coverage(plan);
              <div class="row-item">
                <span class="cell"><bt-icon name="file-text" /><a class="row-link" [routerLink]="link(plan)" dir="auto">{{ plan.title }}</a></span>
                <span class="cell" data-label="State"><bt-state-chip group="plans" [state]="chipState(plan)" /></span>
                <span class="cell" data-label="Owner">
                  @if (plan.owner; as owner) {
                    <bt-avatar size="sm" [name]="owner.display_name" /><span class="trunc">{{ owner.display_name }}</span>
                  } @else {
                    <span class="trunc quiet-text">No owner, a document</span>
                  }
                </span>
                <span class="cell" data-label="Who does what" [class.quiet]="!covered.warn"><span class="trunc" [class.warn-text]="covered.warn">{{ covered.text }}</span></span>
                <span class="cell end" data-label="Changed"><bt-time [at]="plan.updated_at" /></span>
              </div>
            }
          </div>
        </section>
      } @else {
        <section class="empty" aria-labelledby="pl-none">
          <h2 id="pl-none">Write the first plan</h2>
          <p>A plan says what {{ name() }} will do and holds its work: each item and step with who does it and who answers for it. Ask your agent to write one with baton, or start one from a terminal:</p>
          <bt-command [command]="newPlan()" />
          <p class="muted">devkit’s <code>dev plan new</code> writes one too, and its import brings the plans along.</p>
        </section>
      }
    } @else {
      <section class="card list plans" btSkeleton aria-label="Loading the plans">
        <div class="row-list lined">
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="trunc">A plan’s title</span></span><span class="cell"><span class="chip">State</span></span><span class="cell"><span class="avatar sm"></span><span class="trunc">A person</span></span><span class="cell"><span class="trunc">Who does what</span></span><span class="cell"><span class="trunc">Dec 20</span></span></div>
          }
        </div>
      </section>
    }
  `,
})
export class PlansPage {
  readonly org = input.required<string>();
  readonly project = input.required<string>();

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly live = inject(LiveStream);
  protected readonly list = signal<readonly Plan[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  private readonly counted = signal<ReadonlyMap<string, Coverage>>(new Map());
  /** The drafts whose approval a revision reset, from their revisions (approvalReset). */
  private readonly reset = signal<ReadonlySet<string>>(new Set());
  /** What each draft's revisions said, by plan, and the version they were read at. */
  private readonly resetRead = new Map<string, {readonly version: number; readonly reset: boolean}>();
  private readonly titles = computed(() => new Map((this.list() ?? []).map((plan) => [plan.id, plan.title])));
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly key = computed(() => `${this.org()}/${this.project()}`);
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.key())]);
  protected readonly record = computed(() => this.projects.byKey(this.key()) ?? null);
  protected readonly name = computed(() => this.record()?.name ?? this.key());
  protected readonly missing = computed(() => this.projects.loaded() && !this.record());
  protected readonly denied = computed(() => this.failure()?.status === 403);
  protected readonly context = computed(() => {
    if (this.missing()) return `No project ${this.key()} that you can see`;
    if (this.denied()) return `${this.name()} is visible to its team only`;
    const list = this.list();
    if (this.failure() && !list) return 'The plans could not load';
    if (!list) return 'Loading the plans…';
    return plansContext(list, this.name(), this.counted(), this.reset());
  });
  protected readonly newPlan = computed(() => `baton plan new "${this.name()} plan" --project ${this.key()}`);
  protected readonly chipState = planChipState;

  constructor() {
    effect(() => {
      const key = this.key();
      untracked(() => this.projects.follow(key));
    });
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project.id));
    });
    const subscription = this.live
      .on('plan.', 'item.', 'step.', 'distribution.')
      .pipe(debounceTime(400))
      .subscribe(() => {
        const project = this.record();
        if (project) void this.load(project.id, true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected retry(): void {
    const project = this.record();
    if (project) void this.load(project.id);
  }

  /** A plan opens on its Who does what; a document, which holds no work, on its text. */
  protected link(plan: Plan): readonly string[] {
    return plan.kind === 'doc' || plan.kind === 'adr' || !plan.state ? ['/plans', plan.id, 'text'] : ['/plans', plan.id];
  }

  protected coverage(plan: Plan) {
    return coverageWords(plan, this.counted().get(plan.id), plan.superseded_by ? (this.titles().get(plan.superseded_by) ?? null) : null);
  }

  private async load(projectId: string, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) this.list.set(null);
    try {
      const page = await firstValueFrom(this.api.get('/v1/plans', {query: {project: projectId, limit: 200}}));
      if (generation !== this.generation) return;
      this.list.set(page.items);
      this.failure.set(null);
      void this.count(page.items, generation);
      void this.resets(page.items, generation);
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 404) this.retryTimer = setTimeout(() => this.retry(), RETRY_MS);
    }
  }

  /**
   * The drafts that are drafts again after an approval, from each draft's revisions read beside the list: the server
   * clears a plan's approved version when a revision resets it (AC-101). Only a revision resets one, and a revision
   * gives the plan a new version, so a draft's revisions are read once per version it shows: a live change to the
   * work under the plans reads none. A draft that does not answer stays unnamed, and is asked again at the next load.
   */
  private async resets(plans: readonly Plan[], generation: number): Promise<void> {
    const drafts = plans.filter((plan) => plan.state === 'draft' && plan.kind !== 'doc');
    const found = await Promise.all(
      drafts.map((plan) => {
        const known = this.resetRead.get(plan.id);
        if (known?.version === plan.version) return known.reset ? plan.id : null;
        return firstValueFrom(this.api.get('/v1/plans/{planId}/revisions', {path: {planId: plan.id}, query: {limit: 200}}))
          .then((page) => {
            const reset = !!approvalReset(plan, page.items);
            this.resetRead.set(plan.id, {version: plan.version, reset});
            return reset ? plan.id : null;
          })
          .catch(() => null);
      }),
    );
    if (generation !== this.generation) return;
    this.reset.set(new Set(found.filter((id): id is string => !!id)));
  }

  /** Who does what for each plan that holds work, read beside the list; a plan that does not answer stays uncounted. */
  private async count(plans: readonly Plan[], generation: number): Promise<void> {
    const holding = plans.filter((plan) => plan.state !== 'superseded' && plan.kind !== 'doc' && plan.kind !== 'adr' && !!plan.state);
    const counts = await Promise.all(
      holding.map((plan) =>
        firstValueFrom(this.api.get('/v1/plans/{planId}/work', {path: {planId: plan.id}, query: {limit: 500}}))
          .then((work): [string, Coverage] => [plan.id, {units: work.units.length, nobody: nobodyCount(work)}])
          .catch(() => null),
      ),
    );
    if (generation !== this.generation) return;
    this.counted.set(new Map(counts.filter((one): one is [string, Coverage] => !!one)));
  }
}
