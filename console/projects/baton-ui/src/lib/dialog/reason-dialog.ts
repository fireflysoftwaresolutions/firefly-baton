import {Component, ElementRef, Injector, afterNextRender, computed, inject, input, output, signal, viewChild} from '@angular/core';
import {FormField, form, maxLength, validate} from '@angular/forms/signals';
import {BusyButton} from '../busy-button/busy-button';
import {Icon} from '../icon/icon';
import {FailureLine} from '../problem/failure-line';
import type {Said} from '../problem/said';

export interface ReasonDialogResult {
  readonly reason: string;
  readonly confirmed: boolean;
}

/**
 * The dialog of every consequential action (break, end, revoke, remove, decline): the question as its title, the
 * consequences for the people affected (projected as a list), the reason the API needs with its count, an
 * optional "I know" box, then the action named by its result and a "Keep …" button. A native modal dialog: the
 * page behind is inert, Esc closes it, focus returns to the opener.
 */
@Component({
  selector: 'bt-reason-dialog',
  imports: [BusyButton, FailureLine, FormField, Icon],
  template: `
    <dialog #dialog [attr.aria-labelledby]="headingId" (close)="onClose()" (cancel)="onCancel($event)">
      <form class="dlg" novalidate (submit)="submit($event)">
        <h1 [id]="headingId">{{ heading() }}</h1>
        @if (lead(); as lead) {
          <p class="lead">{{ lead }}</p>
        }
        @if (detail(); as detail) {
          <p class="lead">{{ detail }}</p>
        }
        @if (warning(); as warning) {
          <p class="warn"><bt-icon name="triangle-alert" /> <span>{{ warning }}</span></p>
        }
        <ng-content />
        @if (reasonLabel(); as label) {
          <div class="field">
            <label [for]="fieldId">{{ label }}</label>
            @if (reasonHint(); as hint) {
              <span class="hint" [id]="hintId">{{ hint }}</span>
            }
            <textarea
              #reasonField
              autofocus
              [id]="fieldId"
              [formField]="model.reason"
              [attr.aria-describedby]="(reasonHint() ? hintId + ' ' : '') + counterId + (showShort() ? ' ' + shortId : '')"
              [attr.aria-invalid]="showShort()"
              (blur)="touched.set(true)"
            ></textarea>
            <span class="counter" [id]="counterId" [attr.data-short]="tooShort()">{{ counter() }}</span>
            @if (showShort()) {
              <span class="error" [id]="shortId"><bt-icon name="circle-x" /> {{ shortMessage() }}</span>
            }
          </div>
        }
        @if (confirmLabel(); as label) {
          <label class="check confirm">
            <input #confirmBox type="checkbox" [formField]="model.confirmed" />
            <span>{{ label }}</span>
          </label>
        }
        @if (error()) {
          <div class="error-line">
            <bt-icon name="circle-x" />
            <bt-failure-line [said]="error()" />
          </div>
        }
        @if (notice(); as notice) {
          <p class="notice" role="status"><bt-icon name="circle-check" /> <span>{{ notice }}</span></p>
        }
        @if (stepUpShown()) {
          <section class="step-up" [attr.aria-labelledby]="stepUpId">
            <h2 #stepUpHeading [id]="stepUpId" tabindex="-1"><bt-icon name="log-in" /> Sign in again to confirm it is you</h2>
            <p>
              baton asks for this before {{ stepUpWhy() }}.
              @if (lastSignIn(); as last) {
                Your last sign-in was at {{ last }}; this needs one from the last 15 minutes.
              } @else {
                This needs a sign-in from the last 15 minutes.
              }
              {{ stepUpKept() }}, and you come back here.
            </p>
            <div class="actions">
              <button type="button" class="btn" (click)="stepUpShown.set(false)">Back</button>
              <button type="button" class="btn primary" (click)="stepUp.emit()">{{ provider() ? 'Sign in with ' + provider() : 'Sign in again' }}</button>
            </div>
          </section>
        } @else {
          <div class="actions">
            <!-- While the action works, the way out waits for baton's answer, and the action keeps focus (Busy buttons). -->
            <button type="button" class="btn" [attr.autofocus]="reasonLabel() ? null : ''" [disabled]="busy()" (click)="close()">{{ safeLabel() }}</button>
            <button
              type="submit"
              class="btn"
              [class.danger]="tone() === 'danger'"
              [class.primary]="tone() === 'primary'"
              [disabled]="!ready()"
              [btBusy]="busy()"
              [btWorking]="busyLabel()"
            >
              {{ busy() ? busyLabel() : actionLabel() }}
            </button>
          </div>
        }
      </form>
    </dialog>
  `,
  styles: `
    .dlg {
      display: grid;
      gap: var(--space-4);
      padding: var(--space-6);
    }
    h1 {
      font: var(--type-title);
    }
    .lead {
      color: var(--muted);
    }
    .notice {
      display: flex;
      gap: var(--space-2);
      align-items: flex-start;
      color: var(--success-ink);
      background: var(--success-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
    .step-up {
      display: grid;
      gap: var(--space-3);
      padding: var(--space-4);
      border: 1px solid var(--claim-shared-edge);
      background: var(--info-bg);
      color: var(--info-ink);
      border-radius: var(--radius-md);
    }
    .step-up h2 {
      font: var(--type-title);
      display: flex;
      gap: var(--space-2);
      align-items: center;
    }
    .step-up h2:focus {
      outline: none;
    }
    .error-line {
      display: flex;
      gap: var(--space-2);
      align-items: flex-start;
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
    .error-line bt-failure-line {
      flex: 1;
    }
    @media (max-width: 759.98px) {
      .dlg {
        padding: var(--space-6) var(--space-4);
      }
    }
  `,
})
export class ReasonDialog {
  private static next = 0;
  readonly heading = input.required<string>();
  readonly lead = input<string | undefined>(undefined);
  /** A second line under the lead, such as who is told. */
  readonly detail = input<string | undefined>(undefined);
  readonly warning = input<string | undefined>(undefined);
  readonly reasonLabel = input<string | undefined>(undefined);
  /** A line under the label, in words, never a placeholder: "For example: Sold it in December". */
  readonly reasonHint = input<string | undefined>(undefined);
  /** 0 makes the reason optional. */
  readonly reasonMin = input(10);
  readonly reasonMax = input(500);
  readonly shortMessage = input('Write a reason of at least 10 characters.');
  readonly confirmLabel = input<string | undefined>(undefined);
  readonly safeLabel = input.required<string>();
  readonly actionLabel = input.required<string>();
  readonly busyLabel = input('Working…');
  readonly tone = input<'danger' | 'primary'>('danger');
  readonly busy = input(false);
  /** The refusal of the last try: a plain sentence, or one with baton's failure behind it for Copy details. */
  readonly error = input<string | Said | null>(null);
  /** A line above the actions, such as "Signed in again at 10:44. Your reason is kept; …". */
  readonly notice = input<string | null>(null);
  /** The action needs a sign-in under 15 minutes old (ADR 0024): pressing it shows the step-up panel instead. */
  readonly needsStepUp = input(false);
  /** "08:10": when the reader last signed in, for the step-up panel. */
  readonly lastSignIn = input<string | null>(null);
  /** The identity provider's name for the step-up button: "Acme ID". */
  readonly provider = input<string | null>(null);
  /** What the step-up panel says the sign-in is asked before: "changes that reach every member’s agent". */
  readonly stepUpWhy = input('actions that affect other people');
  /** What the step-up panel says is kept: "Your choice and reason are kept". */
  readonly stepUpKept = input('Your reason is kept');
  readonly confirmed = output<ReasonDialogResult>();
  /** The reader chose to sign in again; the dialog stays open with everything typed. */
  readonly stepUp = output<void>();
  readonly closed = output<void>();

