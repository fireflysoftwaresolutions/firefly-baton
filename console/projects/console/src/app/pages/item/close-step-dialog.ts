import {Component, ElementRef, computed, input, output, signal, viewChild} from '@angular/core';
import {CopyDetails, Icon, outcomeWord, resultTitle, type Result, type Run, type Step} from 'baton-ui';
import {closeConsequence, type CloseRefusal} from './run-control-words';

/** What the person closes a step with (StepTransition close: outcome, glyph, and text or results, R28.2). */
export interface StepClose {
  readonly outcome: string;
  readonly glyph: '✓' | '⚠' | '✗';
  readonly text: string;
  readonly results: readonly string[];
}

const GLYPHS: readonly {glyph: StepClose['glyph']; label: string}[] = [
  {glyph: '✓', label: 'Checked, and it holds'},
  {glyph: '⚠', label: 'Partly checked'},
  {glyph: '✗', label: 'It failed'},
];

/**
 * Close step n? (docs/design/run-view.md, Move step n): how it closes, among the step's outcomes and where each leads,
 * the forward one chosen first; how it went, chosen by the person and never preselected; and what shows it, the
 * evidence text or the step's results. A native modal dialog; what was typed stays when baton refuses.
 */
@Component({
  selector: 'bt-close-step-dialog',
  imports: [CopyDetails, Icon],
  template: `
    <dialog #dialog class="wide" aria-labelledby="close-step-title" (close)="closed.emit()" (cancel)="busy() && $event.preventDefault()">
      @if (step(); as step) {
        <form class="dlg" novalidate (submit)="submit($event)">
          <h1 id="close-step-title">Close step {{ step.number }}, {{ step.name }}?</h1>
          @if (refusal(); as refusal) {
            <!-- Copy details stays outside the alert, which is read whole whenever it changes. -->
            <div class="error-line">
              <bt-icon name="circle-x" />
              <div class="said">
                <div role="alert">
                  @for (line of refusal.lines; track $index) {
                    <p>{{ line }}</p>
                  }
                  @if (refusal.hint; as hint) {
                    <p class="hint">{{ hint }}</p>
                  }
                </div>
                <bt-copy-details [failure]="refusal.failure" />
              </div>
            </div>
          }
          @if (outcomes().length > 1) {
            <fieldset class="choice">
              <legend>How it closes</legend>
              @for (outcome of outcomes(); track outcome.key; let first = $first) {
                <label class="opt">
                  <input type="radio" name="close-outcome" [value]="outcome.key" [checked]="chosen() === outcome.key" [attr.autofocus]="first ? '' : null" (change)="chosen.set(outcome.key)" />
                  <span>{{ outcome.label }}</span>
                </label>
              }
            </fieldset>
          }
          <fieldset class="choice inline glyphs" [attr.aria-describedby]="showGlyphError() ? 'close-glyph-error' : null">
            <legend>How it went</legend>
            @for (one of glyphs; track one.glyph) {
              <label class="check"><input type="radio" name="close-glyph" [value]="one.glyph" [checked]="glyph() === one.glyph" (change)="glyph.set(one.glyph)" /><span><span aria-hidden="true">{{ one.glyph }}</span> {{ one.label }}</span></label>
            }
            @if (showGlyphError()) {
              <span class="field-error" id="close-glyph-error"><bt-icon name="circle-x" /> Choose how it went.</span>
            }
          </fieldset>
          <div class="field">
            <label for="close-step-text">What shows it</label>
            <textarea id="close-step-text" maxlength="2000" [value]="text()" (input)="text.set($any($event.target).value)" [attr.aria-describedby]="showEvidenceError() ? 'close-evidence-error' : null"></textarea>
            @if (stepResults().length) {
              <fieldset class="choice inline">
                <legend class="vh">The step’s results</legend>
                @for (result of stepResults(); track result.id) {
                  <label class="check"><input type="checkbox" [checked]="picked().has(result.id)" (change)="pick(result.id, $any($event.target).checked)" /><span dir="auto">{{ result.name }}</span></label>
                }
              </fieldset>
            }
            @if (showEvidenceError()) {
              <span class="field-error" id="close-evidence-error"><bt-icon name="circle-x" /> Write what shows it, or choose a result.</span>
            }
          </div>
          <ul class="consequences">
            <li>{{ consequence() }}</li>
          </ul>
          <div class="actions">
            <button type="button" class="btn" (click)="close()">Cancel</button>
            <button type="submit" class="btn primary" [attr.aria-disabled]="busy() ? 'true' : null">{{ busy() ? 'Closing step ' + step.number + '…' : 'Close step ' + step.number }}</button>
          </div>
        </form>
      }
    </dialog>
  `,
  styles: `
    .error-line {
      display: flex;
      gap: var(--space-2);
      align-items: flex-start;
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
    .error-line .said {
      display: flex;
      flex: 1;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
    }
    .error-line [role='alert'] {
      flex-basis: 100%;
    }
    .error-line .hint {
      margin-top: var(--space-1);
      color: var(--text);
    }
    .glyphs {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-6);
    }
    .glyphs legend {
      width: 100%;
    }
    .field-error {
      display: flex;
      gap: var(--space-1);
      align-items: flex-start;
      width: 100%;
      font: var(--type-caption);
      color: var(--danger-ink);
    }
  `,
})
export class CloseStepDialog {
  readonly step = input<Step | null>(null);
  readonly run = input.required<Run>();
  readonly results = input<readonly Result[]>([]);
  readonly busy = input(false);
  readonly refusal = input<CloseRefusal | null>(null);
  readonly confirmed = output<StepClose>();
  readonly closed = output<void>();

