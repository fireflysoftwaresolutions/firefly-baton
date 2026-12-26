import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom, tap} from 'rxjs';
import {CopyDetails, Banner, Command, Empty, LiveAnnouncer, RunView, RunViewSkeleton, type AuthoredText, type PlaybookSummary, type Result, type Run, type RunPlaybook, type StepAsk, type WorkItem} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {historyLink} from '../../core/routes';
import {RunControls} from './run-controls';

const SLOW_MS = 10_000;

interface Loaded {
  readonly run: Run;
  readonly earlier: readonly Run[];
  readonly results: readonly Result[];
  readonly asks: readonly StepAsk[];
  readonly playbook: RunPlaybook | null;
}

/** "baton:playbook/market-research@1" → its namespace, name and version. */
function playbookRef(ref: string | null | undefined): {namespace: 'baton' | 'org'; name: string; version: number} | null {
  const match = /^(baton|org):playbook\/([a-z][a-z0-9_-]*)@(\d+)$/.exec(ref ?? '');
  return match ? {namespace: match[1] as 'baton' | 'org', name: match[2], version: Number(match[3])} : null;
}

/** Baton-Min-Position (ADR 0038): the server answers from state at or after the position; none when there is none. */
export function minPosition(position: number | undefined): Record<string, string> | undefined {
  return position === undefined ? undefined : {'Baton-Min-Position': String(position)};
}

/**
 * An item's runs, newest first, as listRuns?item= answers them: the latest and the earlier ones the Run tab links.
 * `min_position` is the journal position of the live event that asked for the read, so the answer is never older.
 */
export async function itemRuns(api: BatonApi, item: WorkItem | null, as_of: string | undefined, min_position?: number): Promise<Run[]> {
  if (!item) return [];
  const answer = await firstValueFrom(api.get('/v1/runs', {query: {item: item.id, limit: 100, as_of}, headers: minPosition(min_position)}));
  return answer.items;
}

/** The pinned playbook as the status line names it, with the latest version the registry lists. */
export function pinnedPlaybook(ref: string | null | undefined, playbooks: readonly PlaybookSummary[]): RunPlaybook | null {
  const pinned = playbookRef(ref);
  if (!pinned) return null;
  const same = playbooks.filter((one) => one.namespace === pinned.namespace && one.name === pinned.name);
  if (!same.length) return null;
  const latest = Math.max(...same.map((one) => one.version));
  const title = (same.find((one) => one.version === pinned.version) ?? same[0]).title;
  return {title, version: pinned.version, latest, link: ['/org/work-types/playbooks', pinned.namespace, pinned.name]};
}

/**
 * The item's Run tab (docs/design/run-view.md, D421): the latest run of the item, or the run the address names, in
 * the Run view; how a run starts when it has none. It reads the run, its results, the reader's approvals waiting on
 * its steps and the pinned playbook, follows the project's stream, and says in a polite region what changed.
 */
