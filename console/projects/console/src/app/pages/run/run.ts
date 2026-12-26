import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Clock, Empty, READER_TIME_ZONE, StateChip, timePhrase, type Run, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {pageTitle} from '../../core/page-title';
import {Projects} from '../../core/projects';
import {projectLink} from '../../core/routes';
import {TimeControl} from '../../core/time-control';
import {PageHead} from '../../ui/page-head';
import {TimeControlButton} from '../../ui/time-control';
import {ItemPage} from '../item/item';
import {ItemRun} from '../item/item-run';

/**
 * Any run at /runs/:run (D421): a run with an item renders its item's page with the Run tab current and keeps this
 * address; a run with no item (a coding session's progress run) gets the same Run view under its own header, with
 * the trail Payments › Work, its goal as the title and an identity line that starts with Run, and no tabs.
 */
@Component({
  selector: 'bt-run-page',
  imports: [CopyDetails, Empty, ItemPage, ItemRun, PageHead, StateChip, TimeControlButton],
  template: `
    @if (record(); as run) {
      @if (run.item; as item) {
        <bt-item-page [id]="item" tab="run" [run]="run.id" [step]="step()" />
      } @else {
        <bt-page-head [heading]="run.goal.text" [trail]="trail()" answer="">
          <p identity class="idline">
            <span>Run</span>
            <bt-state-chip group="runs" [state]="run.state" />
            <span>{{ identity() }}</span>
          </p>
          <bt-time-control-button />
        </bt-page-head>
        <bt-item-run [item]="null" [runId]="run.id" [step]="stepNumber()" />
      }
    } @else if (failure(); as failure) {
      <bt-page-head heading="Run not found" answer="" />
      @if (failure.status === 404) {
        <bt-empty heading="Where to look instead">
          <p>No run {{ run() }} in your projects. Check the link; a run’s id never changes.</p>
        </bt-empty>
      } @else if (failure.status === 403) {
        <bt-empty heading="This run’s project is visible to its team only">
          <p>Ask its lead, or an admin, for access. Projects you can see are in the project switcher.</p>
        </bt-empty>
      } @else {
        <bt-empty heading="baton could not load this run">
          <p>Its steps keep running; try again in a moment.</p>
          <button type="button" class="btn" (click)="retry()">Try again</button>
          <bt-copy-details [failure]="failure" />
        </bt-empty>
      }
    } @else {
      <bt-page-head heading="Run" answer="Loading the run…" [busy]="true" />
    }
  `,
})
export class RunPage {
  /** The route's :run. */
  readonly run = input.required<string>();
  /** ?step=8 */
  readonly step = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly time = inject(TimeControl);
  protected readonly record = signal<Run | null>(null);
  protected readonly failure = signal<ApiError | null>(null);

  protected readonly stepNumber = computed(() => {
    const number = Number(this.step());
    return Number.isInteger(number) && number > 0 ? number : null;
  });
  protected readonly trail = computed<Trail>(() => {
    const id = this.record()?.project;
    const project = id ? this.projects.byId(id) : null;
    return project ? [{label: project.name, link: projectLink(project.key)}, {label: 'Work', link: projectLink(project.key, 'work')}] : [];
  });
  /** "Ana Ruiz · started Dec 20": who owns it and when it started. */
  protected readonly identity = computed(() => {
    const run = this.record();
    if (!run) return '';
    return `${run.owner.display_name} · started ${timePhrase(new Date(run.started_at), this.clock.now(), this.zone).replace(/^on /, '')}`;
  });

  constructor() {
    pageTitle(() => (this.record() && !this.record()!.item ? this.record()!.goal.text : null));
    effect(() => {
      const id = this.run();
      this.time.param();
      untracked(() => void this.load(id));
    });
  }

  protected retry(): void {
    void this.load(this.run());
  }

  private async load(id: string): Promise<void> {
    this.failure.set(null);
    try {
      const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: id}, query: {as_of: this.time.param()}}));
      if (this.run() === id) this.record.set(run);
    } catch (error) {
      if (this.run() === id) {
        this.record.set(null);
        this.failure.set(toApiError(error));
      }
    }
  }
}
