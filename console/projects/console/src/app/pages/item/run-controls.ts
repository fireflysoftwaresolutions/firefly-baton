import {Component, DestroyRef, Injector, afterNextRender, computed, effect, inject, input, output, signal, untracked, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {Clock, READER_TIME_ZONE, ReasonDialog, Toasts, possessive, problemSlug, sessionName, stepControls, timePhrase, type CarryBanner, type Result, type Run, type RunControlsState, type RunView, type Session, type Step, type StepAct, type StepMove} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {CarryDialog} from './carry-dialog';
import {CloseStepDialog, type StepClose} from './close-step-dialog';
import {actToast, carryBannerOf, carryChoices, carryRefusal, closeRefusal, stepRefusal} from './run-control-words';

const SLOW_MS = 10_000;

/** The moves that ask for words first, and their dialog (docs/design/run-view.md, Move step n). */
const REASONS: Partial<Record<StepMove, {heading: string; label: string; consequence: (step: Step, reader: string | null) => string; action: string; busy: string}>> = {
  block: {
    heading: 'Block step',
    label: 'What does it wait for?',
    consequence: (step, reader) => {
      const holder = step.assignee?.member;
      const stays = !holder ? 'stays as it is' : holder.id === reader ? 'stays yours' : `stays ${possessive(holder.display_name)}`;
      return `Step ${step.number} ${stays} and shows as blocked, with what it waits for. Unblock it when that comes.`;
    },
    action: 'Block step',
    busy: 'Blocking step',
  },
  skip: {
    heading: 'Skip step',
    label: 'Why skip it?',
    consequence: (step) => `Step ${step.number} closes as skipped with your reason; later steps that need it quote it.`,
    action: 'Skip step',
    busy: 'Skipping step',
  },
  reopen: {
    heading: 'Reopen step',
    label: 'Why reopen it?',
    consequence: (step) => `Step ${step.number} runs again${step.assignee?.member ? ` for ${step.assignee.member.display_name}` : ''}. The steps that used its results need a recheck.`,
    action: 'Reopen step',
    busy: 'Reopening step',
  },
};

/**
 * The Run view's run controls in the console (docs/design/run-view.md, Run controls; D1122): Start step n and the
 * Move step n menu send transitionStep, Carry into a session… lists the owner's live sessions and sends carryRun, each
 * one call of the person's console sign-in session. It holds the dialogs, says each refusal where the person looks
 * (in place under the step, or in the dialog), says each done move in a toast, and asks the Run tab to read again.
 */
@Component({
  selector: 'bt-run-controls',
  imports: [CarryDialog, CloseStepDialog, ReasonDialog],
  template: `
    <bt-close-step-dialog #closeDialog [step]="closing()" [run]="run()" [results]="results()" [busy]="dialogBusy()" [refusal]="closeFailure()" (confirmed)="onClose($event)" (closed)="returnFocus()" />
    @if (reasonFor(); as reason) {
      <bt-reason-dialog
        #reasonDialog
        [heading]="reason.heading"
        [lead]="reason.lead"
        [reasonLabel]="reason.label"
        [reasonMax]="2000"
        safeLabel="Cancel"
        [actionLabel]="reason.action"
        [busyLabel]="reason.busy"
        tone="primary"
        [busy]="dialogBusy()"
        [error]="reasonFailure()"
        (confirmed)="onReason($event.reason)"
        (closed)="returnFocus()"
      />
    }
    <bt-carry-dialog
      #carryDialog
      [runName]="run().goal.text"
      [project]="projectName() ?? 'its project'"
      [command]="'baton run carry ' + run().id"
      [inConsole]="run().state !== 'orphaned'"
      [here]="choices().here"
      [elsewhere]="choices().elsewhere"
      [chosen]="choices().chosen"
      [projectNames]="projectNames()"
      [loading]="sessionsLoading()"
      [failed]="sessionsFailed()"
      [busy]="dialogBusy()"
      [refusal]="carryFailure()"
      [over]="carryOver()"
      [now]="clock.now()"
      (carry)="onCarry($event)"
      (retry)="loadSessions()"
      (closed)="returnFocus()"
    />
  `,
})
export class RunControls {
  readonly run = input.required<Run>();
  readonly results = input<readonly Result[]>([]);
  /** The run's project by name: "EU fee launch". */
  readonly projectName = input<string | null>(null);
  /** The Run view, to move focus to what changed. */
  readonly view = input<RunView | null>(null);
  /** A call changed the run: the Run tab reads it again. */
  readonly changed = output<void>();

  private readonly api = inject(BatonApi);
  private readonly toasts = inject(Toasts);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  protected readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);

  private readonly closeDialog = viewChild.required<CloseStepDialog>('closeDialog');
  private readonly reasonDialog = viewChild<ReasonDialog>('reasonDialog');
  private readonly carryDialog = viewChild.required<CarryDialog>('carryDialog');

  private readonly current = signal<RunControlsState>({});
  /** What the Run view shows of the controls: the step sending, its slow line, its refusal. */
  readonly state = this.current.asReadonly();
  /** The run's session, read for the banner: the one that ended, or her console sign-in; null when unread. */
  private readonly owningSession = signal<Session | null>(null);
  readonly banner = computed<CarryBanner | null>(() =>
    carryBannerOf(this.run(), this.owningSession(), {
      reader: this.session.me()?.member.id ?? null,
      project: this.projectName(),
      now: this.clock.now(),
      zone: this.zone,
      past: false,
    }),
  );

  protected readonly closing = signal<Step | null>(null);
  protected readonly closeFailure = signal<{lines: string[]; hint: string | null} | null>(null);
  private readonly reasonMove = signal<{step: Step; move: StepMove} | null>(null);
  protected readonly reasonFailure = signal<string | null>(null);
  protected readonly dialogBusy = signal(false);
  protected readonly reasonFor = computed(() => {
    const asked = this.reasonMove();
    const words = asked ? REASONS[asked.move] : undefined;
    if (!asked || !words) return null;
    const {step} = asked;
    return {heading: `${words.heading} ${step.number}, ${step.name}?`, label: words.label, lead: words.consequence(step, this.session.me()?.member.id ?? null), action: `${words.action} ${step.number}`, busy: `${words.busy} ${step.number}…`};
  });

  private readonly sessions = signal<readonly Session[]>([]);
  protected readonly sessionsLoading = signal(false);
  protected readonly sessionsFailed = signal(false);
  protected readonly carryFailure = signal<string | null>(null);
  protected readonly carryOver = signal(false);
  protected readonly choices = computed(() => carryChoices(this.sessions(), this.run().project ?? null));
  protected readonly projectNames = computed(() => new Map(this.projects.all().map((one) => [one.id, one.name])));

  /** The control focus returns to when a dialog closes: the Move step n button, or the banner's Carry button. */
  private trigger: HTMLElement | null = null;
  private slowTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    // The banner names the session that ended, or says the run is in her console session: read it once a session,
    // for her own runs only, since only their owner gets the banner.
    effect(() => {
      const run = this.run();
      const reader = this.session.me()?.member.id ?? null;
      const id = run.owner.id === reader && (run.state === 'orphaned' || run.state === 'running') ? (run.session ?? null) : null;
      untracked(() => {
        if (!id) return this.owningSession.set(null);
        if (this.owningSession()?.id === id) return;
        firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: id}}))
          .then((one) => this.owningSession.set(one))
          .catch(() => this.owningSession.set(null));
      });
    });
    inject(DestroyRef).onDestroy(() => this.stopSlow());
  }

  /** The reader asked to start or move a step in the Run view. */
  act(event: StepAct): void {
    this.trigger = event.trigger;
    this.current.set({});
    const {step, act} = event;
    if (act === 'start') return void this.send(step, act, {event: 'start'}, `Starting step ${step.number}…`);
    if (act === 'unblock') return void this.send(step, act, {event: 'unblock'}, `Unblocking step ${step.number}…`);
    if (act === 'close') {
      this.closing.set(step);
      this.closeFailure.set(null);
      afterNextRender(() => this.closeDialog().open(), {injector: this.injector});
      return;
    }
    this.reasonMove.set({step, move: act});
    this.reasonFailure.set(null);
    // The dialog renders for this move first; it opens once it is on the page.
    afterNextRender(() => this.reasonDialog()?.open(), {injector: this.injector});
  }

  /** The banner's Carry into a session…: the dialog opens at once and lists her live sessions. */
  openCarry(trigger: HTMLElement): void {
    this.trigger = trigger;
    this.carryFailure.set(null);
    this.carryOver.set(false);
    this.carryDialog().open();
    void this.loadSessions();
  }

  protected async loadSessions(): Promise<void> {
    this.sessionsLoading.set(true);
    this.sessionsFailed.set(false);
    try {
      const page = await firstValueFrom(this.api.get('/v1/sessions', {query: {member: 'me', live: true, limit: 100}}));
      this.sessions.set(page.items);
    } catch {
      this.sessionsFailed.set(true);
    } finally {
      this.sessionsLoading.set(false);
    }
  }

  protected onClose(close: StepClose): void {
    const step = this.closing();
    if (!step) return;
    const body = {event: 'close' as const, outcome: close.outcome, glyph: close.glyph, ...(close.text ? {text: close.text} : {}), ...(close.results.length ? {results: [...close.results]} : {})};
    void this.send(step, 'close', body, null, close.outcome);
  }

  protected onReason(reason: string): void {
    const asked = this.reasonMove();
    if (!asked) return;
    void this.send(asked.step, asked.move, {event: asked.move, reason}, null);
  }

  protected async onCarry(target: Session): Promise<void> {
    const run = this.run();
    this.dialogBusy.set(true);
    this.carryFailure.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/runs/{runId}:carry', {path: {runId: run.id}, body: {session: target.id}, idempotencyKey: newIdempotencyKey()}));
      await this.readRun().catch(() => null);
      this.toasts.show(`Carried ${run.goal.text} into ${sessionName(target)}.`);
      this.trigger = null;
      this.carryDialog().close();
      this.changed.emit();
      this.view()?.focusStatus();
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      let carriedInto: {session: string; at: string} | undefined;
      if (slug === 'transition-not-allowed') {
        const after = await this.readRun().catch(() => null);
        const into = after?.session ? this.sessions().find((one) => one.id === after.session) : undefined;
        if (into) carriedInto = {session: sessionName(into), at: timePhrase(this.clock.now(), this.clock.now(), this.zone).replace(/^today at /, '')};
        this.carryOver.set(true);
        this.changed.emit();
      }
      const where = target.project ? (this.projectNames().get(target.project.id) ?? target.project.key) : null;
      this.carryFailure.set(carryRefusal(failure, {run: run.goal.text, owner: run.owner.display_name, session: sessionName(target), sessionProject: where, project: this.projectName() ?? 'its project', carriedInto}));
      // The list was older than a session's project, or the session ended: read it again.
      if (slug === 'run-in-another-project' || slug === 'not-found') {
        await this.loadSessions();
        if (slug === 'run-in-another-project') this.carryFailure.set(carryRefusal(failure, {run: run.goal.text, owner: run.owner.display_name, session: sessionName(target), sessionProject: this.whereNow(target) ?? where, project: this.projectName() ?? 'its project'}));
      }
    } finally {
      this.dialogBusy.set(false);
    }
  }

  protected returnFocus(): void {
    const trigger = this.trigger;
    this.trigger = null;
    this.reasonMove.set(null);
    this.closing.set(null);
    if (trigger?.isConnected) trigger.focus();
  }

  private whereNow(target: Session): string | null {
    const now = this.sessions().find((one) => one.id === target.id)?.project;
    return now ? (this.projectNames().get(now.id) ?? now.key) : null;
  }

  private readRun(): Promise<Run> {
    return firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: this.run().id}}));
  }

  /** One transitionStep call: busy words in place (Start, Unblock) or in the dialog, then a toast or the refusal. */
  private async send(step: Step, act: 'start' | StepMove, body: {event: StepMove | 'start'; [field: string]: unknown}, busyWords: string | null, outcome?: string): Promise<void> {
    const inDialog = busyWords === null;
    if (inDialog) this.dialogBusy.set(true);
    else {
      this.current.set({busy: {step: step.id, words: busyWords, slow: false}});
      this.slowTimer = setTimeout(() => this.current.update((state) => (state.busy ? {...state, busy: {...state.busy, slow: true}} : state)), SLOW_MS);
    }
    try {
      await firstValueFrom(
        this.api.post('/v1/runs/{runId}/steps/{stepId}/transitions', {path: {runId: this.run().id, stepId: step.id}, body: body as never, idempotencyKey: newIdempotencyKey()}),
      );
      const after = await this.readRun().catch(() => null);
      this.stopSlow();
      this.current.set({});
      this.toasts.show(actToast(act, step, after ?? this.run(), outcome));
      this.changed.emit();
      if (inDialog) this.closeDialogs();
      else if (act === 'start') this.view()?.focusStep(step.number);
    } catch (error) {
      const failure = toApiError(error);
      const after = await this.readRun().catch(() => null);
      this.stopSlow();
      this.refused(act, failure, step, after);
    } finally {
      this.dialogBusy.set(false);
    }
  }

  private refused(act: 'start' | StepMove, failure: ApiError, step: Step, after: Run | null): void {
    const fresh = after?.steps.find((one) => one.id === step.id) ?? step;
    const reader = this.session.me()?.member.id ?? null;
    const words = stepRefusal(act, failure, fresh, after ?? this.run(), {project: this.projectName(), reader, now: this.clock.now(), zone: this.zone});
    const slug = failure.problem ? problemSlug(failure.problem) : null;
    // A step someone moved first has other moves now: the dialog closes and the step says it in place.
    const inDialog = act !== 'start' && act !== 'unblock' && slug !== 'transition-not-allowed';
    if (inDialog && act === 'close') this.closeFailure.set(closeRefusal(failure, fresh));
    else if (inDialog) this.reasonFailure.set(words);
    else {
      // Focus returns to Move step n, or to the step's row when the step as baton reads it now has no menu.
      if (act !== 'start' && !stepControls(fresh, after ?? this.run(), reader, false)?.moves.length) {
        this.trigger = null;
        this.view()?.focusStep(step.number);
      }
      this.closeDialogs();
      this.current.set({refusal: {step: step.id, text: words}});
    }
    if (after) this.changed.emit();
  }

  private closeDialogs(): void {
    if (this.closeDialog().isOpen) this.closeDialog().close();
    const reason = this.reasonDialog();
    if (reason?.isOpen) reason.close();
  }

  private stopSlow(): void {
    if (this.slowTimer) clearTimeout(this.slowTimer);
    this.slowTimer = null;
  }
}
