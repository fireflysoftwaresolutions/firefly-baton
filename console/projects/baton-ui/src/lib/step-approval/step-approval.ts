import {ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import type {Attribution, Request, Result, ResultMark, Run, Step} from '../api';
import {Banner} from '../banner/banner';
import {Icon} from '../icon/icon';
import {FailureLine} from '../problem/failure-line';
import type {Said} from '../problem/said';
import {resultTitle} from '../run-view/run-view-model';
import {count, listOf} from '../text/words';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {absoluteTime, timePhrase} from '../time/format';
import {BusyButton} from '../busy-button/busy-button';

/** One thing the approver approves against: a check the step requires, or a result when it requires none (D124). */
export interface EvidenceOption {
  readonly id: string;
  readonly label: string;
}

const KIND_WORDS: Record<Result['kind'], string> = {
  commit: 'commit',
  pull_request: 'pull request',
  ci_run: 'CI run',
  release_tag: 'release',
  deployment: 'deployment',
  document_version: 'document version',
  file: 'file',
  test_report: 'test report',
  dataset_version: 'dataset version',
  analysis: 'analysis',
  finding: 'finding',
  decision: 'decision',
  report: 'report',
  deck: 'deck',
};
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const by = (attribution: Attribution | null | undefined) => {
  if (!attribution?.member) return 'Someone outside baton';
  return attribution.agent ? `${attribution.member.display_name} · ${attribution.agent.label ?? 'an agent'}` : attribution.member.display_name;
};

/** "Uses 2 findings whose source changed: DE fees and ES fees.", one line per kind of mark. */
export function markSentences(marks: readonly ResultMark[]): string[] {
  const lines: string[] = [];
  const names = (group: readonly ResultMark[]) => {
    const named = group.map((one) => one.result?.title ?? (one.result ? 'a finding without a topic' : null)).filter((one): one is string => !!one);
    return named.length === group.length ? `: ${listOf(named)}.` : '.';
  };
  const changed = marks.filter((one) => one.mark === 'source_changed');
  const missing = marks.filter((one) => one.mark === 'source_missing');
  const inputs = marks.filter((one) => one.mark === 'input_changed');
  if (changed.length) lines.push(`Uses ${count(changed.length, 'finding')} whose source changed${names(changed)}`);
  if (missing.length) lines.push(`Uses ${count(missing.length, 'finding')} whose source is missing${names(missing)}`);
  if (inputs.length) lines.push(`Built on ${inputs.length === 1 ? 'an analysis' : `${inputs.length} analyses`} whose input changed${names(inputs)}`);
  return lines;
}

/** The approver's inputs line: its words, or its lead and the inputs it names, each to link to its record. */
export interface ApproverInputsLine {
  readonly text: string;
  readonly refused: boolean;
  readonly lead: string | null;
  readonly named: readonly {readonly id: string; readonly name: string; readonly before: string}[];
  readonly after: string;
}

/**
 * What the approver wrote of the step's inputs, between the marks and the evidence (D78, D127, AC-427): none, which of
 * them by name (the server lists the first 20 and counts them all), or, when they produced what the step approves,
 * that they cannot approve it. Null when the request does not carry it (a list or a past moment omits it).
 */
export function approverInputsLine(inputs: Request['approver_inputs'] | null | undefined, project: string | null, results: readonly Result[] = []): ApproverInputsLine | null {
  if (!inputs) return null;
  const plain = (text: string, refused = false): ApproverInputsLine => ({text, refused, lead: null, named: [], after: ''});
  if (inputs.produced.length) {
    const ask = `so you cannot approve it. Ask another maintainer of ${project ?? 'this project'}.`;
    if (inputs.produced.length > 1) return plain(`You wrote or checked ${inputs.produced.length} of the results this step approves, ${ask}`, true);
    // Produced also covers a check they ran (R33.6): say ran when the result is another's and its check is theirs.
    const one = inputs.produced[0];
    const kind = one.kind.replace(/_/g, ' ');
    const result = results.find((candidate) => candidate.id === one.id);
    const check = result && result.attribution?.member?.id !== inputs.member.id ? result.checks?.find((candidate) => candidate.ran_by?.member?.id === inputs.member.id) : undefined;
    return plain(check ? `You ran the ${check.kind.replace(/_/g, ' ')} of the ${kind} this step approves, ${ask}` : `You wrote the ${kind} this step approves, ${ask}`, true);
  }
  if (!inputs.wrote_count) return plain('You wrote none of its inputs.');
  const more = inputs.wrote_count - inputs.wrote.length;
  const last = inputs.wrote.length - 1;
  const named = inputs.wrote.map((one, index) => ({id: one.id, name: one.title ?? 'a finding without a topic', before: index === 0 ? '' : index === last && more <= 0 ? ' and ' : ', '}));
  const lead = `You wrote ${inputs.wrote_count} of its ${inputs.inputs} inputs: `;
  const after = `${more > 0 ? ` and ${more} more` : ''}.`;
  return {text: `${lead}${named.map((one) => one.before + one.name).join('')}${after}`, refused: false, lead, named, after};
}

/**
 * The inbox's approval of a run step (docs/design/run-view.md, AC-276): the marks of what the step uses first, then
 * what the approver wrote of its inputs (D78, D127), then the evidence to approve against, all checked by default.
 * The approver approves here, never on the run (D115). The page answers the request; this says what it approves.
 */
@Component({
  selector: 'bt-step-approval',
  imports: [Banner, BusyButton, FailureLine, Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <p class="sub">
      {{ step().name }}@if (playbook(); as playbook) { · {{ playbook }}} · <a [routerLink]="['/runs', run().id]" [queryParams]="{step: step().number}">Open the run at step {{ step().number }}</a>
    </p>
    @if (asked(); as asked) {
      <p class="sub">{{ asked }}</p>
    }
    @if (sentences().length) {
      <bt-banner class="marks-banner" tone="warning" icon="file-diff" live="none">
        <ul class="mark-lines">
          @for (line of sentences(); track $index) {
            <li>{{ line }}</li>
          }
        </ul>
      </bt-banner>
    } @else {
      <p class="unchanged"><bt-icon name="circle-check" [size]="16" />Every record it uses is unchanged since its check.</p>
    }
    @if (wrote(); as wrote) {
      @if (wrote.lead) {
        <p class="wrote">{{ wrote.lead }}@for (one of wrote.named; track one.id) {<ng-container>{{ one.before }}</ng-container>@if (historyLink(); as link) {<a [routerLink]="link" [queryParams]="{from: 'result:' + one.id}" dir="auto">{{ one.name }}</a>} @else {<bdi>{{ one.name }}</bdi>}}{{ wrote.after }}</p>
      } @else {
        <p class="wrote">{{ wrote.text }}</p>
      }
    }
    @if (request()) {
    <form class="decide" (submit)="$event.preventDefault(); submit()">
      @if (!wrote()?.refused) {
        <fieldset class="evidence">
          <legend>Approve against this evidence</legend>
          @for (option of options(); track option.id) {
            <label class="check">
              <input type="checkbox" [checked]="chosen().has(option.id)" (change)="toggle(option.id, $any($event.target).checked)" />
              <span>{{ option.label }}</span>
            </label>
          } @empty {
            <p class="muted">This step has no check or result to approve against yet.</p>
          }
        </fieldset>
        @if (options().length && !chosen().size) {
          <p class="hint" id="evidence-hint">Choose at least one check to approve against.</p>
        }
      }
      @if (error(); as error) {
        <bt-failure-line class="error-line" quiet [said]="error" />
      }
      <div class="actions">
        <button type="button" class="btn" [disabled]="busy()" (click)="reject.emit()">Reject…</button>
        @if (!wrote()?.refused) {
          <button type="submit" class="btn primary" [disabled]="!chosen().size" [btBusy]="busy()" btWorking="Approving…" [attr.aria-describedby]="chosen().size ? null : 'evidence-hint'">{{ busy() ? 'Approving…' : 'Approve' }}</button>
        }
      </div>
    </form>
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-3);
      text-wrap: pretty;
    }
    .sub,
    .unchanged,
    .wrote,
    .hint {
      margin: 0;
    }
    /* What the step uses, its marks and the approver's own inputs, is one group; the evidence to approve against is the
       next, so the space before it is larger (DESIGN.md: inside is smaller). The marks banner's own margin is off in
       system.css. */
    .decide {
      margin-top: var(--space-3);
    }
    .sub {
      font: var(--type-body);
      color: var(--muted);
    }
    .mark-lines {
      margin: 0;
      padding: 0;
      list-style: none;
      display: grid;
      gap: var(--space-1);
      text-wrap: pretty;
    }
    .unchanged {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .unchanged bt-icon {
      color: var(--item-done-ink);
    }
    .hint {
      font: var(--type-caption);
      color: var(--muted);
    }
    .decide {
      display: grid;
      gap: var(--space-3);
    }
    fieldset {
      border: 0;
      padding: 0;
      margin: 0;
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    legend {
      font: var(--type-label);
      margin-bottom: var(--space-2);
      padding: 0;
    }
    .muted {
      margin: 0;
      color: var(--muted);
    }
    .error-line {
      margin: 0;
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
  `,
})
export class StepApproval {
  readonly run = input.required<Run>();
  readonly step = input.required<Step>();
  /** The approval request, with the approver's inputs when the contract carries them; null once it is answered. */
  readonly request = input<Request | null>(null);
  /** The marks as read now (they are computed when read, R44.4); the step's own when not given. */
  readonly marks = input<readonly ResultMark[] | null>(null);
  /** The results the step produced, with their checks. */
  readonly results = input<readonly Result[]>([]);
  /** "Market and desk research, version 1". */
  readonly playbook = input<string | null>(null);
  /** The run's project by name, for whom a self-approver asks instead. */
  readonly project = input<string | null>(null);
  /** The project's History, where each input the approver wrote links to its record (D873); null shows names only. */
  readonly historyLink = input<readonly string[] | null>(null);
  readonly busy = input(false);
  /** The refusal of the reader's last decision: a plain sentence, or one with baton's failure behind it. */
  readonly error = input<string | Said | null>(null);
  readonly approve = output<readonly string[]>();
  readonly reject = output<void>();

  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly chosen = signal<ReadonlySet<string>>(new Set());

  protected readonly sentences = computed(() => markSentences(this.marks() ?? this.step().marks ?? []));
  protected readonly wrote = computed(() => approverInputsLine(this.request()?.approver_inputs, this.project(), this.results()));
  protected readonly asked = computed(() => {
    const request = this.request();
    if (!request) return null;
    const now = this.clock.now();
    const asker = request.from.member;
    const who = asker ? (asker.id === this.run().owner.id ? `${asker.display_name}, the run’s owner` : asker.display_name) : 'baton';
    const due = request.due_at ? ` · due ${absoluteTime(new Date(request.due_at), now, this.zone)}` : '';
    return `Asked by ${who}, ${timePhrase(new Date(request.created_at), now, this.zone)}${due}`;
  });
  /** The checks of the step's results; the results themselves when the step requires no check (D124). */
  protected readonly options = computed<EvidenceOption[]>(() => {
    const now = this.clock.now();
    const results = this.results();
    const checks = results.flatMap((result) => (result.checks ?? []).map((check) => ({check, result})));
    if (checks.length) {
      return checks.map(({check, result}) => ({
        id: check.id,
        label: `${capital((check.kind ?? 'check').replace(/_/g, ' '))} of ${resultTitle(result)} · ${by(check.ran_by)} · ${check.outcome} · ${absoluteTime(new Date(check.ran_at), now, this.zone)}`,
      }));
    }
    return results.map((result) => ({id: result.id, label: `${capital(KIND_WORDS[result.kind])} ${resultTitle(result)} · ${by(result.attribution)} · ${result.state} · ${absoluteTime(new Date(result.recorded_at), now, this.zone)}`}));
  });

  constructor() {
    // Every option is checked by default; a new read keeps what the approver chose of the options that remain.
    let known = new Set<string>();
    effect(() => {
      const ids = this.options().map((one) => one.id);
      untracked(() => {
        const next = new Set([...this.chosen()].filter((id) => ids.includes(id)));
        for (const id of ids) if (!known.has(id)) next.add(id);
        known = new Set(ids);
        this.chosen.set(next);
      });
    });
  }

  protected toggle(id: string, on: boolean): void {
    this.chosen.update((set) => {
      const next = new Set(set);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  protected submit(): void {
    if (!this.chosen().size) return;
    this.approve.emit(this.options().map((one) => one.id).filter((id) => this.chosen().has(id)));
  }
}

/** "step 8 of EU fee benchmarks", for the page's heading and toasts. */
export function stepOfRun(step: Pick<Step, 'number'>, run: Pick<Run, 'goal'>): string {
  return `step ${step.number} of ${run.goal.text}`;
}
