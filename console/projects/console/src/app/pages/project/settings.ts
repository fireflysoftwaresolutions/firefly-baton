import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, BusyButton, BusyDialog, FailureLine, Icon, PageHeader, ReasonDialog, SaveBar, Toasts, listOf, saidFor, type Board, type Claim, type Problem, type Project, type ReasonDialogResult, type Said} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {ProjectPageBase} from './project-tabs';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {SettingsTabs} from './settings-tabs';
import {archiveBlockers, settingsChange, zoneWord} from './tabs-model';

type Form = Record<'name' | 'status' | 'priority' | 'tags' | 'time_zone' | 'default_item_type' | 'open_to_take' | 'visibility' | 'ready' | 'in_progress' | 'blocked' | 'in_review', string>;
const LIMITS = ['ready', 'in_progress', 'blocked', 'in_review'] as const;
const LIMIT_LABELS: Record<(typeof LIMITS)[number], string> = {ready: 'Ready', in_progress: 'In progress', blocked: 'Blocked', in_review: 'In review'};
const LABELS: Record<keyof Form, string> = {
  name: 'the name',
  status: 'the status',
  priority: 'the priority',
  tags: 'the tags',
  time_zone: 'the time zone',
  default_item_type: 'the kind of new work items',
  open_to_take: 'whether new plans start open to take',
  visibility: 'who sees it',
  ready: 'the Ready limit',
  in_progress: 'the In progress limit',
  blocked: 'the Blocked limit',
  in_review: 'the In review limit',
};
const ZONES = ['Europe/Madrid', 'Europe/Berlin', 'Europe/London', 'America/New_York', 'UTC'];
const TYPES = [
  {value: 'research', label: 'Research'},
  {value: 'writing', label: 'Writing'},
  {value: 'analysis', label: 'Analysis'},
  {value: 'task', label: 'Task'},
  {value: 'software', label: 'Software'},
];

/**
 * A project's settings (console.md, Project pages): one form on the reading width, maintainers change it and every
 * change is kept with its previous value. Unsaved changes show the save bar. Archiving is refused while work is live
 * (D145), naming each thing; an archived project is read-only until unarchived.
 */