  protected readonly glyphs = GLYPHS;
  protected readonly chosen = signal('done');
  protected readonly glyph = signal<StepClose['glyph'] | null>(null);
  protected readonly text = signal('');
  protected readonly picked = signal<ReadonlySet<string>>(new Set());
  private readonly tried = signal(false);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  /** The step's outcomes, the forward one first, each with where it leads, as Closes as reads. */
  protected readonly outcomes = computed(() => {
    const step = this.step();
    if (!step) return [];
    const keys = step.outcomes?.length ? step.outcomes : ['done'];
    const forward = (key: string) => {
      const to = step.transitions?.find((one) => one.outcome === key)?.to;
      return !to || to.number > step.number ? 0 : 1;
    };
    return [...keys]
      .sort((a, b) => forward(a) - forward(b))
      .map((key) => {
        const to = step.transitions?.find((one) => one.outcome === key)?.to ?? null;
        const where = to ? (to.number > step.number ? `, then ${to.number}. ${to.name} starts when it is ready` : `, back to ${to.number}. ${to.name}`) : '';
        return {key, label: `${outcomeWord(key)}${where}`};
      });
  });
  protected readonly stepResults = computed(() => {
    const ids = new Set(this.step()?.results ?? []);
    return this.results()
      .filter((one) => ids.has(one.id))
      .map((one) => ({id: one.id, name: resultTitle(one)}));
  });
  protected readonly consequence = computed(() => {
    const step = this.step();
    return step ? closeConsequence(step, this.run(), this.chosen()) : '';
  });
  protected readonly showGlyphError = computed(() => this.tried() && !this.glyph());
  protected readonly showEvidenceError = computed(() => this.tried() && !this.text().trim() && !this.picked().size);

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  /** Opens it with the forward outcome chosen, nothing else chosen or typed. */
  open(): void {
    this.chosen.set(this.outcomes()[0]?.key ?? 'done');
    this.glyph.set(null);
    this.text.set('');
    this.picked.set(new Set());
    this.tried.set(false);
    this.dialog().nativeElement.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  protected pick(id: string, on: boolean): void {
    this.picked.update((set) => {
      const next = new Set(set);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  protected submit(event: Event): void {
    event.preventDefault();
    if (this.busy()) return;
    this.tried.set(true);
    const glyph = this.glyph();
    if (!glyph || (!this.text().trim() && !this.picked().size)) return;
    this.confirmed.emit({outcome: this.chosen(), glyph, text: this.text().trim(), results: [...this.picked()]});
  }
}
