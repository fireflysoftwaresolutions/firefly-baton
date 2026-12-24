import {ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Clock, READER_TIME_ZONE, StateChip, listOf, waitsFor, type PlaybookSummary, type Run, type Step, type StepAsk, type WorkItem} from 'baton-ui';
import {BatonApi} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {itemRuns, pinnedPlaybook} from './item-run';

/** Steps a run is at now: running or blocked; a pending step is next. */
const AT = new Set<Step['state']>(['running', 'blocked', 'unverified']);

/** The open step's needs, each once, as the run's playbook states them: its close rule with its progress. */
export function closeRule(run: Run): string[] {
  if (run.state === 'done' || run.state === 'ended') return [];
  const open = run.steps.find((one) => AT.has(one.state)) ?? null;
  return [...new Set((open?.needs ?? []).map((need) => need.detail))];
}

/** What done still needs, from the open step's needs (docs/design/console.md, Done needs): each once, in order. */
export function doneNeeds(run: Run): string | null {
  const needs = closeRule(run).map((need) => need.charAt(0).toLowerCase() + need.slice(1));
  return needs.length ? `Done needs ${listOf(needs)}.` : null;
}

/** "Market and desk research, version 1 · step 6 of 8, Fact check · Ben Okafor · Claude Cowork": the run's playbook and where it stands. */
export function runWords(run: Run, playbook: string | null): {readonly words: string; readonly step: Step | null} {
  const step = run.state === 'done' || run.state === 'ended' ? null : (run.steps.find((one) => AT.has(one.state)) ?? run.steps.find((one) => one.state === 'pending') ?? null);
  const parts = [playbook ?? run.goal.text];
  if (step) {
    parts.push(`step ${step.number} of ${run.steps.length}, ${step.name}`);
    const who = step.assignee?.member ? (step.assignee.agent ? `${step.assignee.member.display_name} · ${step.assignee.agent.label ?? 'an agent'}` : step.assignee.member.display_name) : step.assignee?.team ? `${step.assignee.team.name} team` : 'Nobody yet';
    parts.push(who);
  }
  return {words: parts.join(' · '), step};
}

/**
 * The item's two lines under its tabs, in Details (docs/design/console.md, Work item): what done still needs, and the
 * run line, the playbook, its version and the step it is at, with Open the run. Nothing shows for an item without a run.
 * When Done when shows the run's close rule (an item with no criteria of its own), done needs is said there only.
 * While a step's approval request is open, the first line ends with it, as the Run view says it: to its approver
 * "Waits for your approval." and Open it in your inbox, where the marks and the evidence are read before approving;
 * to anyone else whose approval it waits for, with no link (AC-287).
 */
@Component({
  selector: 'bt-item-lines',
  imports: [RouterLink, StateChip],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (shown(); as shown) {
      <div class="item-lines">
        @if ((!ruleInDoneWhen() && shown.needs) || approval()) {
          <p class="done-needs">
            @if (!ruleInDoneWhen() && shown.needs; as needs) {
              {{ needs }}
            }
            @if (approval(); as wait) {
              {{ wait.line }}
              @if (wait.link; as link) {
                <a [routerLink]="link">{{ wait.label }}</a>
              }
            }
          </p>
        }
        <p class="run-line">
          <span class="label">Run</span>
          <span class="run-words">{{ shown.words }}</span>
          @if (shown.step; as step) {
            <bt-state-chip group="steps" [state]="step.state" />
          }
          <a [routerLink]="['/items', item().id, 'run']">Open the run</a>
        </p>
      </div>
    }
  `,
  // Details' two lines under the tabs: what done still needs, then the run line, where it stands and Open the run.
  styles: `
    .item-lines {
      display: grid;
      gap: var(--space-2);
      margin: calc(-1 * var(--space-4)) 0 var(--space-6);
    }
    .item-lines p {
      margin: 0;
      font: var(--type-body);
      color: var(--text);
    }
    .run-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
    }
    .label {
      font: var(--type-label);
      color: var(--muted);
    }
  `,
})
export class ItemLines {
  readonly item = input.required<WorkItem>();
  /** Done when shows the run's close rule, so this line leaves it out: done has one place. */
  readonly ruleInDoneWhen = input(false);
  /** The run's close rule and its playbook, once the run is read; an empty rule when it has none. */
  readonly rule = output<{readonly needs: readonly string[]; readonly playbook: string | null}>();
  private readonly api = inject(BatonApi);
  private readonly time = inject(TimeControl);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly run = signal<Run | null>(null);
  /** The reader's open step approval requests in the run's project, from their inbox; none at a past moment. */
  private readonly asks = signal<readonly StepAsk[]>([]);
  private readonly playbook = signal<string | null>(null);
  protected readonly shown = computed(() => {
    const run = this.run();
    if (!run) return null;
    return {needs: doneNeeds(run), ...runWords(run, this.playbook())};
  });
  /** An open approval of the step the run is at, in the Run view's words, with the request's link for its approver. */
  protected readonly approval = computed(() => {
    const run = this.run();
    const open = run?.steps.find((one) => one.state === 'running' || one.state === 'blocked');
    if (!run || !open) return null;
    const asks = this.asks();
    if (!asks.some((one) => one.step === open.id && one.kind === 'approval') && !(run.approvals_missing ?? []).includes(open.id)) return null;
    const wait = waitsFor(open, run, {reader: this.session.me()?.member.id ?? null, asks, past: this.time.active(), now: this.clock.now(), zone: this.zone});
    if (!wait) return null;
    const link = wait.action?.kind === 'inbox' ? wait.action : null;
    return {line: wait.line, link: link?.link ?? null, label: link?.label ?? ''};
  });

  constructor() {
    effect(() => {
      const item = this.item();
      const as_of = this.time.param();
      untracked(() => void this.load(item, as_of));
    });
  }

  private async load(item: WorkItem, as_of: string | undefined): Promise<void> {
    try {
      const latest = (await itemRuns(this.api, item, as_of))[0];
      if (!latest) return this.clear();
      const project = item.project?.id ?? null;
      const [run, playbooks, inbox] = await Promise.all([
        firstValueFrom(this.api.get('/v1/runs/{runId}', {path: {runId: latest.id}, query: {as_of}})),
        firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}))
          .then((page) => page.items)
          .catch(() => [] as PlaybookSummary[]),
        // The reader's approval requests, as the Run tab reads them: now only, since a past moment approves nothing.
        as_of || !project ? Promise.resolve(null) : firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, kind: 'approval', project, limit: 100}})).catch(() => null),
      ]);
      const steps = new Set(run.steps.map((one) => one.id));
      this.asks.set(
        (inbox?.items ?? [])
          .filter((one) => one.ref.startsWith('step:') && steps.has(one.ref.slice('step:'.length)))
          .map((one) => ({step: one.ref.slice('step:'.length), kind: 'approval' as const, inbox: one.id, askedAt: one.created_at})),
      );
      const pinned = pinnedPlaybook(run.playbook, playbooks);
      this.playbook.set(pinned ? `${pinned.title}, version ${pinned.version}` : null);
      this.run.set(run);
      this.rule.emit({needs: closeRule(run), playbook: pinned?.title ?? null});
    } catch {
      // The item reads as it is; only the run's two lines are left out.
      this.clear();
    }
  }

  private clear(): void {
    this.run.set(null);
    this.asks.set([]);
    this.rule.emit({needs: [], playbook: null});
  }
}