@Component({
  selector: 'bt-project-settings',
  imports: [Banner, BusyButton, BusyDialog, FailureLine, Icon, PageHeader, ProjectUnavailable, SettingsTabs, ReasonDialog, RouterLink, SaveBar],
  styleUrl: '../../../../../baton-ui/src/styles/screens/projects.css',
  template: `
    <header bt-page-header heading="Project settings" [trail]="trail()" [context]="context()" [busy]="!unavailable() && !loaded()"></header>
    @if (!unavailable()) {
      <bt-settings-tabs [project]="key()" current="general" />
    }

    @if (unavailable(); as gone) {
      <bt-project-unavailable [state]="gone" [name]="name()" />
    } @else if (record(); as project) {
      @if (project.archived; as archived) {
        <bt-banner tone="info" icon="archive" [heading]="project.name + ' is archived'">
          “{{ archived.reason.text }}” Unarchiving brings it back as {{ archived.from_status }}, the status it had.
          @if (maintainer()) {
            <button actions type="button" class="btn" (click)="askUnarchive()">Unarchive…</button>
          }
        </bt-banner>
      }
      <form class="form settings" (submit)="$event.preventDefault()">
        <fieldset [disabled]="readOnly()">
          <legend>The project</legend>
          <label class="field">Name<input type="text" [value]="form().name" (input)="set('name', $any($event.target).value)" /></label>
          <div class="row2">
            <label class="field">Status
              <select [value]="form().status" (change)="set('status', $any($event.target).value)">
                @for (one of statuses; track one.value) {
                  <option [value]="one.value" [selected]="one.value === form().status">{{ one.label }}</option>
                }
              </select>
            </label>
            <label class="field">Priority
              <select [value]="form().priority" (change)="set('priority', $any($event.target).value)">
                <option value="high" [selected]="form().priority === 'high'">High</option>
                <option value="normal" [selected]="form().priority === 'normal'">Normal</option>
                <option value="low" [selected]="form().priority === 'low'">Low</option>
              </select>
            </label>
          </div>
          <label class="field">Tags<input type="text" [value]="form().tags" (input)="set('tags', $any($event.target).value)" /><span class="hint">Separate tags with commas</span></label>
        </fieldset>

        <fieldset [disabled]="readOnly()">
          <legend>Dates</legend>
          <label class="field">Time zone
            <select [value]="form().time_zone" (change)="set('time_zone', $any($event.target).value)">
              @for (zone of zones; track zone) {
                <option [value]="zone" [selected]="zone === form().time_zone">{{ zone === 'Europe/Madrid' ? zone + ', the organization’s' : zone }}</option>
              }
            </select>
            <span class="hint">Work is overdue from 00:00 the day after its due date, in {{ zoneWord(form().time_zone) }}. People elsewhere see “due Jan 15 ({{ zoneWord(form().time_zone) }})”.</span>
          </label>
        </fieldset>

        <fieldset [disabled]="readOnly()">
          <legend>Work</legend>
          <label class="field">New work items are
            <select [value]="form().default_item_type" (change)="set('default_item_type', $any($event.target).value)">
              @for (one of types; track one.value) {
                <option [value]="one.value" [selected]="one.value === form().default_item_type">{{ one.label }}</option>
              }
            </select>
          </label>
          <label class="check"><input type="checkbox" [checked]="form().open_to_take === 'yes'" (change)="set('open_to_take', $any($event.target).checked ? 'yes' : 'no')" />New plans start open to take: anyone here takes their unassigned work at once</label>
          <fieldset class="limits-set" [disabled]="readOnly()">
            <legend>Work board limits</legend>
            <p class="hint">A column over its limit warns; it never stops a move.</p>
            <div class="limits">
              @for (state of limitStates; track state) {
                <label class="field">{{ limitLabels[state] }}<input type="number" min="1" max="999" placeholder="None" [value]="form()[state]" (input)="set(state, $any($event.target).value)" /></label>
              }
            </div>
          </fieldset>
        </fieldset>

        <fieldset [disabled]="readOnly()">
          <legend>Who sees it</legend>
          <div class="choice">
            <label class="opt"><input type="radio" name="visibility" [checked]="form().visibility === 'organization'" (change)="set('visibility', 'organization')" /><span>Everyone in {{ organization() }}</span><span class="explain">Anyone in the organization reads it; members of the {{ project.team.name }} team and grants work in it</span></label>
            <label class="opt"><input type="radio" name="visibility" [checked]="form().visibility === 'team'" (change)="set('visibility', 'team')" /><span>Only the {{ project.team.name }} team and grants</span><span class="explain">Everyone else loses access and is told why</span></label>
          </div>
          @if (form().visibility === 'team' && saved()?.visibility !== 'team') {
            <label class="field">Why, shown to the people who lose access<textarea (input)="visibilityReason.set($any($event.target).value)"></textarea><span class="counter" [attr.data-short]="visibilityReason().trim().length < 10">{{ visibilityReason().trim().length < 10 ? 10 - visibilityReason().trim().length + ' more characters' : 500 - visibilityReason().trim().length + ' left' }}</span></label>
          }
          <dl class="facts">
            <dt>Owning team</dt>
            <dd>{{ project.team.name }}{{ leads() ? ', led by ' + leads() : '' }}</dd>
            <dt>Project policy</dt>
            <dd><a [routerLink]="link('settings', 'claim-rules')">Open the claim rules</a>; changing it asks you to sign in again</dd>
          </dl>
        </fieldset>

        @if (maintainer() && !project.archived) {
          <fieldset class="danger-zone">
            <legend>Archive</legend>
            <p class="muted">Archiving keeps everything and makes it read-only: no new claims, moves or take requests. It waits until no claim, lock or run is live here.</p>
            <div><button class="btn" type="button" (click)="askArchive()">Archive {{ project.name }}…</button></div>
          </fieldset>
        }
      </form>

      @if (change(); as change) {
        <div class="savebar" btSaveBar role="region" aria-label="Unsaved changes">
          <span class="grow">{{ change }}</span>
          @if (saveError(); as error) {
            <span class="field"><span class="error"><bt-icon name="circle-x" /><bt-failure-line quiet [said]="error" /></span></span>
          }
          <!-- The other way out of the change waits while Save changes works, which keeps focus (Busy buttons). -->
          <button class="btn" type="button" [disabled]="saveBusy()" (click)="discard()">Discard</button>
          <button class="btn primary" type="button" [disabled]="form().visibility === 'team' && saved()?.visibility !== 'team' && visibilityReason().trim().length < 10" [btBusy]="saveBusy()" (click)="save()">{{ saveBusy() ? 'Saving…' : 'Save changes' }}</button>
        </div>
      }
    }

    <dialog #archive aria-labelledby="ar-t" [btBusy]="archiveBusy()" (close)="archiveRefusal.set(null)">
      <form class="dlg" novalidate (submit)="sendArchive($event)">
        <h1 id="ar-t">Archive {{ name() }}?</h1>
        @if (archiveRefusal(); as lines) {
          <bt-banner tone="warning" live="alert" [heading]="'Not yet: ' + (lines.length === 1 ? '1 thing is' : lines.length + ' things are') + ' live here'">Archiving waits until each of them ends, so nobody is cut off mid-work.</bt-banner>
          <ul class="consequences">
            @for (line of lines; track line) {
              <li>{{ line }}</li>
            }
          </ul>
          <p class="muted">Ask them to finish or hand over, or end the run from its page. Then archive with a reason.</p>
          <div class="actions">
            <button class="btn" type="button" (click)="archiveDialog().nativeElement.close()">Close</button>
            <a class="btn" [routerLink]="link('live')">Open Live</a>
          </div>
        } @else {
          <ul class="consequences">
            <li>Everything stays, read-only: no new claims, moves or take requests.</li>
            <li>Open take requests and pending handoffs are withdrawn, with your reason.</li>
          </ul>
          <label class="field">Why<textarea autofocus (input)="archiveReason.set($any($event.target).value)"></textarea><span class="counter" [attr.data-short]="archiveReason().trim().length < 10">{{ archiveReason().trim().length < 10 ? 10 - archiveReason().trim().length + ' more characters' : 500 - archiveReason().trim().length + ' left' }}</span></label>
          @if (archiveError(); as error) {
            <p class="field"><span class="error"><bt-icon name="circle-x" /><bt-failure-line [said]="error" /></span></p>
          }
          <div class="actions">
            <button class="btn" type="button" [disabled]="archiveBusy()" (click)="archiveDialog().nativeElement.close()">Keep it active</button>
            <button class="btn danger" type="submit" [disabled]="archiveReason().trim().length < 10" [btBusy]="archiveBusy()">{{ archiveBusy() ? 'Archiving…' : 'Archive the project' }}</button>
          </div>
        }
      </form>
    </dialog>

    @if (unarchiving()) {
      <bt-reason-dialog
        #unarchive
        [heading]="'Unarchive ' + name() + '?'"
        reasonLabel="Why"
        safeLabel="Keep it archived"
        actionLabel="Unarchive"
        tone="primary"
        [busy]="unarchiveBusy()"
        (confirmed)="sendUnarchive($event)"
        (closed)="unarchiving.set(false)"
      >
        <ul class="consequences">
          <li>It is active again, the status it had.</li>
          <li>Claims, moves and take requests work again; withdrawn requests stay withdrawn.</li>
        </ul>
      </bt-reason-dialog>
    }
  `,
})
export class ProjectSettingsPage extends ProjectPageBase {
  private readonly api = inject(BatonApi);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  protected readonly saved = signal<Form | null>(null);
  protected readonly form = signal<Form>(this.empty());
  private readonly limitsVersion = signal<number | null>(null);
  protected readonly loaded = computed(() => !!this.saved());
  /** Each action waits for baton on its own: archiving never labels a pending save bar Saving…, nor the reverse. */
  protected readonly saveBusy = signal(false);
  protected readonly archiveBusy = signal(false);
  protected readonly unarchiveBusy = signal(false);
  protected readonly saveError = signal<string | Said | null>(null);
  protected readonly visibilityReason = signal('');
  protected readonly archiveReason = signal('');
  protected readonly archiveError = signal<string | Said | null>(null);
  protected readonly archiveRefusal = signal<string[] | null>(null);
  protected readonly unarchiving = signal(false);
  protected readonly archiveDialog = viewChild.required<ElementRef<HTMLDialogElement>>('archive');
  private readonly unarchiveDialog = viewChild<ReasonDialog>('unarchive');
  protected readonly zones = ZONES;
  protected readonly types = TYPES;
  protected readonly limitStates = LIMITS;
  protected readonly limitLabels = LIMIT_LABELS;
  protected readonly zoneWord = zoneWord;
  protected readonly statuses = [
    {value: 'active', label: 'Active'},
    {value: 'paused', label: 'Paused'},
    {value: 'blocked', label: 'Blocked'},
    {value: 'done', label: 'Done'},
  ];

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'the organization');
  protected readonly leads = computed(() => listOf((this.record()?.team_leads ?? []).map((one) => one.display_name)));
  protected readonly readOnly = computed(() => !this.maintainer() || !!this.record()?.archived);
  protected readonly change = computed(() => {
    const saved = this.saved();
    return saved && !this.readOnly() ? settingsChange(saved, this.form(), LABELS) : null;
  });
  protected readonly context = computed(() => {
    const project = this.record();
    const gone = this.unavailableContext();
    if (gone) return gone;
    if (!project) return 'Loading the settings…';
    if (project.archived) return `Archived on ${new Date(project.archived.at).toLocaleDateString('en-US', {month: 'short', day: 'numeric'})} by ${project.archived.by.member?.display_name ?? 'someone'}; settings are read-only`;
    const leads = this.record()?.team_leads ?? [];
    if (!this.maintainer()) return leads.length === 1 ? `${this.leads()}, its maintainer, changes these` : leads.length ? `${this.leads()}, its maintainers, change these` : 'Its maintainers change these';
    return 'Maintainers change these; every change is kept with its previous value';
  });

  constructor() {
    super();
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project));
    });
  }

  private empty(): Form {
    return {name: '', status: 'active', priority: 'normal', tags: '', time_zone: 'Europe/Madrid', default_item_type: 'research', open_to_take: 'no', visibility: 'organization', ready: '', in_progress: '', blocked: '', in_review: ''};
  }

  private async load(summary: Project): Promise<void> {
    const [project, board] = await Promise.all([
      firstValueFrom(this.api.get('/v1/projects/{projectId}', {path: {projectId: summary.id}})).catch(() => summary),
      firstValueFrom(this.api.get('/v1/board', {query: {project: summary.id}})).catch(() => null as Board | null),
    ]);
    const limit = (state: string) => String(board?.columns.find((column) => column.state === state)?.limit ?? '');
    const form: Form = {
      name: project.name,
      status: project.status === 'archived' ? (project.archived?.from_status ?? 'active') : project.status,
      priority: project.priority,
      tags: project.tags.join(', '),
      time_zone: project.time_zone ?? 'Europe/Madrid',
      default_item_type: project.default_item_type ?? 'research',
      open_to_take: project.open_to_take_default ? 'yes' : 'no',
      visibility: project.visibility,
      ready: limit('ready'),
      in_progress: limit('in_progress'),
      blocked: limit('blocked'),
      in_review: limit('in_review'),
    };
    this.limitsVersion.set(board?.limits_version ?? null);
    this.saved.set(form);
    this.form.set(form);
  }

  protected set(key: keyof Form, value: string): void {
    this.form.update((now) => ({...now, [key]: value}));
  }

  protected discard(): void {
    const saved = this.saved();
    if (saved) this.form.set(saved);
    this.saveError.set(null);
  }

  protected async save(): Promise<void> {
    const project = this.record();
    const saved = this.saved();
    if (!project || !saved) return;
    const form = this.form();
    const changed = (key: keyof Form) => saved[key] !== form[key];
    this.saveBusy.set(true);
    this.saveError.set(null);
    try {
      const update: Record<string, unknown> = {};
      if (changed('name')) update['name'] = form.name.trim();
      if (changed('status')) update['status'] = form.status;
      if (changed('priority')) update['priority'] = form.priority;
      if (changed('tags')) update['tags'] = form.tags.split(',').map((tag) => tag.trim()).filter(Boolean);
      if (changed('time_zone')) update['time_zone'] = form.time_zone;
      if (changed('default_item_type')) update['default_item_type'] = form.default_item_type;
      if (changed('open_to_take')) update['open_to_take_default'] = form.open_to_take === 'yes';
      if (changed('visibility')) {
        update['visibility'] = form.visibility;
        if (form.visibility === 'team') update['reason'] = this.visibilityReason().trim();
      }
      if (Object.keys(update).length) await firstValueFrom(this.api.patch('/v1/projects/{projectId}', {path: {projectId: project.id}, body: update, ifMatch: project.version, idempotencyKey: newIdempotencyKey()}));
      if (LIMITS.some((state) => changed(state))) {
        const columns = LIMITS.filter((state) => form[state]).map((state) => ({state, limit: Number(form[state])}));
        await firstValueFrom(this.api.put('/v1/board/limits', {query: {project: project.id}, body: {columns, ...(this.limitsVersion() ? {base_version: this.limitsVersion()!} : {})}, idempotencyKey: newIdempotencyKey()}));
      }
      this.toasts.show(`Saved. ${settingsChange(saved, form, LABELS)?.replace(/^You changed /, 'Changed ').replace(/\.$/, '') ?? 'Nothing changed'}; each change is kept with its previous value.`);
      this.saved.set(form);
      await this.projects.load();
    } catch (error) {
      this.saveError.set(this.failed(error));
    } finally {
      this.saveBusy.set(false);
    }
  }

  protected askArchive(): void {
    this.archiveReason.set('');
    this.archiveError.set(null);
    this.archiveRefusal.set(null);
    this.archiveDialog().nativeElement.showModal();
  }

  /** Archiving answers 409 work-in-flight while claims, locks or runs are live: the dialog names each of them. */
  protected async sendArchive(event: Event): Promise<void> {
    event.preventDefault();
    const project = this.record();
    if (!project || this.archiveReason().trim().length < 10) return;
    this.archiveBusy.set(true);
    try {
      await firstValueFrom(this.api.post('/v1/projects/{projectId}:archive', {path: {projectId: project.id}, body: {reason: this.archiveReason().trim()}, idempotencyKey: newIdempotencyKey()}));
      this.archiveDialog().nativeElement.close();
      this.toasts.show(`Archived ${project.name}. It is read-only, with its history kept.`);
      await this.projects.load();
    } catch (error) {
      const failure = toApiError(error);
      const problem = failure.problem as (Problem & {blocking?: {claims?: string[]; locks?: string[]; runs?: string[]}}) | null;
      if (failure.status === 409 && problem?.blocking) this.archiveRefusal.set(await this.namesOf(project, problem.blocking));
      else this.archiveError.set(this.failed(error));
    } finally {
      this.archiveBusy.set(false);
    }
  }

  /** The names of what is live: each claim with its holder, each locked item with its holder, each run with its step. */
  private async namesOf(project: Project, blocking: {claims?: string[]; locks?: string[]; runs?: string[]}): Promise<string[]> {
    const claims = await firstValueFrom(this.api.get('/v1/claims', {query: {project: project.id, limit: 200}}))
      .then((page) => page.items)
      .catch(() => [] as Claim[]);
    const locks = new Map<string, {title: string; holder: string | null}>();
    const runs = new Map<string, {title: string; step: string | null}>();
    const title = async (itemId: string) => firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId}})).catch(() => null);
    await Promise.all([
      ...(blocking.locks ?? []).map(async (id) => {
        const item = await title(id);
        locks.set(id, {title: item?.title ?? id, holder: item?.lock?.holder?.display_name ?? null});
      }),
      ...(blocking.runs ?? []).map(async (id) => {
        const run = await firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: id}})).catch(() => null);
        const item = run?.item ? await title(run.item) : null;
        const running = run?.steps.find((step) => step.state === 'running');
        runs.set(id, {title: item?.title ?? id, step: running && run ? `step ${running.number} of ${run.steps.length}` : null});
      }),
    ]);
    return archiveBlockers(blocking, claims, locks, runs);
  }

  protected askUnarchive(): void {
    this.unarchiving.set(true);
    afterNextRender(() => this.unarchiveDialog()?.open(), {injector: this.injector});
  }

  protected async sendUnarchive(result: ReasonDialogResult): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.unarchiveBusy.set(true);
    try {
      await firstValueFrom(this.api.post('/v1/projects/{projectId}:unarchive', {path: {projectId: project.id}, body: {reason: result.reason}, idempotencyKey: newIdempotencyKey()}));
      this.unarchiveDialog()?.close();
      this.toasts.show(`Unarchived. ${project.name} is active.`);
      await this.projects.load();
    } finally {
      this.unarchiveBusy.set(false);
    }
  }

  private failed(error: unknown): Said {
    return saidFor(toApiError(error), 'baton did not answer, so nothing changed. Try again in a moment.', {project: this.name()});
  }
}
