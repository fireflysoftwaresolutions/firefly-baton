import {ChangeDetectionStrategy, Component, ElementRef, Injector, ViewEncapsulation, afterNextRender, afterRenderEffect, computed, effect, inject, input, linkedSignal, output, signal, untracked} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {RouterLink} from '@angular/router';
import type {AuthoredText, Result, Run, Step} from '../api';
import {AuthoredTextBlock} from '../authored-text/authored-text';
import {Command} from '../command/command';
import {Icon} from '../icon/icon';
import {Meter} from '../meter/meter';
import {FailureLine} from '../problem/failure-line';
import type {Said} from '../problem/said';
import {StateChip} from '../state-chip/state-chip';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {calendarDay} from '../time/format';
import {Time} from '../time/time';
import {
  approvalLines,
  closesAs,
  endedLine,
  expandedByDefault,
  factOf,
  foldOf,
  leftOpenFold,
  markLines,
  moveLabel,
  nowWords,
  outcomeWord,
  producedHeading,
  resultTitle,
  runFacts,
  statusCounts,
  stepControls,
  toClose,
  toStart,
  waitsFor,
  whoWords,
  type StepAsk,
  type StepMove,
} from './run-view-model';

/** The pinned playbook as the status line names it: its title, version, and the latest published version. */
export interface RunPlaybook {
  readonly title: string;
  readonly version: number;
  /** The latest published version; null when the console does not know it. */
  readonly latest: number | null;
  readonly link: readonly string[] | null;
  /** The pinned version's withdrawal when Run.playbook_withdrawn_by names its fix: when, and the reason given. */
  readonly withdrawn?: {readonly on: string | null; readonly reason: AuthoredText | null} | null;
}

/** What the host's run controls are doing now (D1122): null offers none, as a read-only host does. */
export interface RunControlsState {
  /** The step a call is sending for, with the busy words its button reads ("Starting step 6…"); slow after 10 s. */
  readonly busy?: {readonly step: string; readonly words: string; readonly slow: boolean} | null;
  /** A refusal of the step's last call, said in place under its controls, with baton's failure behind it for Copy details. */
  readonly refusal?: {readonly step: string; readonly text: string | Said} | null;
}

/** An orphaned run's banner for its owner (docs/design/run-view.md, Carry into a session…). */
export interface CarryBanner {
  readonly lead: string;
  readonly next: string;
  /** baton run carry run_…, to copy. */
  readonly command: string;
  /** The view's one amber button, since nothing runs until it is carried. */
  readonly primary: boolean;
}

/** The reader asked to start or move a step; trigger is the control that asked, where focus returns. */
export interface StepAct {
  readonly step: Step;
  readonly act: 'start' | StepMove;
  readonly trigger: HTMLElement;
}

const KIND_WORDS: Record<Result['kind'], string> = {
  commit: 'Commit',
  pull_request: 'Pull request',
  ci_run: 'CI run',
  release_tag: 'Release',
  deployment: 'Deployment',
  document_version: 'Document version',
  file: 'File',
  test_report: 'Test report',
  dataset_version: 'Dataset version',
  analysis: 'Analysis',
  finding: 'Finding',
  decision: 'Decision',
  report: 'Report',
  deck: 'Deck',
};
const MARK_CHIP: Record<string, string> = {source_changed: 'sourceChanged', source_missing: 'sourceMissing', input_changed: 'inputChanged'};

/** Native focusgroup arrows a menu by itself; without it, the menu's own keys do (Modern Web Guidance, menu). */
const NATIVE_FOCUSGROUP = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

/**
 * The Run view (docs/design/run-view.md, D421, D422): where a run stands and who or what it waits for now. The status
 * line answers how far; the open step, expanded, says who has it or who it waits for; the closed steps before it fold
 * into one row; what the run produced follows. It links to the inbox and to Who does what, and shows a command only
 * to the person who may run it. With the host's run controls (D1122) the step's assignee and the run's owner start and
 * move a step here, and the owner carries an orphaned run from its banner; the view only asks, and the host sends.
 * A past moment shows no command, no control and no amber button.
 */
