import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {BusyButton, CopyDetails, Banner, Command, FailureLine, Icon, Meter, PageHeader, ReasonDialog, Rows, Sheet, Skeleton, StateChip, Toasts, count, saidFor, type Milestone, type ReasonDialogResult, type Said} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ProjectPageBase} from './project-tabs';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {WorkTabs} from '../work/work-tabs';
import {dateWords, dueWords, milestonesContext, zoneWord} from './tabs-model';

const STATE_WORDS: Record<string, string> = {backlog: 'in the backlog', ready: 'ready', in_progress: 'in progress', blocked: 'blocked', in_review: 'in review'};

/**
 * A project's milestones (console.md, Project pages): what it aims at, by when, and whether it is on track. One row
 * list with a meter each; a milestone opens its sheet; maintainers add one and close one, with a reason that names
 * the open items when some are still open.
 */
@Component({
  selector: 'bt-project-milestones',
  imports: [BusyButton, CopyDetails, Banner, Command, FailureLine, Icon, Meter, PageHeader, ProjectUnavailable, WorkTabs, ReasonDialog, RouterLink, Rows, Sheet, Skeleton, StateChip],
  styleUrl: '../../../../../baton-ui/src/styles/screens/projects.css',
  template: `
    <header bt-page-header heading="Work" [trail]="trail()" [context]="context()" [busy]="!unavailable() && !list() && !failure()">
      @if (maintainer() && !archived() && list()) {
        <button class="btn primary" type="button" (click)="openAdd()">Add a milestone</button>
      }
    </header>
    @if (!unavailable()) {
      <bt-work-tabs [project]="key()" current="milestones" />
    }

    @if (unavailable(); as gone) {
      <bt-project-unavailable [state]="gone" [name]="name()" />
    } @else if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="'baton could not load the milestones of ' + name()">
        Nothing changed. Try again in a moment.
        <button actions type="button" class="btn" (click)="reload()">Try again</button>
        <bt-copy-details actions [failure]="failure" />
      </bt-banner>
    } @else if (list(); as list) {
      @if (list.length) {
        <section class="card list ms-list" aria-label="Milestones">
          <div class="row-head" aria-hidden="true"><span>Milestone</span><span>State</span><span>Due</span><span>Items</span><span>Overdue</span></div>
          <div class="row-list lined" btRows>
            @for (one of list; track one.id) {
              <div class="row-item" [class.is-read]="one.state !== 'open'" [class.is-selected]="open()?.id === one.id">
                <span class="cell"><bt-icon name="milestone" /><button class="row-link" type="button" (click)="open.set(one)">{{ one.name }}</button></span>
                <span class="cell" data-label="State"><bt-state-chip [group]="one.state === 'open' ? 'projects' : 'items'" [state]="one.state === 'open' ? 'active' : one.state" [label]="one.state === 'open' ? 'Open' : one.state === 'done' ? 'Done' : 'Canceled'" /></span>
                <span class="cell" data-label="Due"><span class="trunc">{{ due(one) }}</span></span>
                <span class="cell" data-label="Items">
                  @if (one.state === 'open') {
                    <bt-meter [done]="one.items_done" [total]="one.items_total" />
                  } @else {
                    <span class="trunc">{{ one.items_done }} of {{ one.items_total }} done</span>
                  }
                </span>
                <span class="cell" data-label="Overdue" [class.warn-text]="one.overdue_items > 0" [class.quiet]="!one.overdue_items">
                  @if (one.overdue_items) {
                    <bt-icon name="calendar-clock" class="inherit" /><span class="trunc">{{ one.overdue_items }} overdue</span>
                  } @else {
                    <span class="trunc">None</span>
                  }
                </span>
              </div>
            }
          </div>
        </section>
      } @else {
        <section class="empty" aria-labelledby="ms-none">
          <h2 id="ms-none">Add what the project aims at</h2>
          <p>A milestone is a target with an optional date, such as a proposal to the pricing board or a public launch. Work items and plans name one, and baton counts what is done of it.</p>
          <bt-command [command]="'baton milestone add &quot;Pricing proposal&quot; --project ' + key()" />
        </section>
      }
    } @else {
      <section class="card list ms-list" btSkeleton aria-label="Loading the milestones">
        <div class="row-list lined">
          @for (row of [1, 2]; track row) {
            <div class="row-item"><span class="cell"><span class="trunc">A milestone</span></span><span class="cell"><span class="chip">Open</span></span><span class="cell"><span class="trunc">Jan 15</span></span><span class="cell"><span class="trunc">6 of 11 done</span></span><span class="cell"><span class="trunc">None</span></span></div>
          }
        </div>
      </section>
    }

    <bt-sheet [open]="!!open()" (closed)="open.set(null)">
      <span sheet-mark class="kind-tile" aria-hidden="true"><bt-icon name="milestone" /></span>
      <span sheet-title>{{ open()?.name ?? 'Milestone' }}</span>
      @if (open(); as one) {
        <p sheet-context class="context">{{ one.due_date ? 'Due ' + dateWords(one.due_date) + ', at 00:00 the next day in ' + zoneWord(projectZone()) : 'No due date' }}</p>
      }
      @if (open(); as one) {
        <section aria-labelledby="ms-stands">
          <h3 id="ms-stands">Where it stands</h3>
          <bt-meter [done]="one.items_done" [total]="one.items_total" />
          <dl class="facts">
            <dt>Open</dt>
            <dd>{{ openWords(one) }}</dd>
            <dt>Overdue</dt>
            <dd [class.warn-text]="one.overdue_items > 0">{{ one.overdue_items ? count(one.overdue_items, 'item') : 'Nothing' }}</dd>
          </dl>
        </section>
        <section aria-labelledby="ms-what">
          <h3 id="ms-what">What it is</h3>
          @if (one.description?.text; as text) {
            <p dir="auto">{{ text }}</p>
            <p class="byline">{{ one.description?.author?.display_name ?? 'Someone outside baton' }}</p>
          } @else {
            <p class="muted">Nobody wrote what it is yet.</p>
          }
        </section>
      }
      <a sheet-actions class="btn quiet" [routerLink]="link('work')" [queryParams]="{milestone: open()?.id}">Its work on the board</a>
      @if (maintainer() && !archived() && open()?.state === 'open') {
        <button sheet-actions class="btn" type="button" (click)="askClose(open()!)">Close milestone…</button>
      }
    </bt-sheet>

    <dialog #add aria-labelledby="ms-add-t" (close)="addError.set(null)">
      <form class="dlg" novalidate (submit)="create($event)">
        <h1 id="ms-add-t">Add a milestone to {{ name() }}</h1>
        <label class="field">Name<input #nameField type="text" required maxlength="100" autofocus /></label>
        <label class="field">Due date, optional<input #dueField type="date" /><span class="hint">Due at 00:00 the next day in {{ zoneWord(projectZone()) }}, the project’s time zone</span></label>
        <label class="field">What it is, optional<textarea #whatField></textarea></label>
        @if (addError(); as error) {
          <p class="field"><span class="error"><bt-icon name="circle-x" /><bt-failure-line [said]="error" /></span></p>
        }
        <div class="actions">
          <button class="btn" type="button" (click)="addDialog().nativeElement.close()">Cancel</button>
          <button class="btn primary" type="submit" [btBusy]="busy()">{{ busy() ? 'Adding…' : 'Add milestone' }}</button>
        </div>
      </form>
    </dialog>

    @if (closing(); as one) {
      <bt-reason-dialog
        #reason
        [heading]="'Close ' + one.name + ' with ' + count(openCount(one), 'item') + ' still open?'"
        reasonLabel="Why, naming the open items"
        safeLabel="Keep it open"
        actionLabel="Close milestone"
        tone="primary"
        [busy]="busy()"
        [error]="closeError()"
        (confirmed)="close(one, $event)"
        (closed)="closing.set(null)"
      >
        <ul class="consequences">
          <li>The {{ count(openCount(one), 'open item') }} keep their state and keep naming the milestone.</li>
          <li>Its watchers are told, with your reason.</li>
        </ul>
      </bt-reason-dialog>
    }
  `,
})
export class ProjectMilestonesPage extends ProjectPageBase {
  private readonly api = inject(BatonApi);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  protected readonly list = signal<readonly Milestone[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly open = signal<Milestone | null>(null);
  protected readonly closing = signal<Milestone | null>(null);
  protected readonly busy = signal(false);
  protected readonly addError = signal<string | Said | null>(null);
  protected readonly closeError = signal<Said | null>(null);
  protected readonly addDialog = viewChild.required<ElementRef<HTMLDialogElement>>('add');
  private readonly nameField = viewChild.required<ElementRef<HTMLInputElement>>('nameField');
  private readonly dueField = viewChild.required<ElementRef<HTMLInputElement>>('dueField');
  private readonly whatField = viewChild.required<ElementRef<HTMLTextAreaElement>>('whatField');
  private readonly reasonDialog = viewChild<ReasonDialog>('reason');
  protected readonly count = count;
  protected readonly dateWords = dateWords;
  protected readonly zoneWord = zoneWord;

  protected readonly context = computed(() => {
    const gone = this.unavailableContext();
    if (gone) return gone;
    const list = this.list();
    if (this.failure()) return 'The milestones could not load';
    if (!list) return 'Loading the milestones…';
    return milestonesContext(list, this.clock.now(), this.zone, this.projectZone());
  });

  constructor() {
    super();
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project.id));
    });
  }

  protected reload(): void {
    const project = this.record();
    if (project) void this.load(project.id);
  }

  private async load(projectId: string): Promise<void> {
    this.failure.set(null);
    try {
      const page = await firstValueFrom(this.api.get('/v1/projects/{projectId}/milestones', {path: {projectId}}));
      // Open ones by due date, then the closed ones.
      this.list.set([...page.items].sort((a, b) => Number(a.state !== 'open') - Number(b.state !== 'open') || (a.due_date ?? '9999').localeCompare(b.due_date ?? '9999') || a.name.localeCompare(b.name)));
      const open = this.open();
      if (open) this.open.set(page.items.find((one) => one.id === open.id) ?? null);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected due(one: Milestone): string {
    if (one.state !== 'open') return one.closed_at ? `${one.due_date ? dateWords(one.due_date) : 'No date'}, closed ${dateWords(one.closed_at.slice(0, 10))}` : 'Closed';
    return one.due_date ? dueWords(one.due_date, this.clock.now(), this.zone, this.projectZone()) : 'No due date';
  }

  protected openCount(one: Milestone): number {
    return Object.values(one.open_by_state ?? {}).reduce((sum, value) => sum + (value ?? 0), 0);
  }

  protected openWords(one: Milestone): string {
    const parts = Object.entries(one.open_by_state ?? {})
      .filter(([, amount]) => amount)
      .map(([state, amount]) => `${amount} ${STATE_WORDS[state] ?? state}`);
    return parts.length ? parts.join(', ') : 'Nothing open';
  }

  protected openAdd(): void {
    this.nameField().nativeElement.value = '';
    this.dueField().nativeElement.value = '';
    this.whatField().nativeElement.value = '';
    this.addDialog().nativeElement.showModal();
  }

  protected async create(event: Event): Promise<void> {
    event.preventDefault();
    const project = this.record();
    const name = this.nameField().nativeElement.value.trim();
    if (!project) return;
    if (!name) {
      this.addError.set('Name the milestone.');
      return;
    }
    this.busy.set(true);
    try {
      const body = {name, ...(this.dueField().nativeElement.value ? {due_date: this.dueField().nativeElement.value} : {}), ...(this.whatField().nativeElement.value.trim() ? {description: this.whatField().nativeElement.value.trim()} : {})};
      await firstValueFrom(this.api.post('/v1/projects/{projectId}/milestones', {path: {projectId: project.id}, body, idempotencyKey: newIdempotencyKey()}));
      this.addDialog().nativeElement.close();
      this.toasts.show(`Added ${name}.`);
      await this.load(project.id);
    } catch (error) {
      this.addError.set(this.failed(error));
    } finally {
      this.busy.set(false);
    }
  }

  /** Closing with nothing open needs no reason; with open items, the dialog asks one that names them. */
  protected askClose(one: Milestone): void {
    if (!this.openCount(one)) {
      void this.close(one, {reason: '', confirmed: true});
      return;
    }
    this.closeError.set(null);
    this.closing.set(one);
    afterNextRender(() => this.reasonDialog()?.open(), {injector: this.injector});
  }

  protected async close(one: Milestone, result: ReasonDialogResult): Promise<void> {
    this.busy.set(true);
    try {
      await firstValueFrom(this.api.post('/v1/milestones/{milestoneId}/transitions', {path: {milestoneId: one.id}, body: {event: 'close', ...(result.reason ? {reason: result.reason} : {}), base_version: one.version}, idempotencyKey: newIdempotencyKey()}));
      this.reasonDialog()?.close();
      this.toasts.show(`Closed ${one.name}. Its watchers are told.`);
      this.reload();
    } catch (error) {
      this.closeError.set(this.failed(error));
    } finally {
      this.busy.set(false);
    }
  }

  private failed(error: unknown): Said {
    return saidFor(toApiError(error), 'baton did not answer, so nothing changed. Try again in a moment.', {project: this.name()});
  }
}