@Component({
  selector: 'bt-item-run',
  imports: [CopyDetails, Banner, Command, Empty, RouterLink, RunControls, RunView, RunViewSkeleton],
  template: `
    @if (failure(); as failure) {
      @if (failure.status === 404 && runId()) {
        <bt-empty heading="Where to look instead">
          <p>No run {{ runId() }} in your projects. Check the link; a run’s id never changes.</p>
        </bt-empty>
      } @else if (failure.status === 403) {
        <bt-empty heading="This run’s project is visible to its team only">
          <p>Ask its lead, or an admin, for access. Projects you can see are in the project switcher.</p>
        </bt-empty>
      } @else {
        <bt-banner tone="danger" icon="circle-x" live="alert" heading="baton could not load this run">
          Its steps keep running; try again in a moment.
          <button actions type="button" class="btn" (click)="retry()">Try again</button>
          <bt-copy-details actions [failure]="failure" />
        </bt-banner>
      }
    } @else if (loaded(); as loaded) {
      <!-- The run controls (D1122) come first, so their state is set before the view reads it. -->
      <bt-run-controls #controls [run]="loaded.run" [results]="loaded.results" [projectName]="project()?.name ?? null" [view]="view" (changed)="reread()" />
      <bt-run-view
        #view
        [run]="loaded.run"
        [reader]="readerId()"
        [asks]="loaded.asks"
        [results]="loaded.results"
        [playbook]="loaded.playbook"
        [steers]="steers()"
        [past]="time.active()"
        [focus]="step()"
        [traceLink]="trace()"
        [controls]="time.active() ? null : controls.state()"
        [carry]="time.active() ? null : controls.banner()"
        (act)="controls.act($event)"
        (carryRun)="controls.openCarry($event)"
      />
      @if (loaded.earlier.length) {
        <p class="earlier">
          Earlier runs:
          @for (one of loaded.earlier; track one.id) {
            <a [routerLink]="['/runs', one.id]">{{ dayOf(one.started_at) }}, {{ one.state === 'ended' ? 'ended' : one.state }}</a>{{ $last ? '' : ', ' }}
          }
        </p>
      }
    } @else if (none()) {
      @if (time.active()) {
        <bt-empty heading="No run then">
          <p>This item had no run as of {{ time.moment() }}.</p>
        </bt-empty>
      } @else {
        <bt-empty heading="How a run starts">
          @if (startCommand(); as command) {
            <p>This item’s run starts when someone starts it: ask your agent, or run the command. {{ follows() }}</p>
            <bt-command [command]="command" />
          } @else {
            <p>This item’s run starts when someone starts it: ask your agent. It follows its type’s single-step procedure: the template’s criteria, checks and approvals.</p>
          }
        </bt-empty>
      }
    } @else {
      <p class="vh" role="status">{{ slow() ? 'Still loading. baton answers slowly right now.' : 'Loading the run…' }}</p>
      <bt-run-view-skeleton />
      @if (slow()) {
        <p class="slow">Still loading. baton answers slowly right now.</p>
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .earlier {
      margin: var(--space-4) 0 0;
      font: var(--type-caption);
      color: var(--muted);
    }
.slow {
      margin: var(--space-4) 0 0;
      font: var(--type-caption);
      color: var(--muted);
    }
  `,
})
export class ItemRun {
  /** The item whose run it shows; null for a run with no item (a coding session's progress run). */
  readonly item = input.required<WorkItem | null>();
  /** The run the address names (/runs/:run); otherwise the item's latest. */
  readonly runId = input<string | null>(null);
  /** ?step=8 */
  readonly step = input<number | null>(null);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly live = inject(LiveStream);
  private readonly announcer = inject(LiveAnnouncer);
  protected readonly time = inject(TimeControl);

  protected readonly loaded = signal<Loaded | null>(null);
  protected readonly none = signal(false);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly slow = signal(false);
  protected readonly follows = signal<string | null>(null);
  private readonly procedure = signal<string | null>(null);
  private generation = 0;
  private slowTimer: ReturnType<typeof setTimeout> | null = null;
  private lastAnnounced = 0;
  /** The newest journal position a live event named: the re-read it asks for reflects at least that change. */
  private position: number | null = null;

  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly steers = computed(() => {
    const run = this.loaded()?.run;
    if (!run) return false;
    return run.owner.id === this.readerId() || this.project()?.your_role === 'maintainer';
  });
  protected readonly project = computed(() => {
    const key = this.item()?.project?.key;
    if (key) return this.projects.byKey(key) ?? null;
    const id = this.loaded()?.run.project;
    return id ? (this.projects.byId(id) ?? null) : null;
  });
  protected readonly trace = computed(() => historyLink(this.item()?.project?.key ?? this.project()?.key ?? null));
  protected readonly startCommand = computed(() => {
    const pinned = playbookRef(this.procedure());
    const item = this.item();
    if (!pinned || !item || pinned.name === 'single-step') return null;
    return `baton playbook start ${pinned.name}${item.project ? ` --project ${item.project.key}` : ''} --item ${item.id}`;
  });