  private readonly id = ReasonDialog.next++;
  protected readonly headingId = `bt-dlg-${this.id}-title`;
  protected readonly fieldId = `bt-dlg-${this.id}-reason`;
  protected readonly hintId = `bt-dlg-${this.id}-hint`;
  protected readonly counterId = `bt-dlg-${this.id}-count`;
  protected readonly shortId = `bt-dlg-${this.id}-short`;
  protected readonly touched = signal(false);
  protected readonly stepUpId = `bt-dlg-${this.id}-step-up`;
  protected readonly stepUpShown = signal(false);
  private readonly stepUpHeading = viewChild<ElementRef<HTMLElement>>('stepUpHeading');
  private readonly injector = inject(Injector);

  private readonly value = signal({reason: '', confirmed: false});
  protected readonly model = form(this.value, (path) => {
    maxLength(path.reason, () => this.reasonMax());
    validate(path.reason, ({value}) => {
      const length = value().trim().length;
      return this.reasonLabel() && length < this.reasonMin() ? {kind: 'too-short'} : undefined;
    });
    validate(path.confirmed, ({value}) => (this.confirmLabel() && !value() ? {kind: 'unconfirmed'} : undefined));
  });

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly confirmBox = viewChild<ElementRef<HTMLInputElement>>('confirmBox');

  private readonly length = computed(() => this.value().reason.trim().length);
  protected readonly tooShort = computed(() => this.length() < this.reasonMin());
  protected readonly showShort = computed(() => this.touched() && this.reasonMin() > 0 && this.length() > 0 && this.tooShort());
  /**
   * "4 more characters" while the reason is short, counted without the spaces around it as the minimum is; then
   * "486 left" of what the field takes, spaces included, as its limit counts.
   */
  protected readonly counter = computed(() => {
    const length = this.length();
    const min = this.reasonMin();
    if (length < min) return `${min - length} more ${min - length === 1 ? 'character' : 'characters'}`;
    return `${this.reasonMax() - this.value().reason.length} left`;
  });
  protected readonly ready = computed(() => this.model().valid());

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  /** Opens it empty, or with the reason of the reader's last try when the page kept it (a refusal they went back to fix). */
  open(kept: {readonly reason?: string} = {}): void {
    this.value.set({reason: kept.reason ?? '', confirmed: false});
    this.touched.set(false);
    this.stepUpShown.set(false);
    this.dialog().nativeElement.showModal();
  }

  /** Shows the step-up panel, as a refusal for an old sign-in (403 recent-sign-in-required) asks. */
  showStepUp(): void {
    this.stepUpShown.set(true);
    afterNextRender(() => this.stepUpHeading()?.nativeElement.focus(), {injector: this.injector});
  }

  /** After a step-up sign-in: back to the actions, with everything the reader typed. */
  hideStepUp(): void {
    this.stepUpShown.set(false);
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  /** For a refusal that needs the box (409 confirmation-required): focuses it. */
  focusConfirmation(): void {
    queueMicrotask(() => this.confirmBox()?.nativeElement.focus());
  }

  protected submit(event: Event): void {
    event.preventDefault();
    if (!this.ready() || this.busy()) return;
    if (this.needsStepUp()) {
      this.showStepUp();
      return;
    }
    this.confirmed.emit({reason: this.value().reason.trim(), confirmed: this.value().confirmed});
  }

  protected onCancel(event: Event): void {
    if (this.busy()) event.preventDefault();
  }

  protected onClose(): void {
    this.closed.emit();
  }
}
