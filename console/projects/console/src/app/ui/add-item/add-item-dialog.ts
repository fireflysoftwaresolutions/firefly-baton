import {NgTemplateOutlet} from '@angular/common';
import {Component, DestroyRef, ElementRef, Injector, ViewEncapsulation, afterNextRender, computed, inject, input, output, signal, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {
  BusyButton,
  BusyDialog,
  CopyDetails,
  AssigneePicker,
  Banner,
  FailureLine,
  Icon,
  saidFor,
  teamName,
  type Agent,
  type ItemType,
  type Milestone,
  type PickOption,
  type Plan,
  type Project,
  type WorkItem,
  type Said,
} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {shortDate} from '../../pages/work/work-model';
import {canDo} from '../../pages/teams/teams-model';
import {
  accountableLine,
  addedToast,
  controlOf,
  createBody,
  dateHint,
  filled,
  keptValues,
  kindGroups,
  kindHint,
  mayAddTo,
  missingMessage,
  moreLabel,
  newParts,
  openingKind,
  partsOf,
  templateWords,
  whoHint,
  type TemplatePart,
  type TemplateWords,
  type WhoChoice,
} from './add-item-model';

/** What the page under the dialog needs once the item is added: the item, the toast's words, and where it went. */
export interface AddedItem {
  readonly item: WorkItem;
  readonly toast: string;
  readonly state: 'ready' | 'backlog';
}

const NOBODY: WhoChoice = {kind: 'nobody'};
const WORK_PLANS: ReadonlySet<Plan['kind']> = new Set(['plan', 'spec', 'spike', 'bugfix']);

let next = 0;

/**
 * Add work item (console.md, D186): a modal dialog that creates one work item and never edits one. The order of the
 * form is the order of the decision: the kind of work, what it is (its title and its template's required parts,
 * the optional ones folded), who does it, and where it goes (plan, milestone, priority, Ready or Backlog). Leaving
 * with anything typed asks first; a refusal shows at the field it names, and what was typed is kept.
 */
@Component({
  selector: 'bt-add-item-dialog',
  imports: [BusyButton, BusyDialog, CopyDetails, AssigneePicker, Banner, FailureLine, Icon, NgTemplateOutlet],
  templateUrl: './add-item-dialog.html',
  // Every rule is scoped by .add-item; the picker's button is styled as this form's field.
  styleUrl: './add-item-dialog.css',
  encapsulation: ViewEncapsulation.None,
})
export class AddItemDialog {
  /** The project it adds to; null asks for one (My work). */
  readonly project = input<Project | null>(null);
  readonly added = output<AddedItem>();

  private readonly api = inject(BatonApi);
  private readonly directory = inject(Directory);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly injector = inject(Injector);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly id = `bt-add-${next++}`;
  protected readonly types = signal<readonly ItemType[] | null>(null);
  protected readonly typesFailed = signal<ApiError | null>(null);
  private readonly words = signal<ReadonlyMap<string, TemplateWords>>(new Map());
  protected readonly plans = signal<readonly Plan[]>([]);
  protected readonly milestones = signal<readonly Milestone[]>([]);
  private readonly grantees = signal<readonly {id: string; display_name: string}[]>([]);

  protected readonly chosenProject = signal<string | null>(null);
  protected readonly kind = signal<string | null>(null);
  /** The template version the form follows: the type as it was read when the kind was chosen. */
  protected readonly following = signal<ItemType | null>(null);
  protected readonly title = signal('');
  protected readonly values = signal<ReadonlyMap<string, string | boolean>>(new Map());
  protected readonly touched = signal<ReadonlySet<string>>(new Set());
  protected readonly who = signal<WhoChoice>(NOBODY);
  protected readonly plan = signal<string | null>(null);
  protected readonly milestone = signal<string | null>(null);
  protected readonly priority = signal<'high' | 'normal' | 'low'>('normal');
  protected readonly state = signal<'ready' | 'backlog'>('ready');
  protected readonly moreOpen = signal(false);
  protected readonly refusals = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly failure = signal<string | Said | null>(null);
  protected readonly busy = signal(false);
  protected readonly confirming = signal(false);
  protected readonly templateChange = signal<{name: string; version: number} | null>(null);
  protected readonly marked = signal<ReadonlySet<string>>(new Set());
  private attempt: {key: string; body: string} | null = null;

  protected readonly fixedProject = computed(() => this.project());
  protected readonly writable = computed(() =>
    this.projects.all().filter((one) => one.your_role !== 'viewer' && one.status !== 'archived' && !one.archived),
  );
  protected readonly target = computed<Project | null>(() => this.fixedProject() ?? this.writable().find((one) => one.id === this.chosenProject()) ?? null);
  protected readonly heading = computed(() => (this.target() ? `Add work item to ${this.target()!.name}` : 'Add work item'));
  protected readonly groups = computed(() => kindGroups(this.types() ?? [], this.session.me()?.organization.name ?? 'Your organization'));
  protected readonly type = computed(() => this.following() ?? null);
  protected readonly parts = computed(() => {
    const type = this.type();
    return type ? partsOf(type) : {required: [], optional: []};
  });
  protected readonly hint = computed(() => {
    const type = this.type();
    return type ? kindHint(type, this.words().get(type.template) ?? null) : '';
  });
  protected readonly more = computed(() => {
    const type = this.type();
    return type && this.parts().optional.length ? moreLabel(type, this.parts().optional) : null;
  });
  protected readonly dateHint = computed(() => dateHint(this.target()?.time_zone));

  private readonly reader = computed(() => this.session.me()?.member ?? null);
  /** The plans the reader may add work to (their owner, a maintainer or an admin, R26.9). */
  protected readonly planChoices = computed(() => {
    const reader = this.reader()?.id ?? null;
    const maintainer = this.target()?.your_role === 'maintainer';
    return this.plans().filter((plan) => WORK_PLANS.has(plan.kind ?? 'plan') && plan.state !== 'superseded' && mayAddTo(plan, reader, maintainer, this.session.isAdmin()));
  });
  protected readonly chosenPlan = computed(() => this.planChoices().find((plan) => plan.id === this.plan()) ?? null);
  protected readonly accountable = computed(() => accountableLine(this.chosenPlan()));
  protected readonly openMilestones = computed(() => this.milestones().filter((one) => one.state === 'open'));
  protected readonly whoWords = computed(() => whoHint(this.who(), this.target()?.name ?? 'the project'));
  protected readonly whoLabel = computed(() => (this.who().kind === 'nobody' ? 'Nobody yet' : (this.who() as {name: string}).name));
  protected readonly milestoneLabel = (one: Milestone) => (one.due_date ? `${one.name}, ${shortDate(one.due_date)}` : one.name);

  /** Who may do it: the reader first ("You"), the project's people by name, its team, then their agents. */
  protected readonly pickOptions = computed<PickOption[]>(() => {
    const project = this.target();
    const reader = this.reader();
    const team = project ? this.directory.teams().find((one) => one.id === project.team.id) : undefined;
    const people = new Map<string, string>();
    for (const one of team?.members ?? []) people.set(one.member.id, one.member.display_name);
    for (const one of this.grantees()) people.set(one.id, one.display_name);
    if (reader) people.set(reader.id, reader.display_name);
    const members = this.directory.memberById();
    const person = (id: string, name: string): PickOption => {
      const member = members.get(id);
      const until = member?.availability?.away ? member.availability.until : null;
      const can = member?.capabilities?.length ? canDo(member.capabilities) : null;
      return {
        key: `person:${id}`,
        group: 'person',
        name,
        sub: id === reader?.id ? (can ? `You. ${can}` : 'You') : can,
        away: member?.availability?.away ? (until ? `Away until ${shortDate(until)}` : 'Away') : null,
        write: {member: id},
      };
    };
    const others = [...people].filter(([id]) => id !== reader?.id).sort((a, b) => a[1].localeCompare(b[1]));
    const options: PickOption[] = [...(reader ? [person(reader.id, reader.display_name)] : []), ...others.map(([id, name]) => person(id, name))];
    if (team) options.push({key: `team:${team.id}`, group: 'team', name: teamName(team.name), sub: `${team.members?.length ?? 0} members; the first to take it holds it`, write: {team: team.id}});
    const agents = this.directory
      .agents()
      .filter((agent: Agent) => !!agent.member && people.has(agent.member.id))
      .map((agent: Agent) => {
        const owner = agent.member!.display_name;
        return {
          key: `agent:${agent.id}`,
          group: 'agent' as const,
          name: `${owner} · ${agent.label}`,
          person: owner,
          agent: agent.label,
          sub: agent.capabilities?.length ? canDo(agent.capabilities) : null,
          write: {agent: agent.id},
        };
      })
      .sort((a, b) => a.name.localeCompare(b.name));
    return [...options, ...agents];
  });
  protected readonly chosenKey = computed(() => {
    const who = this.who();
    if (who.kind === 'me' || who.kind === 'person') return `person:${who.member}`;
    if (who.kind === 'team') return `team:${who.team}`;
    if (who.kind === 'agent') return `agent:${who.agent}`;
    return null;
  });

  /** Whatever the reader typed, which leaving would lose. */
  protected readonly dirty = computed(() => filled(this.title()) || [...this.values().values()].some(filled));
  protected readonly missing = computed(() => {
    const out = new Map<string, string>();
    const type = this.type();
    if (!this.title().trim()) out.set('title', 'Write a title.');
    if (type) for (const part of this.parts().required) if (!filled(this.values().get(part.key))) out.set(part.key, missingMessage(part, type));
    return out;
  });
  protected readonly ready = computed(() => !!this.target() && !!this.type() && this.missing().size === 0 && this.title().trim().length <= 200);

  constructor() {
    const live = inject(LiveStream)
      .on('item_type.')
      .subscribe(() => {
        if (this.isOpen) void this.refreshTypes();
      });
    inject(DestroyRef).onDestroy(() => live.unsubscribe());
  }

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  /** Opens the dialog on a fresh form and reads what it offers. */
  open(): void {
    this.reset();
    const fallback = this.writable().find((one) => one.id === this.projects.current()?.id) ?? this.writable()[0] ?? null;
    this.chosenProject.set(this.project()?.id ?? fallback?.id ?? null);
    this.dialog().nativeElement.showModal();
    void this.read();
  }

  close(): void {
    this.confirming.set(false);
    this.dialog().nativeElement.close();
  }

  private reset(): void {
    this.title.set('');
    this.values.set(new Map());
    this.touched.set(new Set());
    this.who.set(NOBODY);
    this.priority.set('normal');
    this.state.set('ready');
    this.moreOpen.set(false);
    this.refusals.set(new Map());
    this.failure.set(null);
    this.busy.set(false);
    this.confirming.set(false);
    this.templateChange.set(null);
    this.marked.set(new Set());
    this.attempt = null;
  }

  private async read(): Promise<void> {
    const project = this.target();
    void this.directory.load();
    await Promise.all([this.readTypes(), project ? this.readProject(project) : Promise.resolve()]);
  }

  private async readTypes(): Promise<void> {
    if (!this.types()) {
      try {
        this.types.set(await firstValueFrom(this.api.get('/v1/item-types', {})));
        this.typesFailed.set(null);
      } catch (error) {
        this.typesFailed.set(toApiError(error));
        return;
      }
    }
    this.choose(openingKind(this.groups(), this.target()?.default_item_type), false);
  }

  protected retryTypes(): void {
    this.types.set(null);
    void this.readTypes();
  }

  private async readProject(project: Project): Promise<void> {
    const [plans, milestones, grants] = await Promise.all([
      firstValueFrom(this.api.get('/v1/plans', {query: {project: project.id, limit: 100}})).catch(() => null),
      firstValueFrom(this.api.get('/v1/projects/{projectId}/milestones', {path: {projectId: project.id}})).catch(() => null),
      firstValueFrom(this.api.get('/v1/projects/{projectId}/grants', {path: {projectId: project.id}})).catch(() => null),
    ]);
    if (this.target()?.id !== project.id) return;
    this.plans.set(plans?.items ?? []);
    this.milestones.set(milestones?.items ?? []);
    this.grantees.set((grants ?? []).map((grant) => grant.member));
    // It opens on the project's only approved plan, else in no plan; a plan's milestone comes with it.
    const approved = this.planChoices().filter((plan) => plan.state === 'approved');
    this.setPlan(approved.length === 1 ? approved[0].id : null);
  }

  /** When an organization admin publishes a new template version while the dialog is open, the form follows it. */
  private async refreshTypes(): Promise<void> {
    const before = this.following();
    try {
      const types = await firstValueFrom(this.api.get('/v1/item-types', {}));
      this.types.set(types);
      const after = types.find((one) => one.key === before?.key);
      if (before && after && after.version !== before.version) {
        this.marked.set(newParts(before, after));
        this.following.set(after);
        this.values.set(keptValues(this.values(), after));
        this.templateChange.set({name: after.name.toLowerCase(), version: after.version});
        void this.readWords(after);
      }
    } catch {
      // The form keeps the version it follows; the server checks the write against it.
    }
  }

  private async readWords(type: ItemType): Promise<void> {
    if (this.words().has(type.template)) return;
    const found = /^(baton|org):([a-z-]+)\/([a-z][a-z0-9_-]*)@(\d+)$/.exec(type.template);
    if (!found) return;
    try {
      const version = await firstValueFrom(
        this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: found[2] as 'item-type', name: found[3], version: Number(found[4])}, query: {namespace: found[1] as 'baton' | 'org'}}),
      );
      this.words.update((now) => new Map(now).set(type.template, templateWords(version.document)));
    } catch {
      // Without the template's own words, the hint says what done needs.
    }
  }

  protected chooseProject(id: string): void {
    this.chosenProject.set(id || null);
    this.plans.set([]);
    this.milestones.set([]);
    this.grantees.set([]);
    this.who.set(NOBODY);
    const project = this.target();
    if (project) void this.readProject(project);
  }

  /** Changing the kind keeps the title and every part both kinds share; the rest goes. */
  protected choose(key: string | null, keep = true): void {
    const type = (this.types() ?? []).find((one) => one.key === key) ?? null;
    this.kind.set(type?.key ?? null);
    this.following.set(type);
    this.templateChange.set(null);
    this.marked.set(new Set());
    if (type) {
      this.values.set(keep ? keptValues(this.values(), type) : new Map());
      void this.readWords(type);
    }
    this.refusals.set(new Map());
  }

  protected value(part: TemplatePart): string {
    const value = this.values().get(part.key);
    return typeof value === 'string' ? value : '';
  }

  protected checked(part: TemplatePart): boolean {
    return this.values().get(part.key) === true;
  }

  protected setValue(key: string, value: string | boolean): void {
    this.values.update((now) => new Map(now).set(key, value));
    if (this.refusals().has(key)) this.refusals.update((now) => new Map([...now].filter(([one]) => one !== key)));
  }

  protected setTitle(value: string): void {
    this.title.set(value);
    if (this.refusals().has('title')) this.refusals.update((now) => new Map([...now].filter(([one]) => one !== 'title')));
  }

  protected leave(key: string): void {
    this.touched.update((now) => new Set(now).add(key));
  }

  /** The message under a control: a refusal from baton, or a required part left empty once the reader left it. */
  protected errorOf(key: string): string | null {
    return this.refusals().get(key) ?? (this.touched().has(key) ? (this.missing().get(key) ?? null) : null);
  }

  protected controlId(key: string): string {
    return `${this.id}-${key.replace(/[^a-z0-9_-]+/gi, '-')}`;
  }

  protected describedBy(key: string, hint?: boolean): string | null {
    const ids = [hint ? `${this.controlId(key)}-hint` : null, this.errorOf(key) ? `${this.controlId(key)}-error` : null].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }

  protected pick(option: PickOption): void {
    const reader = this.reader();
    const [kind, id] = option.key.split(':') as ['person' | 'team' | 'agent', string];
    if (kind === 'team') this.who.set({kind: 'team', team: id, name: option.name});
    else if (kind === 'agent') this.who.set({kind: 'agent', agent: id, name: option.name, person: option.person ?? option.name});
    else if (id === reader?.id) this.who.set({kind: 'me', member: id, name: option.name});
    else this.who.set({kind: 'person', member: id, name: option.name, away: option.away ?? null});
  }

  protected nobody(): void {
    this.who.set(NOBODY);
  }

  protected setPlan(id: string | null): void {
    this.plan.set(id);
    const milestone = this.chosenPlan()?.settings?.milestone;
    this.milestone.set(milestone && this.openMilestones().some((one) => one.id === milestone.id) ? milestone.id : null);
    if (this.refusals().has('plan')) this.refusals.update((now) => new Map([...now].filter(([one]) => one !== 'plan')));
    this.failure.set(null);
  }

  // ------------------------------------------------------------ leaving

  /** Cancel with nothing typed closes; with something typed, it asks first. */
  protected cancel(): void {
    if (this.dirty()) this.ask();
    else this.close();
  }

  /** Escape asks first too, when something is typed; a second Escape leaves. */
  protected onCancel(event: Event): void {
    if (this.busy()) {
      event.preventDefault();
      return;
    }
    if (this.dirty() && !this.confirming()) {
      event.preventDefault();
      this.ask();
    }
  }

  private ask(): void {
    this.confirming.set(true);
    afterNextRender(() => this.dialog().nativeElement.querySelector<HTMLButtonElement>('.keep-writing')?.focus(), {injector: this.injector});
  }

  protected keepWriting(): void {
    this.confirming.set(false);
    afterNextRender(() => this.dialog().nativeElement.querySelector<HTMLButtonElement>('.cancel')?.focus(), {injector: this.injector});
  }

  protected discard(): void {
    this.reset();
    this.close();
  }

  // ------------------------------------------------------------ adding

  protected async submit(event: Event): Promise<void> {
    event.preventDefault();
    const type = this.type();
    const project = this.target();
    if (!type || !project || this.busy()) return;
    if (!this.ready()) {
      this.touched.set(new Set(['title', ...this.parts().required.map((part) => part.key)]));
      this.focusFirstError();
      return;
    }
    const body = createBody({
      project: project.id,
      type,
      title: this.title(),
      values: this.values(),
      who: this.who(),
      plan: this.plan(),
      milestone: this.milestone(),
      priority: this.priority(),
      state: this.state(),
    });
    // The same request retried keeps its key, so baton adds it once (ADR 0014); a changed one is a new request.
    const json = JSON.stringify(body);
    const key = this.attempt?.body === json ? this.attempt.key : newIdempotencyKey();
    this.attempt = {key, body: json};
    this.busy.set(true);
    this.failure.set(null);
    this.refusals.set(new Map());
    try {
      const item = await firstValueFrom(this.api.post('/v1/items', {body, idempotencyKey: key}));
      const toast = addedToast(body.title, this.state(), this.who());
      const state = this.state();
      this.busy.set(false);
      this.reset();
      this.close();
      this.added.emit({item, toast, state});
    } catch (error) {
      this.busy.set(false);
      const failure = toApiError(error);
      if (!failure.problem) {
        this.failure.set(saidFor(failure, 'baton did not answer, so nothing was added. What you wrote is kept; try again.', {project: project.name}));
        return;
      }
      const problem = failure.problem;
      const fields = new Map<string, string>();
      for (const one of problem.errors ?? []) {
        const control = controlOf(one.pointer);
        if (control && !fields.has(control)) fields.set(control, one.message);
      }
      const plan = this.chosenPlan();
      if (failure.status === 403 && plan) {
        const owner = plan.owner?.display_name;
        this.failure.set(`Only the plan’s owner, a maintainer or an admin adds work to ${plan.title}. Add it in no plan${owner ? `, or ask ${owner}` : ''}.`);
        afterNextRender(() => document.getElementById(this.controlId('plan'))?.focus(), {injector: this.injector});
        return;
      }
      if (fields.size) {
        this.refusals.set(fields);
        const optional = this.parts().optional.some((part) => fields.has(part.key));
        if (optional) this.moreOpen.set(true);
        this.focusFirstError();
        return;
      }
      this.failure.set(saidFor(failure, 'baton did not answer, so nothing was added. What you wrote is kept; try again.', {project: project.name}));
    }
  }

  private focusFirstError(): void {
    afterNextRender(
      () => {
        const first = this.dialog().nativeElement.querySelector<HTMLElement>('[aria-invalid="true"]');
        first?.focus();
      },
      {injector: this.injector},
    );
  }

  protected onClose(): void {
    this.confirming.set(false);
  }
}