@Component({
  selector: 'bt-run-view',
  imports: [AuthoredTextBlock, Command, FailureLine, Icon, Meter, NgTemplateOutlet, RouterLink, StateChip, Time],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  styleUrl: './run-view.css',
  templateUrl: './run-view.html',
  host: {class: 'run-view'},
})
export class RunView {
  readonly run = input.required<Run>();
  /** The reader's member id. */
  readonly reader = input<string | null>(null);
  /** The reader's open requests on the run's steps. */
  readonly asks = input<readonly StepAsk[]>([]);
  /** The results of the run's steps, for What it produced. */
  readonly results = input<readonly Result[]>([]);
  readonly playbook = input<RunPlaybook | null>(null);
  /** The reader owns the run or maintains its project; null reads the run's owner. */
  readonly steers = input<boolean | null>(null);
  /** A past moment the reader looks at (AC-265). */
  readonly past = input(false);
  /** The step the address names (?step=8): expanded, scrolled under the header, its row focused, once a visit. */
  readonly focus = input<number | null>(null);
  /** Where a result's trace opens (History), with ?from=result:<id>. */
  readonly traceLink = input<readonly string[] | null>(null);
  /** The run controls the host offers and what they are doing; null for none. */
  readonly controls = input<RunControlsState | null>(null);
  /** The orphaned run's banner, for its owner; null for none. */
  readonly carry = input<CarryBanner | null>(null);
  readonly act = output<StepAct>();
  readonly carryRun = output<HTMLElement>();

  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);

  /** Steps the reader opened or closed, by id: a live update never folds what the reader opened. */
  private readonly toggled = signal<ReadonlyMap<string, boolean>>(new Map());
  protected readonly foldOpen = signal(false);
  protected readonly leftOpen = signal(false);
  /** Notes the reader unfolded with Show the whole note. */
  protected readonly wholeNotes = signal<ReadonlySet<string>>(new Set());
  /** Notes cut at three lines: only those offer Show the whole note. */
  protected readonly longNotes = signal<ReadonlySet<string>>(new Set());

  protected readonly now = computed(() => this.clock.now());
  protected readonly counts = computed(() => statusCounts(this.run()));
  protected readonly nowLine = computed(() => nowWords(this.run()));
  protected readonly ended = computed(() => endedLine(this.run(), this.now(), this.zone));
  /** The run and step the address's ?step= last focused, so the focus applies once for each. */
  private focusedStep: {readonly run: string; readonly step: number} | null = null;
  /**
   * The steps the fold held when the reader began looking at this run in the present: a live update never moves a
   * step that closes into it (docs/design/run-view.md, Live updates). Another run, or a past moment, folds afresh.
   */
  private readonly foldedAtVisit = linkedSignal<{run: Run; past: boolean}, ReadonlySet<string>>({
    source: () => ({run: this.run(), past: this.past()}),
    computation: ({run, past}, previous) =>
      previous && !past && !previous.source.past && previous.source.run.id === run.id ? previous.value : new Set(foldOf(run)?.steps.map((one) => one.id)),
  });
  protected readonly fold = computed(() => foldOf(this.run(), this.foldedAtVisit()));
  /**
   * The steps shown open by default at any read of this visit in the present: a live update never collapses one under
   * the reader, as when a step closes while she looks at it, so its refusal and its moves stay in view. The next
   * visit, another run, or a past moment opens afresh.
   */
  private readonly openedAtVisit = linkedSignal<{run: Run; past: boolean; focus: number | null}, ReadonlySet<string>>({
    source: () => ({run: this.run(), past: this.past(), focus: this.focus()}),
    computation: ({run, past, focus}, previous) => {
      const kept = previous && !past && !previous.source.past && previous.source.run.id === run.id ? previous.value : [];
      return new Set([...kept, ...run.steps.filter((one) => expandedByDefault(one, run, focus)).map((one) => one.id)]);
    },
  });
  protected readonly openFold = computed(() => leftOpenFold(this.run()));
  protected readonly produced = computed(() => [...this.results()].sort((a, b) => b.recorded_at.localeCompare(a.recorded_at) || a.id.localeCompare(b.id)));
  protected readonly producedTitle = computed(() => producedHeading(this.results(), this.run()));
  protected readonly stepNumberOf = computed(() => new Map(this.run().steps.map((one) => [one.id, one.number])));
  /** The steps the list shows itself, after the fold and before the left-open fold. */
  protected readonly listed = computed(() => {
    const hidden = new Set([...(this.fold()?.steps ?? []), ...(this.openFold()?.steps ?? [])].map((one) => one.id));
    return this.run().steps.filter((one) => !hidden.has(one.id));
  });
  protected readonly facts = computed(() => runFacts(this.run(), this.now(), this.zone));
  /** The pinned playbook version withdrawn and fixed by a later one (D114, AC-281): when and why, in an info line. */
  protected readonly withdrawn = computed(() => {
    const run = this.run();
    const fixed = Number(/@(\d+)$/.exec(run.playbook_withdrawn_by ?? '')?.[1]);
    if (!run.playbook_withdrawn_by || !Number.isFinite(fixed)) return null;
    const playbook = this.playbook();
    const version = playbook?.version ?? Number(/@(\d+)$/.exec(run.playbook ?? '')?.[1]);
    const stays = `this run stays on version ${version}, as its steps say.`;
    const on = playbook?.withdrawn?.on ? calendarDay(new Date(playbook.withdrawn.on), this.now(), this.zone) : null;
    // The facts line names the fix when it names the playbook; without it, this line says it.
    const what = !playbook ? `Its playbook's version ${version} was withdrawn and fixed by version ${fixed}; ${stays}` : on ? `Withdrawn on ${on}; ${stays}` : `${stays.charAt(0).toUpperCase()}${stays.slice(1)}`;
    return {
      what,
      reason: playbook?.withdrawn?.reason ?? null,
      link: playbook?.link ?? null,
      fixed,
    };
  });
  protected readonly versionWords = computed(() => {
    const playbook = this.playbook();
    if (!playbook) return null;
    if (playbook.latest === null) return `version ${playbook.version}`;
    if (playbook.latest > playbook.version) return `version ${playbook.version}; version ${playbook.latest} is published, and this run stays on version ${playbook.version}`;
    return `version ${playbook.version}, the latest`;
  });

  constructor() {
    // A note offers Show the whole note only when three lines cut it, at the width it has now.
    afterRenderEffect(() => {
      this.run();
      this.wholeNotes();
      this.toggled();
      const cut = new Set<string>();
      for (const note of this.host.nativeElement.querySelectorAll<HTMLElement>('.note[data-note]:not(.whole)')) {
        if (note.scrollHeight > note.clientHeight + 1) cut.add(note.dataset['note']!);
      }
      const known = this.longNotes();
      if (cut.size !== known.size || [...cut].some((id) => !known.has(id))) this.longNotes.set(cut);
    });
    // ?step= opens its step (and the fold that holds it), then moves focus to its row under the sticky header, once
    // for each run and step the address names: a live re-read of the run leaves focus where the reader moved it, such
    // as on Move step n after her own close.
    effect(() => {
      const focus = this.focus();
      const run = this.run();
      if (focus === null) {
        this.focusedStep = null;
        return;
      }
      untracked(() => {
        const target = run.steps.find((one) => one.number === focus);
        if (!target || (this.focusedStep?.run === run.id && this.focusedStep.step === focus)) return;
        this.focusedStep = {run: run.id, step: focus};
        if (this.fold()?.steps.some((one) => one.id === target.id)) this.foldOpen.set(true);
        if (this.openFold()?.steps.some((one) => one.id === target.id)) this.leftOpen.set(true);
        afterNextRender(
          () => {
            const row = this.host.nativeElement.querySelector<HTMLElement>(`#step-${target.number} > details > summary`);
            row?.scrollIntoView({block: 'start'});
            row?.focus({preventScroll: true});
          },
          {injector: this.injector},
        );
      });
    });
  }

  protected isOpen(step: Step): boolean {
    return this.toggled().get(step.id) ?? this.openedAtVisit().has(step.id);
  }

  protected onToggle(step: Step, event: Event): void {
    const open = (event.target as HTMLDetailsElement).open;
    if (open === this.isOpen(step)) return;
    this.toggled.update((map) => new Map(map).set(step.id, open));
  }

  protected onFold(which: 'before' | 'left', event: Event): void {
    const open = (event.target as HTMLDetailsElement).open;
    (which === 'before' ? this.foldOpen : this.leftOpen).set(open);
  }

  protected who(step: Step): string {
    return whoWords(step);
  }

  protected fact(step: Step): string | null {
    return factOf(step, this.run(), this.now(), this.zone);
  }

  protected waits(step: Step) {
    return waitsFor(step, this.run(), {reader: this.reader(), asks: this.asks(), past: this.past(), steers: this.steers() ?? undefined, controls: this.controls() !== null, now: this.now(), zone: this.zone});
  }

  protected starts(step: Step) {
    return step.state === 'done' || step.state === 'skipped' ? [] : toStart(step, this.run());
  }

  protected closes(step: Step) {
    return toClose(step);
  }

  protected marks(step: Step) {
    return markLines(step);
  }

  protected approvals(step: Step) {
    return approvalLines(step, this.now(), this.zone);
  }

  /** Each outcome and where it leads, one line each: only when the step may close more than one way. */
  protected closing(step: Step): string[] {
    return closesAs(step, this.run());
  }

  protected closedAs(step: Step): string | null {
    return step.state === 'done' && step.outcome && step.outcome !== 'done' ? outcomeWord(step.outcome) : null;
  }

  /** The marks a step's row shows after its state chip: at most one; the open step's Marks part lists every one. */
  protected rowMarks(step: Step) {
    return (step.marks ?? []).slice(0, 1);
  }

  protected moreMarks(step: Step): number {
    return Math.max(0, (step.marks?.length ?? 0) - 1);
  }

  protected stepResults(step: Step): Result[] {
    const ids = new Set(step.results ?? []);
    return this.results().filter((one) => ids.has(one.id));
  }

  protected resultName(result: Result): string {
    return resultTitle(result);
  }

  protected kindWord(result: Result): string {
    return KIND_WORDS[result.kind];
  }

  protected markChip(mark: string): string {
    return MARK_CHIP[mark] ?? 'sourceChanged';
  }

  protected resultStep(result: Result): number | null {
    return result.step ? (this.stepNumberOf().get(result.step) ?? null) : null;
  }

  protected resultWho(result: Result): string {
    const by = result.attribution;
    if (!by?.member) return 'Someone outside baton';
    return by.agent ? `${by.member.display_name} · ${by.agent.label ?? 'an agent'}` : by.member.display_name;
  }

  protected toggleNote(id: string): void {
    this.wholeNotes.update((set) => {
      const next = new Set(set);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  protected readonly nativeFocusgroup = NATIVE_FOCUSGROUP;
  /** The controls of each step, for this reader now; none when the host offers none. */
  protected readonly stepControlsOf = computed(() => {
    const offered = this.controls() !== null;
    const reader = this.reader();
    const past = this.past();
    const run = this.run();
    return new Map(run.steps.map((one) => [one.id, offered ? stepControls(one, run, reader, past) : null]));
  });
  /**
   * The step whose action is the view's one amber button: none while the orphaned run's banner takes it; else the
   * lowest-numbered step that is ready for the reader herself, or that waits for her in her inbox.
   */
  protected readonly amber = computed(() => {
    if (this.carry()?.primary) return null;
    const reader = this.reader();
    const run = this.run();
    const first = run.steps.find((one) => (this.stepControlsOf().get(one.id)?.start && one.assignee?.member?.id === reader) || this.waits(one)?.action?.kind === 'inbox');
    return first?.id ?? null;
  });

  protected controlsOf(step: Step) {
    return this.stepControlsOf().get(step.id) ?? null;
  }

  /** The assignee's command beside Start step n: the same start from a terminal. */
  protected startCommand(step: Step): string | null {
    return this.controlsOf(step)?.start && step.assignee?.member?.id === this.reader() ? `baton step start ${step.id}` : null;
  }

  protected busyOn(step: Step): string | null {
    const busy = this.controls()?.busy;
    return busy?.step === step.id ? busy.words : null;
  }

  protected slowOn(step: Step): boolean {
    const busy = this.controls()?.busy;
    return busy?.step === step.id && busy.slow;
  }

  protected refusalOn(step: Step): string | Said | null {
    const refusal = this.controls()?.refusal;
    return refusal?.step === step.id ? refusal.text : null;
  }

  protected moveWords(move: StepMove, step: Step): string {
    return moveLabel(move, step);
  }

  protected onStart(step: Step, event: Event): void {
    if (this.controls()?.busy) return;
    this.act.emit({step, act: 'start', trigger: event.currentTarget as HTMLElement});
  }

  protected onMove(step: Step, move: StepMove, menu: HTMLElement, trigger: HTMLElement): void {
    if (this.controls()?.busy) return;
    menu.hidePopover();
    trigger.focus({preventScroll: true});
    this.act.emit({step, act: move, trigger});
  }

  /** A keyboard open enters the menu on its first move; Arrow Down opens it from the trigger too (menu guide). */
  private enterOnOpen = false;

  protected onTriggerKey(event: KeyboardEvent, menu: HTMLElement): void {
    if (event.key === 'Enter' || event.key === ' ') {
      this.enterOnOpen = true;
      return;
    }
    if (event.key !== 'ArrowDown') return;
    event.preventDefault();
    if (menu.matches(':popover-open')) this.firstItem(menu)?.focus();
    else {
      this.enterOnOpen = true;
      (event.currentTarget as HTMLButtonElement).click();
    }
  }

  protected onMenuToggle(event: ToggleEvent, menu: HTMLElement, trigger: HTMLElement): void {
    const open = event.newState === 'open';
    trigger.setAttribute('aria-expanded', String(open));
    if (open && this.enterOnOpen) this.firstItem(menu)?.focus();
    this.enterOnOpen = false;
  }

  /** Without native focusgroup: Up, Down, Home and End move among the menu's moves, wrapping. */
  protected onMenuKey(event: KeyboardEvent, menu: HTMLElement): void {
    if (this.nativeFocusgroup || !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const items = [...menu.querySelectorAll<HTMLButtonElement>('button')];
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    if (current < 0) return;
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length;
    event.preventDefault();
    items[next].focus({preventScroll: true});
  }

  private firstItem(menu: HTMLElement): HTMLButtonElement | null {
    return menu.querySelector<HTMLButtonElement>('button');
  }

  /** After a step started or moved, focus goes to its row, where the reader reads what changed. */
  focusStep(number: number): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>(`#step-${number} > details > summary`)?.focus(), {injector: this.injector});
  }

  /** After a carry, focus goes to the status line, which now says where the run runs. */
  focusStatus(): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('.status-line')?.focus(), {injector: this.injector});
  }

  protected spoken(step: Step): string {
    const state = step.state === 'unverified' ? 'unverified' : step.state;
    return `${step.number}, ${step.name}, ${state}`;
  }
}
