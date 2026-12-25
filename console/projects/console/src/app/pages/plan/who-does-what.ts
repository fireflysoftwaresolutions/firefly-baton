import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, output, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  AgentMark,
  AssigneePicker,
  Avatar,
  Banner,
  BusyButton,
  Clock,
  CopyDetails,
  GiveDialog,
  Icon,
  READER_TIME_ZONE,
  Raci,
  ReasonDialog,
  Rows,
  Sheet,
  StateChip,
  TeamMark,
  Time,
  Toasts,
  chipFor,
  firstName,
  possessive,
  saidFor,
  timePhrase,
  type AssigneeRef,
  type AssigneeWrite,
  type BoardLane,
  type ChangelogEntry,
  type DistributionPreview,
  type GivePerson,
  type GiveSubject,
  type GiveTeam,
  type Given,
  type PickOption,
  type Plan,
  type PlanWork,
  type Project,
  type ProjectGrant,
  type ReasonDialogResult,
  type Said,
  type Request,
  type WorkUnit,
} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {ConsoleSession} from '../../core/session';
import {givePeople, giveTeams, type GiveSources} from '../work/give-choices';
import {kindOf, shortDate} from '../work/work-model';
import {dateWords} from '../project/tabs-model';
import {DistributeDialog} from './distribute-dialog';
import {changeSentence, holderWords, peopleOnPlan, pickOptions, readerAction, unitRows, unitsMeta, type Reader} from './plan-model';

type Role = 'R' | 'A' | 'C' | 'I';
const NOT_STARTED = new Set(['backlog', 'ready', 'pending']);
const ASSIGNMENT_TYPES = new Set(['item.assigned', 'item.delegated', 'item.roles_changed']);
const CAPABILITY_TYPE: Record<string, string> = {research: 'research', writing: 'writing', data: 'analysis', code: 'software'};
const NEEDS: Record<string, string> = {research: 'Research', writing: 'Writing', data: 'Data analysis', code: 'Code', review: 'Review'};

/** A change that waits for its reason in a dialog. */
type Pending =
  | {readonly kind: 'accountable'; readonly unit: WorkUnit; readonly to: PickOption}
  | {readonly kind: 'handback'; readonly unit: WorkUnit}
  | {readonly kind: 'decline'; readonly request: Request; readonly unit: WorkUnit | null};

/**
 * A plan's Who does what (console.md, Plans and Who does what): every item with the steps of its run under it, who
 * does each and who answers for it, the reader's one action in the Responsible cell, the people on the plan with
 * their load in name order, the take requests the reader decides, and the unit's sheet with its four roles.
 */
@Component({
  selector: 'bt-who-does-what',
  imports: [AgentMark, AssigneePicker, Avatar, Banner, BusyButton, CopyDetails, DistributeDialog, GiveDialog, Icon, Raci, ReasonDialog, RouterLink, Rows, Sheet, StateChip, TeamMark, Time],
  templateUrl: './who-does-what.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
})
export class WhoDoesWhat {
  readonly plan = input.required<Plan>();
  readonly work = input.required<PlanWork>();
  readonly project = input<Project | null>(null);
  /** A superseded plan changes nothing. */
  readonly readOnly = input(false);
  /** Who does what changed: the page reads the plan's work again. */
  readonly changed = output<void>();

