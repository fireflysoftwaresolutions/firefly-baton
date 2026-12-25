import {Component, ElementRef, computed, inject, input, output, signal, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {
  AgentMark,
  AssigneePicker,
  Avatar,
  Banner,
  BusyButton,
  CopyDetails,
  Icon,
  TeamMark,
  Toasts,
  count,
  listOf,
  saidFor,
  type DistributionPreview,
  type DistributionUnit,
  type PickOption,
  type Plan,
  type Problem,
  type Project,
  type Said,
} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {distributionSummary, holderKey, holderWords, pickOptions} from './plan-model';

const MIN = 10;
const MAX = 500;

/**
 * Distribute (console.md, R55): the result before it applies. Three ways to choose, the preview as one row list with
 * Now, After and Why in baton's fixed words, each After a picker to override it, what stays as it is folded with
 * why, the reason shown to the people it changes, and the action that counts what it changes. A stale apply (412)
 * keeps the dialog open with the fresh preview and what changed.
 */
@Component({
  selector: 'bt-distribute-dialog',
  imports: [AgentMark, AssigneePicker, Avatar, Banner, BusyButton, CopyDetails, Icon, TeamMark],
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
  template: `
    <dialog #dialog class="wide" aria-labelledby="dd-title" (close)="onClose()">
      <form class="dlg distribute" novalidate (submit)="apply($event)">
        <h1 id="dd-title">Distribute the open work of {{ plan().title }}?</h1>
        <fieldset class="choice inline">
          <legend>Choose by</legend>
          <label class="check"><input type="checkbox" [checked]="byCapability()" (change)="setCapability($any($event.target).checked)" />Who can do it: people and agents with the capability the work names</label>
          <label class="check"><input type="checkbox" [checked]="byLoad()" (change)="setLoad($any($event.target).checked)" />Who has room: the most free capacity, and not away</label>
          <label class="check"><input type="checkbox" [checked]="reassign()" (change)="setReassign($any($event.target).checked)" />Also reassign work nobody has started</label>
        </fieldset>

        @if (stale(); as differences) {
          <bt-banner tone="warning" icon="refresh-cw" live="alert" heading="Something changed since this preview, so nothing was applied">
            {{ differences }} The preview below is new; check it and apply again.
          </bt-banner>
        }
        @if (error(); as error) {
          <bt-banner tone="danger" live="alert" [heading]="error.text">
            <bt-copy-details actions [failure]="error.failure" />
          </bt-banner>
        }

        @if (preview(); as preview) {
          @if (preview.message; as message) {
            <p class="muted">{{ message }}</p>
          } @else {
            <div class="card list preview" role="group" aria-label="The result">
              <div class="row-head" aria-hidden="true"><span>Work</span><span>Now</span><span>After</span><span>Why</span></div>
              <div class="row-list lined">
                @for (one of offered(); track one.unit.unit) {
                  <div class="row-item">
                    <span class="cell"><span class="trunc" dir="auto">{{ workWords(one) }}</span></span>
                    <span class="cell quiet" data-label="Now"><span class="trunc">{{ words(one.current) }}</span></span>
                    <span class="cell" data-label="After" [class.warn-text]="!after(one)">
                      <span class="after">
                        @if (after(one); as holder) {
                          @switch (holder.group) {
                            @case ('team') {
                              <bt-team-mark [name]="holder.name" />
                            }
                            @case ('agent') {
                              <bt-agent-mark [person]="holder.person ?? holder.name" [agent]="holder.agent ?? ''" />
                            }
                            @default {
                              <bt-avatar size="sm" [name]="holder.name" />
                            }
                          }
                        }
                        <bt-assignee-picker [label]="after(one)?.name ?? 'Stays with nobody'" [spoken]="'who does ' + workWords(one) + ' after this; change it'" [options]="options(one)" [chosen]="after(one)?.key ?? null" (picked)="override(one, $event)" />
                      </span>
                    </span>
                    <span class="cell" data-label="Why" [class.warn-text]="!after(one)" [class.quiet]="!!after(one)"><span class="trunc" [attr.title]="whyWords(one)">{{ whyWords(one) }}</span></span>
                  </div>
                }
              </div>
            </div>
          }
          @if (summary().leftAlone; as alone) {
            <details class="left-alone">
              <summary><bt-icon name="chevron-right" />{{ alone.heading }}</summary>
              <ul class="consequences">
                @for (line of alone.lines; track line) {
                  <li>{{ line }}</li>
                }
              </ul>
            </details>
          }
        } @else {
          <p class="muted" role="status">Reading who can take what…</p>
        }

        @if (summary().apply) {
          <div class="field">
            <label for="dd-reason">{{ summary().reasonLabel }}</label>
            <textarea id="dd-reason" autofocus [value]="reason()" [attr.aria-describedby]="'dd-count'" (input)="reason.set($any($event.target).value)"></textarea>
            <span class="counter" id="dd-count" [attr.data-short]="short()">{{ counter() }}</span>
          </div>
        }
        <div class="actions">
          <button class="btn" type="button" (click)="close()">Cancel</button>
          @if (summary().apply; as apply) {
            <button class="btn primary" type="submit" [disabled]="short() || !preview()?.can_apply" [btBusy]="busy()">{{ busy() ? 'Applying…' : apply }}</button>
          }
        </div>
      </form>
    </dialog>
  `,
})
export class DistributeDialog {
  readonly plan = input.required<Plan>();
  readonly project = input<Project | null>(null);
  /** Step numbers by step id, for "Step 7, Draft the summary". */
  readonly stepNumbers = input<ReadonlyMap<string, number>>(new Map());
  readonly applied = output<void>();

  private readonly api = inject(BatonApi);
  private readonly directory = inject(Directory);
  private readonly toasts = inject(Toasts);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly byCapability = signal(true);
  protected readonly byLoad = signal(true);
  protected readonly reassign = signal(false);
  protected readonly preview = signal<DistributionPreview | null>(null);
  protected readonly overrides = signal<ReadonlyMap<string, PickOption>>(new Map());
  protected readonly reason = signal('');
  protected readonly busy = signal(false);
  /** What changed since the preview the reader saw, after a stale apply. */
  protected readonly stale = signal<string | null>(null);
  protected readonly error = signal<Said | null>(null);
  private generation = 0;

  protected readonly offered = computed(() => this.preview()?.units.filter((one) => one.offered) ?? []);
  protected readonly summary = computed(() => distributionSummary(this.preview() ?? {units: []}, this.overrides()));
  protected readonly short = computed(() => this.reason().trim().length < MIN);
  protected readonly counter = computed(() => {
    const length = this.reason().trim().length;
    return length < MIN ? `${count(MIN - length, 'more character')}` : `${MAX - length} left`;
  });
  protected readonly words = holderWords;

  open(): void {
    this.stale.set(null);
    this.error.set(null);
    this.reason.set('');
    this.overrides.set(new Map());
    this.dialog().nativeElement.showModal();
    void this.load();
  }

  protected close(): void {
    this.dialog().nativeElement.close();
  }

  protected onClose(): void {
    this.preview.set(null);
  }

  protected setCapability(on: boolean): void {
    this.byCapability.set(on);
    void this.load();
  }

  protected setLoad(on: boolean): void {
    this.byLoad.set(on);
    void this.load();
  }

  protected setReassign(on: boolean): void {
    this.reassign.set(on);
    void this.load();
  }

  private by(): string {
    const ways = [this.byCapability() ? 'capability' : null, this.byLoad() ? 'load' : null].filter(Boolean);
    return ways.length ? ways.join(',') : 'hand';
  }

  private async load(): Promise<void> {
    const generation = ++this.generation;
    this.error.set(null);
    try {
      const preview = await firstValueFrom(this.api.get('/v1/plans/{planId}/distribution', {path: {planId: this.plan().id}, query: {by: this.by(), reassign_not_started: this.reassign()}}));
      if (generation !== this.generation) return;
      this.preview.set(preview);
      this.overrides.set(new Map());
    } catch (error) {
      if (generation !== this.generation) return;
      this.error.set(this.failed(error));
    }
  }

  protected workWords(one: DistributionUnit): string {
    const number = one.unit.number ?? this.stepNumbers().get(one.unit.id);
    return one.unit.kind === 'step' && number ? `Step ${number}, ${one.unit.title}` : one.unit.title;
  }

  /** The holder the unit gets: the reader's override, else baton's proposal; null stays with nobody. */
  protected after(one: DistributionUnit): PickOption | null {
    const override = this.overrides().get(one.unit.unit);
    if (override) return override;
    if (!one.proposed) return null;
    return this.options(one).find((option) => option.key === holderKey(one.proposed)) ?? {key: holderKey(one.proposed) ?? '', group: one.proposed.agent ? 'agent' : one.proposed.kind === 'team' ? 'team' : 'person', name: holderWords(one.proposed), person: one.proposed.member?.display_name, agent: one.proposed.agent?.label, sub: null, write: {}};
  }

  protected whyWords(one: DistributionUnit): string {
    const override = this.overrides().get(one.unit.unit);
    return override ? 'Your choice' : one.why;
  }

  protected options(one: DistributionUnit): PickOption[] {
    return pickOptions(one.candidates, {
      capabilities: (id) => this.directory.memberById().get(id)?.capabilities ?? this.directory.agentById().get(id)?.capabilities ?? [],
      team: null,
    });
  }

  protected override(one: DistributionUnit, option: PickOption): void {
    this.overrides.update((now) => new Map(now).set(one.unit.unit, option));
  }

  protected async apply(event: Event): Promise<void> {
    event.preventDefault();
    const preview = this.preview();
    const summary = this.summary();
    if (!preview || !summary.apply || this.short() || this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const result = await firstValueFrom(
        this.api.post('/v1/plans/{planId}/distribution', {path: {planId: this.plan().id}, body: {basis: preview.basis, changes: summary.changes, reason: this.reason().trim()}, idempotencyKey: newIdempotencyKey()}),
      );
      this.close();
      this.toasts.show(`Applied to ${count(result.applied, 'unit')}. ${listOf(summary.told)} each get one inbox entry with your reason.`);
      this.applied.emit();
    } catch (error) {
      const failure = toApiError(error);
      const problem = failure.problem as (Problem & {preview?: DistributionPreview; differences?: string[]}) | null;
      if (failure.status === 412 && problem?.preview) {
        this.preview.set(problem.preview);
        this.overrides.set(new Map());
        this.stale.set(problem.differences?.length ? `${problem.differences.join('. ')}.` : 'Who does what changed in the meantime.');
      } else {
        this.error.set(this.failed(error));
      }
    } finally {
      this.busy.set(false);
    }
  }

  private failed(error: unknown): Said {
    return saidFor(toApiError(error), 'baton did not answer, so nothing changed. Try again in a moment.', {project: this.project()?.name});
  }
}
