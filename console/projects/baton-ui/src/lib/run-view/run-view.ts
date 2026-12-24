import {ChangeDetectionStrategy, Component, ElementRef, Injector, ViewEncapsulation, afterNextRender, afterRenderEffect, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {RouterLink} from '@angular/router';
import type {AuthoredText, Result, Run, Step} from '../api';
import {AuthoredTextBlock} from '../authored-text/authored-text';
import {Command} from '../command/command';
import {Icon} from '../icon/icon';
import {Meter} from '../meter/meter';
import {StateChip} from '../state-chip/state-chip';
import {Clock, READER_TIME_ZONE} from '../time/clock';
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
  nowWords,
  outcomeWord,
  producedHeading,
  resultTitle,
  runFacts,
  statusCounts,
  toClose,
  toStart,
  waitsFor,
  whoWords,
  type StepAsk,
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

/**
 * The Run view (docs/design/run-view.md, D421, D422): where a run stands and who or what it waits for now. The status
 * line answers how far; the open step, expanded, says who has it or who it waits for; the closed steps before it fold
 * into one row; what the run produced follows. Read-only (D94): it links to the inbox and to Who does what, and shows
 * a command only to the person who may run it. A past moment shows no command and no amber button.
 */
@Component({
  selector: 'bt-run-view',
  imports: [AuthoredTextBlock, Command, Icon, Meter, NgTemplateOutlet, RouterLink, StateChip, Time],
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
  /** The step the address names (?step=8): expanded, scrolled under the header, its row focused. */
  readonly focus = input<number | null>(null);
  /** Where a result's trace opens (History), with ?from=result:<id>. */
  readonly traceLink = input<readonly string[] | null>(null);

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
  protected readonly fold = computed(() => foldOf(this.run()));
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
    const on = playbook?.withdrawn?.on ? new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: this.zone}).format(new Date(playbook.withdrawn.on)) : null;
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
    // ?step= opens its step (and the fold that holds it), then moves focus to its row under the sticky header.
    effect(() => {
      const focus = this.focus();
      const run = this.run();
      if (focus === null) return;
      untracked(() => {
        const target = run.steps.find((one) => one.number === focus);
        if (!target) return;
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
    return this.toggled().get(step.id) ?? expandedByDefault(step, this.run(), this.focus());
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
    return waitsFor(step, this.run(), {reader: this.reader(), asks: this.asks(), past: this.past(), steers: this.steers() ?? undefined, now: this.now(), zone: this.zone});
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

  protected spoken(step: Step): string {
    const state = step.state === 'unverified' ? 'unverified' : step.state;
    return `${step.number}, ${step.name}, ${state}`;
  }
}
