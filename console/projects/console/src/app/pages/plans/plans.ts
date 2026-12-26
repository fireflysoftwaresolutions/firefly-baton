import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {buffer, debounceTime, firstValueFrom} from 'rxjs';
import {CopyDetails, Avatar, Banner, Command, Icon, PageHeader, Rows, Skeleton, StateChip, Time, type Plan, type Trail} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {LiveStream, type LiveEvent} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {WorkTabs} from '../work/work-tabs';
import {nobodyCount} from '../plan/plan-model';
import {approvalReset, coverageWords, liveMention, planChipState, plansContext, type Coverage} from './plans-model';

const RETRY_MS = 10_000;

/** What a plan's work listed when it was last read: its units ("item:T-…", "step:stp_…") and its runs. */
interface Holds {
  readonly units: ReadonlySet<string>;
  readonly runs: ReadonlySet<string>;
}

/** A plan whose work is counted: not a document, and not superseded, whose work moved to the plan after it. */
function holdsWork(plan: Plan): boolean {
  return plan.state !== 'superseded' && plan.kind !== 'doc' && plan.kind !== 'adr' && !!plan.state;
}

/**
 * Plans (console.md, Plans and Who does what): which plans the project follows and whether each is covered. One row
 * list, each plan with its state, its owner, whether everyone has their part, and its last change; a plan opens on
 * its Who does what. Plans are written with an agent and baton (or devkit), so the page has no New plan.
 */
@Component({
  selector: 'bt-plans-page',
  imports: [CopyDetails, Avatar, Banner, Command, Icon, PageHeader, RouterLink, Rows, Skeleton, StateChip, Time, WorkTabs],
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
        <button actions type="button" class="btn" (click)="retry()">Try again</button>
        <bt-copy-details actions [failure]="failure()" />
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
  /** What each plan's work listed, by plan, to tell which plan a live change concerns. */
  private readonly holds = new Map<string, Holds>();
  /** Items' human ids by their itm_ ids: an item's live change names its itm_ id, a plan's work its human id. */
  private readonly humanIds = new Map<string, string>();
  /** The newest read of each plan's work still waiting for its answer; an answer a newer read overtook is not shown. */
  private readonly workReads = new Map<string, number>();
  private workRead = 0;
  /** The live changes since the list was last read, for the next read to place. */
  private changes: LiveEvent[] = [];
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
    // Every change of a burst, once it pauses for 400 ms: each names the plans whose work to read again.
    const changes = this.live.on('plan.', 'item.', 'step.', 'distribution.', 'run.started');
    const subscription = changes.pipe(buffer(changes.pipe(debounceTime(400)))).subscribe((burst) => {
      this.changes.push(...burst);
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
      const changes = this.changes.splice(0);
      void this.count(page.items, quiet ? changes : null);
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

  /**
   * Who does what for each plan that holds work, read beside the list. After live changes, only the plans they concern
   * read their work again, with any plan not counted yet; the others keep their answers. A plan that does not answer
   * stays uncounted, and is asked again at the next read of the list.
   */
  private async count(plans: readonly Plan[], changes: readonly LiveEvent[] | null): Promise<void> {
    const holding = plans.filter(holdsWork);
    const listed = new Set(holding.map((plan) => plan.id));
    const counted = this.counted();
    if ([...counted.keys()].some((id) => !listed.has(id))) this.counted.set(new Map([...counted].filter(([id]) => listed.has(id))));
    for (const id of [...this.holds.keys()]) if (!listed.has(id)) this.holds.delete(id);
    const named = changes ? await this.concerned(changes, plans, holding.length) : 'all';
    const due = named === 'all' ? holding : holding.filter((plan) => named.has(plan.id) || (!this.counted().has(plan.id) && !this.workReads.has(plan.id)));
    await Promise.all(due.map((plan) => this.readWork(plan.id)));
  }

  private async readWork(planId: string): Promise<void> {
    const read = ++this.workRead;
    this.workReads.set(planId, read);
    const work = await firstValueFrom(this.api.get('/v1/plans/{planId}/work', {path: {planId}, query: {limit: 500}})).catch(() => null);
    if (this.workReads.get(planId) !== read) return;
    this.workReads.delete(planId);
    const counted = new Map(this.counted());
    // A plan superseded while its work was read holds none now.
    if (work && this.list()?.some((plan) => plan.id === planId && holdsWork(plan))) {
      counted.set(planId, {units: work.units.length, nobody: nobodyCount(work)});
      this.holds.set(planId, {units: new Set(work.units.map((unit) => unit.unit)), runs: new Set(work.runs)});
    } else {
      counted.delete(planId);
      this.holds.delete(planId);
    }
    this.counted.set(counted);
  }

  /**
   * The plans live changes concern, by id: the plans they name, the plan a superseded one moved its work to, and the
   * plans whose work lists the step, run or item they name. An item's change names its itm_ id and a plan's work its
   * human id, so an item this page has not met, or a new one, is read once for its human id and its plan; when more
   * items need that read than plans hold work, every plan reads its work again instead, which asks less.
   */
  private async concerned(changes: readonly LiveEvent[], plans: readonly Plan[], holding: number): Promise<ReadonlySet<string> | 'all'> {
    const named = new Set<string>();
    const holders = (holds: (one: Holds) => boolean) => {
      for (const [id, one] of this.holds) if (holds(one)) named.add(id);
    };
    const unplaced = new Set<string>();
    for (const change of changes) {
      const mention = liveMention(change.type, change.event.subject, change.event.data);
      for (const ref of mention.plans) {
        const plan = plans.find((one) => one.uuid === ref || one.id === ref);
        if (!plan) continue;
        named.add(plan.id);
        if (plan.superseded_by) named.add(plan.superseded_by);
      }
      for (const unit of mention.units) holders((one) => one.units.has(unit));
      for (const run of mention.runs) holders((one) => one.runs.has(run));
      if (mention.item) {
        if (mention.item.humanId) this.humanIds.set(mention.item.id, mention.item.humanId);
        const humanId = this.humanIds.get(mention.item.id);
        // A new item is in no work read yet: the item names its plan.
        if (humanId && !mention.item.created) holders((one) => one.units.has(`item:${humanId}`));
        else unplaced.add(mention.item.id);
      }
    }
    if (unplaced.size && unplaced.size >= holding) return 'all';
    await Promise.all(
      [...unplaced].map(async (itemId) => {
        const item = await firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId}})).catch(() => null);
        if (!item) return;
        this.humanIds.set(itemId, item.id);
        holders((one) => one.units.has(`item:${item.id}`));
        if (item.plan) named.add(item.plan.id);
      }),
    );
    return named;
  }
}