  constructor() {
    effect(() => {
      const item = this.item();
      const runId = this.runId();
      this.time.param();
      untracked(() => {
        this.loaded.set(null);
        this.none.set(false);
        this.failure.set(null);
        void this.load(item, runId);
      });
    });
    const subscription = this.live
      .on('run.', 'step.', 'result.', 'approval.', 'request.')
      .pipe(
        tap(({event}) => {
          const at = event.batonposition;
          if (typeof at === 'number' && (this.position === null || at > this.position)) this.position = at;
        }),
        debounceTime(400),
      )
      .subscribe(() => {
        // A past moment does not change; only the present follows the live stream, in place.
        if (!this.time.active()) void this.load(this.item(), this.runId(), true);
      });
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.slowTimer) clearTimeout(this.slowTimer);
    });
  }

  /** A run control changed the run: read it again in place, at least as new as its change. */
  protected reread(): void {
    void this.load(this.item(), this.runId(), true);
  }

  protected retry(): void {
    this.failure.set(null);
    void this.load(this.item(), this.runId());
  }

  protected dayOf(iso: string): string {
    return new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric'}).format(new Date(iso));
  }

  private runsOf(item: WorkItem | null, as_of: string | undefined, min_position: number | undefined): Promise<Run[]> {
    return itemRuns(this.api, item, as_of, min_position);
  }

  private async load(item: WorkItem | null, runId: string | null, quiet = false): Promise<void> {
    const generation = ++this.generation;
    if (!quiet) {
      this.slow.set(false);
      if (this.slowTimer) clearTimeout(this.slowTimer);
      this.slowTimer = setTimeout(() => this.slow.set(true), SLOW_MS);
    }
    try {
      const as_of = this.time.param();
      // A past moment reads as of its position; the present reads at least as new as the last live event.
      const min_position = as_of ? undefined : (this.position ?? undefined);
      const runs = await this.runsOf(item, as_of, min_position);
      const chosen = runId ?? runs[0]?.id ?? null;
      if (!chosen) {
        if (generation !== this.generation) return;
        this.none.set(true);
        if (item) void this.loadProcedure(item);
        return;
      }
      const read = await firstValueFrom(this.api.getWithHeaders('/v1/runs/{runId}', {path: {runId: chosen}, query: {as_of}, headers: minPosition(min_position)}));
      const run = read.body;
      // At a past moment the time control's banner names the moment this run was read at, with its journal position.
      if (generation === this.generation) this.time.answeredWith(read.asOf, read.position);
      const projectId = item?.project?.id ?? run.project ?? null;
      const [results, inbox, playbooks, withdrawn] = await Promise.all([
        this.resultsOf(item, run, as_of, min_position),
        this.time.active() || !projectId
          ? Promise.resolve(null)
          : firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, kind: 'approval', project: projectId, limit: 100}})).catch(() => null),
        firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}))
          .then((page) => page.items)
          .catch(() => [] as PlaybookSummary[]),
        // A pinned version that was withdrawn says when and why from its own record (D114); the run shows its fix anyway.
        run.playbook_withdrawn_by ? this.withdrawalOf(run.playbook) : Promise.resolve(null),
      ]);
      if (generation !== this.generation) return;
      const steps = new Set(run.steps.map((one) => one.id));
      const asks: StepAsk[] = (inbox?.items ?? [])
        .filter((one) => one.ref.startsWith('step:') && steps.has(one.ref.slice('step:'.length)))
        .map((one) => ({step: one.ref.slice('step:'.length), kind: 'approval' as const, inbox: one.id, askedAt: one.created_at}));
      const produced = results.filter((one) => one.run === run.id || (!!one.step && steps.has(one.step)));
      const pinned = pinnedPlaybook(run.playbook, playbooks);
      this.announce(this.loaded()?.run ?? null, run);
      this.loaded.set({run, earlier: runs.filter((one) => one.id !== run.id), results: produced, asks, playbook: pinned && withdrawn ? {...pinned, withdrawn} : pinned});
      this.failure.set(null);
    } catch (error) {
      if (generation !== this.generation) return;
      this.failure.set(toApiError(error));
    } finally {
      if (generation === this.generation && this.slowTimer) clearTimeout(this.slowTimer);
    }
  }

  /** When the pinned playbook version was withdrawn, and why: getSchemaVersion of that version; null if it cannot be read. */
  private async withdrawalOf(ref: string | null | undefined): Promise<{on: string | null; reason: AuthoredText | null} | null> {
    const pinned = playbookRef(ref);
    if (!pinned) return null;
    const version = await firstValueFrom(this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: 'playbook', name: pinned.name, version: pinned.version}, query: {namespace: pinned.namespace}})).catch(() => null);
    return version ? {on: version.withdrawn_at ?? null, reason: version.withdraw_reason ?? null} : null;
  }

  /** The run's results: the item's, of the run's steps; a run with no item reads each step's results. */
  private async resultsOf(item: WorkItem | null, run: Run, as_of: string | undefined, min_position: number | undefined): Promise<Result[]> {
    if (item) {
      return firstValueFrom(this.api.get('/v1/results', {query: {item: item.id, limit: 100, as_of}, headers: minPosition(min_position)}))
        .then((page) => page.items)
        .catch(() => [] as Result[]);
    }
    const ids = run.steps.flatMap((one) => one.results ?? []).slice(0, 50);
    const found = await Promise.all(ids.map((resultId) => firstValueFrom(this.api.get('/v1/results/{resultId}', {path: {resultId}, headers: minPosition(min_position)})).catch(() => null)));
    return found.filter((one): one is Result => !!one);
  }

  /** The playbook an item's type follows, for "How a run starts". */
  private async loadProcedure(item: WorkItem): Promise<void> {
    const [types, playbooks] = await Promise.all([
      firstValueFrom(this.api.get('/v1/item-types', {})).catch(() => []),
      firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}))
        .then((page) => page.items)
        .catch(() => [] as PlaybookSummary[]),
    ]);
    const type = types.find((one) => one.key === item.type) ?? null;
    const own = playbookRef(type?.procedure);
    if (own && own.name !== 'single-step') {
      const pinned = pinnedPlaybook(type!.procedure, playbooks);
      this.procedure.set(type!.procedure);
      this.follows.set(pinned ? `It follows ${pinned.title}, version ${pinned.version}.` : null);
      return;
    }
    // A type whose procedure is the single step: the playbook made for its kind of work, when there is one.
    const serving = playbooks.find((one) => one.item_type === item.type && one.name !== 'single-step');
    this.procedure.set(serving?.ref ?? null);
    this.follows.set(serving ? `The playbook for ${(type?.name ?? item.type).toLowerCase()} work is ${serving.title}, version ${serving.version}.` : null);
  }

  /** "Step 6 closed. Step 7 starts.", at most every 10 seconds; changes happen in place, so the words say them. */
  private announce(before: Run | null, after: Run): void {
    if (!before || before.id !== after.id) return;
    const words: string[] = [];
    for (const step of after.steps) {
      const was = before.steps.find((one) => one.id === step.id)?.state;
      if (!was || was === step.state) continue;
      if (step.state === 'done' || step.state === 'skipped') words.push(`Step ${step.number} closed.`);
      else if (step.state === 'running' && was === 'pending') words.push(`Step ${step.number} starts.`);
      else words.push(`Step ${step.number} is ${step.state} now.`);
    }
    const now = Date.now();
    if (!words.length || now - this.lastAnnounced < SLOW_MS) return;
    this.lastAnnounced = now;
    this.announcer.announce(words.join(' '));
  }
}