  private readonly api = inject(BatonApi);
  private readonly directory = inject(Directory);
  private readonly session = inject(ConsoleSession);
  private readonly toasts = inject(Toasts);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);

  /** A due date as the day it names ("Jan 15"), as the project's tabs write it. */
  protected readonly dateWords = dateWords;
  protected readonly stepNumbers = signal<ReadonlyMap<string, number>>(new Map());
  /** Each step's first need, in words, with what it is for: "To close" while the step runs, "To start" before. */
  private readonly stepNeeds = signal<ReadonlyMap<string, {readonly label: string; readonly text: string}>>(new Map());
  /** The item each run belongs to, for "Open the item" from a step. */
  private readonly runItems = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly received = signal<readonly Request[]>([]);
  protected readonly sent = signal<readonly Request[]>([]);
  /** Who may take each unit, from baton's preview by hand (R55.3), for the picker. */
  private readonly byHand = signal<DistributionPreview | null>(null);
  protected readonly sheetUnit = signal<WorkUnit | null>(null);
  protected readonly history = signal<readonly ChangelogEntry[] | null>(null);
  protected readonly menuUnit = signal<WorkUnit | null>(null);
  protected readonly pending = signal<Pending | null>(null);
  protected readonly busy = signal(false);
  /** The work units whose Take it or Ask to take it baton is answering: each row works until its own answer. */
  protected readonly taking = signal<ReadonlySet<string>>(new Set());
  protected readonly dialogError = signal<Said | null>(null);
  /** A refused action, said in place (role alert). */
  protected readonly actionError = signal<Said | null>(null);
  private readonly reasonDialog = viewChild<ReasonDialog>('reason');
  private readonly distribute = viewChild.required(DistributeDialog);
  private readonly menu = viewChild<ElementRef<HTMLElement>>('menu');
  private readonly giveDialog = viewChild<GiveDialog>('give');
  /** The step or item Give to… is open for (console.md, Plans: Reassign… is Give to…, the board's dialog). */
  protected readonly giving = signal<WorkUnit | null>(null);
  protected readonly giveSubject = computed<GiveSubject>(() => {
    const unit = this.giving();
    const who = unit?.responsible;
    const holder: GiveSubject['holder'] = !who
      ? null
      : who.kind === 'team' && who.team
        ? {kind: 'team', id: who.team.id, name: `${who.team.name} team`}
        : who.member
          ? {kind: 'person', id: who.member.id, name: who.member.display_name, away: who.away_until ? shortDate(who.away_until) : null}
          : null;
    return {title: unit?.title ?? '', holder};
  });
  /** The project's board lanes by person and its grants: where the board's Give to… takes its people from. */
  private readonly lanes = signal<readonly BoardLane[]>([]);
  private readonly grants = signal<readonly ProjectGrant[]>([]);
  /** Who Give to… offers: the project's people and teams, the same as on the board (give-choices.ts). */
  private readonly giveSources = computed<GiveSources>(() => {
    const who = this.giving()?.responsible;
    return {
      lanes: this.lanes(),
      team: this.team(),
      teams: this.directory.teams(),
      grants: this.grants(),
      members: this.directory.memberById(),
      holder: who && who.kind !== 'team' ? (who.member ?? null) : null,
      readerId: this.readerId(),
    };
  });
  protected readonly givePeople = computed<GivePerson[]>(() => givePeople(this.giveSources()));
  protected readonly giveTeams = computed<GiveTeam[]>(() => giveTeams(this.giveSources()));

  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly isOwner = computed(() => !!this.readerId() && this.plan().owner?.id === this.readerId());
  protected readonly reader = computed<Reader>(() => {
    const id = this.readerId();
    const maintainer = this.project()?.your_role === 'maintainer' || this.session.isAdmin();
    return {
      id,
      teams: this.directory.teamsOf(id),
      mayAssign: (unit) => !this.readOnly() && (this.isOwner() || maintainer || (!!id && unit.accountable?.id === id)),
      asked: new Set(this.sent().filter((request) => request.state === 'open').map((request) => request.take?.unit ?? request.subject ?? '')),
    };
  });
  protected readonly rows = computed(() => unitRows(this.work(), this.stepNumbers()));
  protected readonly meta = computed(() => unitsMeta(this.work()));
  protected readonly people = computed(() => peopleOnPlan(this.work()));
  protected readonly team = computed(() => this.project()?.team ?? null);
  protected readonly needsYou = computed(() => this.received().length + this.sent().length > 0);
  /** Who asked to take each unit the reader decides, by unit. */
  private readonly askedBy = computed(() => new Map(this.received().map((request) => [request.take?.unit ?? request.subject ?? '', request])));

  constructor() {
    void this.directory.load();
    effect(() => {
      const work = this.work();
      untracked(() => void this.loadAround(work));
    });
  }

  /** Opens the Distribute dialog: the header's primary action for the plan's owner. */
  openDistribute(): void {
    this.distribute().open();
  }

  private async loadAround(work: PlanWork): Promise<void> {
    const projectId = this.project()?.id ?? this.plan().project ?? undefined;
    const runs = await Promise.all(work.runs.map((run) => firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: run}})).catch(() => null)));
    const numbers = new Map<string, number>();
    const items = new Map<string, string>();
    const needs = new Map<string, {label: string; text: string}>();
    for (const run of runs) {
      if (!run) continue;
      if (run.item) items.set(run.id, run.item);
      for (const step of run.steps) {
        numbers.set(step.id, step.number);
        const first = step.needs?.[0]?.detail;
        if (first && step.state === 'pending') needs.set(step.id, {label: 'To start', text: first});
        else if (first && step.state !== 'done' && step.state !== 'skipped') needs.set(step.id, {label: 'To close', text: first});
      }
    }
    this.stepNumbers.set(numbers);
    this.stepNeeds.set(needs);
    this.runItems.set(items);
    const takes = (page: {items: Request[]}) => page.items.filter((request) => request.kind === 'take' && work.units.some((unit) => unit.unit === (request.take?.unit ?? request.subject)));
    const giving = !this.readOnly() && !!projectId;
    const [received, sent, byHand, lanes, grants] = await Promise.all([
      firstValueFrom(this.api.get('/v1/requests', {query: {direction: 'received', state: 'open', project: projectId}})).then(takes).catch(() => [] as Request[]),
      firstValueFrom(this.api.get('/v1/requests', {query: {direction: 'sent', state: 'open', project: projectId}})).then(takes).catch(() => [] as Request[]),
      this.readOnly() ? Promise.resolve(null) : firstValueFrom(this.api.get('/v1/plans/{planId}/distribution', {path: {planId: this.plan().id}, query: {by: 'hand', reassign_not_started: true}})).catch(() => null),
      // Give to… offers what the board's does: its lanes by person give people's open work and the team's lane.
      giving ? firstValueFrom(this.api.get('/v1/board', {query: {project: projectId!, by: 'person'}})).then((board) => board.lanes).catch(() => [] as BoardLane[]) : Promise.resolve([] as BoardLane[]),
      giving ? firstValueFrom(this.api.get('/v1/projects/{projectId}/grants', {path: {projectId: projectId!}})).catch(() => [] as ProjectGrant[]) : Promise.resolve([] as ProjectGrant[]),
    ]);
    this.received.set(received);
    this.sent.set(sent);
    this.byHand.set(byHand);
    this.lanes.set(lanes);
    this.grants.set(grants);
    const open = this.sheetUnit();
    if (open) this.sheetUnit.set(work.units.find((unit) => unit.unit === open.unit) ?? null);
  }

  // ------------------------------------------------------------ words of a row

  protected icon(unit: WorkUnit) {
    return kindOf(CAPABILITY_TYPE[unit.capability ?? ''] ?? 'task').icon;
  }

  protected chip(unit: WorkUnit) {
    return unit.kind === 'step' ? {group: 'steps' as const, state: unit.state} : chipFor('item', unit.state);
  }

  protected words = holderWords;
  protected action(unit: WorkUnit) {
    return this.readOnly() ? null : readerAction(unit, this.reader());
  }

  /** "Ana asks to take" on nobody's work the reader decides; "Someone asks to take" when the asker is not known. */
  protected askChip(unit: WorkUnit): string | null {
    if (unit.responsible || !unit.take_requests_open || this.reader().asked.has(unit.unit)) return null;
    const request = this.askedBy().get(unit.unit);
    // One name for a request to take work (console.md, Names): "Ana asks to take".
    return request ? `${firstName(request.from.member?.display_name ?? 'Someone')} asks to take` : 'Someone asks to take';
  }

  protected away(who: AssigneeRef | null | undefined): boolean {
    return !!who?.away_until && who.kind !== 'team';
  }

  protected options(unit: WorkUnit, role: Role = 'R'): PickOption[] {
    const found = this.byHand()?.units.find((one) => one.unit.unit === unit.unit);
    const team = this.team();
    const teamRecord = team ? this.directory.teams().find((one) => one.id === team.id) : null;
    const all = pickOptions(found?.candidates ?? [], {
      capabilities: (id) => this.directory.memberById().get(id)?.capabilities ?? this.directory.agentById().get(id)?.capabilities ?? [],
      team: team && role === 'R' ? {id: team.id, name: team.name, members: teamRecord?.members?.length ?? 0} : null,
    });
    // The accountable is one person (R54.2); consulted and informed take people and teams.
    return role === 'A' ? all.filter((option) => option.group === 'person') : all;
  }

  protected stepLabel(unit: WorkUnit): string | null {
    const number = unit.number ?? this.stepNumbers().get(unit.id);
    return unit.kind === 'step' && number ? `Step ${number}` : null;
  }

  protected askTitle(request: Request): string {
    return `${firstName(request.from.member?.display_name ?? 'Someone')} asks to take ${this.unitTitle(request)}`;
  }

  protected askMeta(request: Request): string {
    const when = timePhrase(new Date(request.created_at), this.clock.now(), this.zone);
    const load = request.take?.requester_load;
    const name = firstName(request.from.member?.display_name ?? 'They');
    return load ? `${when.charAt(0).toUpperCase()}${when.slice(1)}; ${name} has ${load.open} of ${load.capacity} open` : `${when.charAt(0).toUpperCase()}${when.slice(1)}`;
  }

  protected sentTitle(request: Request): string {
    return `You asked to take ${this.unitTitle(request)}`;
  }

  protected sentMeta(request: Request): string {
    const decider = request.to.member?.display_name ?? 'Its decider';
    const basis = request.take?.decider_basis;
    return `${decider} decides, ${basis === 'accountable' ? 'as its accountable' : basis === 'maintainer' ? 'as a maintainer' : 'as the plan’s owner'}`;
  }

  protected sentUntil(request: Request): string {
    const decider = firstName(request.to.member?.display_name ?? 'they');
    return `It is open until ${decider} answers or until ${timePhrase(new Date(request.due_at), this.clock.now(), this.zone)}.`;
  }

  private unitTitle(request: Request): string {
    const unit = this.work().units.find((one) => one.unit === (request.take?.unit ?? request.subject));
    if (!unit) return 'this work';
    const step = this.stepLabel(unit);
    return step ? `${step.toLowerCase()}, ${unit.title}` : unit.title;
  }

  // ------------------------------------------------------------ the sheet and the menu

  protected openSheet(unit: WorkUnit): void {
    this.sheetUnit.set(unit);
    this.history.set(null);
    if (unit.kind !== 'item') {
      this.history.set([]);
      return;
    }
    void firstValueFrom(this.api.get('/v1/items/{itemId}/changelog', {path: {itemId: unit.id}, query: {limit: 50}}))
      .then((page) => this.sheetUnit()?.unit === unit.unit && this.history.set(page.items.filter((entry) => ASSIGNMENT_TYPES.has(entry.type))))
      .catch(() => this.history.set([]));
  }

  protected sheetContext(unit: WorkUnit): string {
    if (unit.kind === 'step') {
      const item = this.work().units.find((one) => one.kind === 'item' && one.run === unit.run);
      return `${this.stepLabel(unit) ?? 'A step'} of ${item?.title ?? 'its run'}`;
    }
    return `${kindOf(CAPABILITY_TYPE[unit.capability ?? ''] ?? 'task').word} item ${unit.id}`;
  }

  protected stateWords(unit: WorkUnit): string {
    const chip = this.chip(unit);
    const label = chip ? (chip.group === 'steps' ? unit.state : (chip.label ?? unit.state)) : unit.state;
    const said = label.replace(/_/g, ' ');
    const word = said.charAt(0).toUpperCase() + said.slice(1);
    return NOT_STARTED.has(unit.state) ? `${word}, nobody has started it` : word;
  }

  protected needs(unit: WorkUnit): string {
    return NEEDS[unit.capability ?? ''] ?? 'Nothing named';
  }

  /** What a step still needs first, as its run says (Step.needs); null for an item or a step that needs nothing. */
  protected firstNeed(unit: WorkUnit): {readonly label: string; readonly text: string} | null {
    return unit.kind === 'step' ? (this.stepNeeds().get(unit.id) ?? null) : null;
  }

  protected others(list: readonly AssigneeRef[]): string {
    return list.length ? list.map(holderWords).join(', ') : 'Nobody';
  }

  protected sentence(entry: ChangelogEntry): string {
    return changeSentence(entry, this.sheetUnit()?.title ?? 'it');
  }

  protected itemLink(unit: WorkUnit): readonly string[] {
    const item = unit.kind === 'item' ? unit.id : (this.runItems().get(unit.run ?? '') ?? this.work().units.find((one) => one.kind === 'item' && one.run === unit.run)?.id);
    return item ? ['/items', item] : ['/plans', this.plan().id];
  }

  protected openMenu(unit: WorkUnit): void {
    this.menuUnit.set(unit);
  }

  /** Give to…: the board's dialog, with the people who may take this step or item. */
  protected menuReassign(unit: WorkUnit): void {
    this.hideMenu();
    this.openGive(unit);
  }

  /** Give to… from a row or the sheet: the one dialog that changes who does a step or an item (D249). */
  protected openGive(unit: WorkUnit): void {
    this.giving.set(unit);
    afterNextRender(() => this.giveDialog()?.open(), {injector: this.injector});
  }

  /** A step's run and its number, for Open the run at step n (docs/design/run-view.md); null for an item. */
  protected runAt(unit: WorkUnit): {readonly run: string; readonly step: number} | null {
    const step = unit.number ?? this.stepNumbers().get(unit.id);
    return unit.kind === 'step' && unit.run && step ? {run: unit.run, step} : null;
  }

  protected async onGiven(unit: WorkUnit, given: Given): Promise<void> {
    this.giveDialog()?.close();
    this.giving.set(null);
    const write: AssigneeWrite = given.to.kind === 'team' ? {team: given.to.id} : {member: given.to.id};
    await this.assign(unit, {responsible: write, reason: given.reason || undefined}, given.toast);
  }

  protected menuHandBack(unit: WorkUnit): void {
    this.hideMenu();
    this.ask({kind: 'handback', unit});
  }

  protected menuSheet(unit: WorkUnit): void {
    this.hideMenu();
    this.openSheet(unit);
  }

  private hideMenu(): void {
    const menu = this.menu()?.nativeElement;
    if (menu?.matches(':popover-open')) menu.hidePopover();
  }

  protected mayChange(unit: WorkUnit): boolean {
    return this.reader().mayAssign(unit);
  }

  protected inProgress(unit: WorkUnit): boolean {
    return !NOT_STARTED.has(unit.state);
  }

  protected own(unit: WorkUnit): boolean {
    return readerAction(unit, this.reader()) === 'handback';
  }

  // ------------------------------------------------------------ changing who does what

  protected chooseAccountable(unit: WorkUnit, to: PickOption): void {
    if (unit.accountable?.id === (to.write.member ?? '')) return;
    if (unit.accountable) this.ask({kind: 'accountable', unit, to});
    else void this.assign(unit, {accountable: to.write.member ?? null}, `${to.name} answers for ${unit.title} now. ${firstName(to.name)} is told.`);
  }

  protected addRole(unit: WorkUnit, role: 'C' | 'I', to: PickOption): void {
    const change = role === 'C' ? {consulted_add: [to.write]} : {informed_add: [to.write]};
    void this.assign(unit, change, role === 'C' ? `${to.name} is asked before ${unit.title} starts.` : `${to.name} is told when ${unit.title} changes.`);
  }

  private ask(pending: Pending): void {
    this.dialogError.set(null);
    this.pending.set(pending);
    afterNextRender(() => this.reasonDialog()?.open(), {injector: this.injector});
  }

  protected dialogWords = computed(() => {
    const pending = this.pending();
    if (!pending) return null;
    const projectName = this.project()?.name ?? 'the project';
    switch (pending.kind) {
      case 'accountable': {
        const from = pending.unit.accountable?.display_name ?? 'Nobody';
        return {
          heading: `Make ${pending.to.name} accountable for ${pending.unit.title}?`,
          lines: [`${from} no longer answers for it and is told, with your reason.`, `${pending.to.name} answers for it from now on.`],
          label: `Why, shown to ${firstName(from)} and ${firstName(pending.to.name)}`,
          action: `Make ${firstName(pending.to.name)} accountable`,
          safe: `Keep ${firstName(from)}`,
          tone: 'primary' as const,
        };
      }
      case 'handback': {
        const accountable = pending.unit.accountable?.display_name;
        return {
          heading: `Hand back ${pending.unit.title}?`,
          lines: [`It goes back to nobody, and anyone in ${projectName} can ask to take it.`, accountable ? `${accountable}, who answers for it, is told, with your reason.` : 'Its watchers are told, with your reason.'],
          label: accountable ? `Why, shown to ${firstName(accountable)}` : 'Why',
          action: 'Hand it back',
          safe: 'Keep it',
          tone: 'primary' as const,
        };
      }
      case 'decline': {
        const who = firstName(pending.request.from.member?.display_name ?? 'They');
        return {
          heading: `Decline ${possessive(who)} request to take ${pending.unit?.title ?? 'this work'}?`,
          lines: [`The work stays with nobody, and ${who} sees your reason.`, 'Others can still ask to take it.'],
          label: `Why, shown to ${who}`,
          action: 'Decline the request',
          safe: 'Keep the request',
          tone: 'danger' as const,
        };
      }
    }
  });

  protected async confirm(result: ReasonDialogResult): Promise<void> {
    const pending = this.pending();
    if (!pending) return;
    switch (pending.kind) {
      case 'accountable':
        await this.assign(pending.unit, {accountable: pending.to.write.member ?? null, reason: result.reason}, `${pending.to.name} answers for ${pending.unit.title} now. ${pending.unit.accountable?.display_name ?? 'The old accountable'} is told.`, true);
        return;
      case 'handback':
        await this.assign(pending.unit, {responsible: null, reason: result.reason}, `Handed back. ${pending.unit.title} has nobody on it now${pending.unit.accountable ? `; ${pending.unit.accountable.display_name} is told` : ''}.`, true);
        return;
      case 'decline':
        await this.answerRequest(pending.request, 'decline', result.reason);
        return;
    }
  }

  protected closedDialog(): void {
    if (!this.busy()) this.pending.set(null);
  }

  private async assign(unit: WorkUnit, change: {responsible?: AssigneeWrite | null; accountable?: string | null; consulted_add?: AssigneeWrite[]; informed_add?: AssigneeWrite[]; reason?: string}, done: string, inDialog = false): Promise<void> {
    this.busy.set(true);
    this.actionError.set(null);
    const body = {...change, base_version: unit.version};
    try {
      if (unit.kind === 'item') await firstValueFrom(this.api.post('/v1/items/{itemId}:assign', {path: {itemId: unit.id}, body, idempotencyKey: newIdempotencyKey()}));
      else await firstValueFrom(this.api.post('/v1/runs/{runId}/steps/{stepId}:assign', {path: {runId: unit.run ?? '', stepId: unit.id}, body, idempotencyKey: newIdempotencyKey()}));
      if (inDialog) this.reasonDialog()?.close();
      this.pending.set(null);
      this.toasts.show(done);
      this.changed.emit();
    } catch (error) {
      const sentence = this.failed(error);
      if (inDialog) this.dialogError.set(sentence);
      else this.actionError.set(sentence);
    } finally {
      this.busy.set(false);
    }
  }

  /** Take it (a team's work, at once) or Ask to take it (nobody's work, to its decider). */
  protected async take(unit: WorkUnit): Promise<void> {
    if (this.taking().has(unit.id)) return;
    this.taking.update((units) => new Set(units).add(unit.id));
    this.actionError.set(null);
    try {
      const answer =
        unit.kind === 'item'
          ? await firstValueFrom(this.api.post('/v1/items/{itemId}:take', {path: {itemId: unit.id}, body: {}, idempotencyKey: newIdempotencyKey()}))
          : await firstValueFrom(this.api.post('/v1/runs/{runId}/steps/{stepId}:take', {path: {runId: unit.run ?? '', stepId: unit.id}, body: {}, idempotencyKey: newIdempotencyKey()}));
      if (answer.outcome === 'taken') {
        const was = unit.responsible?.kind === 'team' ? `it was the ${holderWords(unit.responsible)}’s, and you are in it` : 'it was open to take';
        this.toasts.show(`Taken. ${unit.title} is yours: ${was}.`);
      } else {
        const decider = answer.decider?.display_name ?? 'Its decider';
        this.toasts.show(`Asked. ${decider} decides, ${answer.request?.take?.decider_basis === 'accountable' ? 'as its accountable' : 'as the plan’s owner'}.`);
      }
      this.changed.emit();
    } catch (error) {
      this.actionError.set(this.failed(error));
    } finally {
      this.taking.update((units) => {
        const left = new Set(units);
        left.delete(unit.id);
        return left;
      });
    }
  }

  protected accept(request: Request): Promise<void> {
    return this.answerRequest(request, 'accept');
  }

  protected openDecline(request: Request): void {
    const unit = this.work().units.find((one) => one.unit === (request.take?.unit ?? request.subject)) ?? null;
    this.ask({kind: 'decline', request, unit});
  }

  protected withdraw(request: Request): Promise<void> {
    return this.answerRequest(request, 'withdraw');
  }

  private async answerRequest(request: Request, how: 'accept' | 'decline' | 'withdraw', reason?: string): Promise<void> {
    this.busy.set(true);
    this.actionError.set(null);
    const path = {requestId: request.id};
    const who = request.from.member?.display_name ?? 'They';
    try {
      if (how === 'accept') {
        await firstValueFrom(this.api.post('/v1/requests/{requestId}:answer', {path, body: {accept: true}, idempotencyKey: newIdempotencyKey()}));
        this.toasts.show(`Accepted. ${who} is responsible for ${this.unitTitle(request)}; ${firstName(who)} is told, with the request as the reason.`);
      } else if (how === 'decline') {
        await firstValueFrom(this.api.post('/v1/requests/{requestId}:decline', {path, body: {reason: reason ?? ''}, idempotencyKey: newIdempotencyKey()}));
        this.reasonDialog()?.close();
        this.pending.set(null);
        this.toasts.show(`Declined. ${who} sees your reason.`);
      } else {
        await firstValueFrom(this.api.post('/v1/requests/{requestId}:withdraw', {path, body: {}, idempotencyKey: newIdempotencyKey()}));
        this.toasts.show(`Withdrawn. ${request.to.member?.display_name ?? 'Its decider'} is told.`);
      }
      this.changed.emit();
    } catch (error) {
      const sentence = this.failed(error);
      if (how === 'decline') this.dialogError.set(sentence);
      else this.actionError.set(sentence);
    } finally {
      this.busy.set(false);
    }
  }

  /** A refusal in the words of its problem type; without an answer, that nothing changed. */
  private failed(error: unknown): Said {
    return saidFor(toApiError(error), 'baton did not answer, so nothing changed. Try again in a moment.', {project: this.project()?.name, now: this.clock.now(), zone: this.zone});
  }

  protected distributed(): void {
    this.changed.emit();
  }
}

