import {Component, ElementRef, computed, input, output, signal, viewChild} from '@angular/core';
import {Command, FailureLine, Icon, relativeTime, sessionName, type Said, type Session} from 'baton-ui';

/**
 * Carry a run into a session? (docs/design/run-view.md, Carry into a session…; D1125): the owner's live sessions in
 * the run's project, coding sessions first and the latest chosen; then her sessions in other projects, disabled, each
 * saying where it works, so she sees why it is not offered. One radio group in two fieldsets.
 */
@Component({
  selector: 'bt-carry-dialog',
  imports: [Command, FailureLine, Icon],
  template: `
    <dialog #dialog aria-labelledby="carry-title" (close)="closed.emit()" (cancel)="busy() && $event.preventDefault()">
      <form class="dlg" novalidate (submit)="submit($event)">
        <h1 id="carry-title">Carry {{ runName() }} into a session?</h1>
        <p class="lead">It belongs to {{ project() }}, so a session of {{ project() }} runs it.</p>
        @if (refusal(); as refusal) {
          <div class="error-line"><bt-icon name="circle-x" /><bt-failure-line [said]="refusal" /></div>
        }
        @if (failed()) {
          <div class="error-line" role="alert">
            <bt-icon name="circle-x" />
            <span>baton could not list your sessions. {{ runName() }} stays as it is; try again.</span>
            <button type="button" class="btn" (click)="retry.emit()">Try again</button>
          </div>
        } @else if (loading()) {
          <p class="vh" role="status">Loading your sessions…</p>
          <div class="skeleton" aria-busy="true">
            <div class="opt-skeleton"></div>
            <div class="opt-skeleton"></div>
          </div>
        } @else {
          @if (!here().length) {
            <p>You have no live session in {{ project() }}. Start one there with your agent, then carry the run from here, or ask that agent to carry it:</p>
            <bt-command [command]="command()" />
          } @else {
            <fieldset class="choice">
              <legend>Your sessions in {{ project() }}</legend>
              @for (one of here(); track one.id; let first = $first) {
                <label class="opt">
                  <input type="radio" name="carry-session" [value]="one.id" [checked]="selected() === one.id" [attr.autofocus]="selected() === one.id ? '' : null" (change)="picked.set(one.id)" [attr.aria-describedby]="first ? 'carry-latest' : null" />
                  <span>{{ name(one) }}, active {{ active(one) }}</span>
                  @if (first) {
                    <span class="explain" id="carry-latest">Your latest session in {{ project() }}.</span>
                  }
                </label>
              }
            </fieldset>
          }
          @if (elsewhere().length) {
            <fieldset class="choice">
              <legend>Your sessions in other projects</legend>
              @for (one of elsewhere(); track one.id) {
                <label class="opt off">
                  <input type="radio" name="carry-session" [value]="one.id" disabled [attr.aria-describedby]="'carry-where-' + one.id" />
                  <span>{{ name(one) }}, active {{ active(one) }}</span>
                  <span class="explain" [id]="'carry-where-' + one.id">Works in {{ whereOf(one) }}.</span>
                </label>
              }
            </fieldset>
          }
          @if (target(); as target) {
            <ul class="consequences">
              <li>{{ runName() }} runs again, in {{ target }}.</li>
              <li>Its journal names you as who carried it.</li>
            </ul>
          }
        }
        <div class="actions">
          @if (target() && !over()) {
            <button type="button" class="btn" (click)="close()">{{ inConsole() ? 'Cancel' : 'Keep it orphaned' }}</button>
            <button type="submit" class="btn primary" [attr.aria-disabled]="busy() ? 'true' : null">{{ busy() ? 'Carrying…' : 'Carry into ' + target() }}</button>
          } @else {
            <button type="button" class="btn" (click)="close()">Close</button>
          }
        </div>
      </form>
    </dialog>
  `,
  styles: `
    .error-line {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: flex-start;
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
    .error-line > span,
    .error-line bt-failure-line {
      flex: 1;
      min-width: 12rem;
    }
    .opt.off {
      cursor: default;
      color: var(--muted);
    }
    .skeleton {
      display: grid;
      gap: var(--space-2);
    }
    .opt-skeleton {
      height: 3.25rem;
      border-radius: var(--radius-sm);
      background: var(--skeleton-tone, var(--sunken));
    }
  `,
})
export class CarryDialog {
  readonly runName = input.required<string>();
  readonly project = input.required<string>();
  readonly command = input.required<string>();
  /** The run runs in her console sign-in session: the safe button reads Cancel. */
  readonly inConsole = input(false);
  readonly here = input<readonly Session[]>([]);
  readonly elsewhere = input<readonly Session[]>([]);
  readonly chosen = input<string | null>(null);
  /** Project names by id, for "Works in Payments.". */
  readonly projectNames = input<ReadonlyMap<string, string>>(new Map());
  readonly loading = input(false);
  readonly failed = input(false);
  readonly busy = input(false);
  /** The refusal of the last carry: a plain sentence, or one with baton's failure behind it for Copy details. */
  readonly refusal = input<string | Said | null>(null);
  /** Someone carried it first: nothing is left to choose, so the dialog offers Close only. */
  readonly over = input(false);
  readonly now = input.required<Date>();
  readonly carry = output<Session>();
  readonly retry = output<void>();
  readonly closed = output<void>();

  protected readonly picked = signal<string | null>(null);
  /** The session chosen: the reader's pick, else the latest in the run's project. */
  protected readonly selected = computed(() => this.picked() ?? this.chosen());
  protected readonly target = computed(() => {
    const id = this.selected();
    const one = this.here().find((session) => session.id === id);
    return one ? this.name(one) : null;
  });
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  open(): void {
    this.picked.set(null);
    this.dialog().nativeElement.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  protected name(session: Session): string {
    return sessionName(session);
  }

  protected active(session: Session): string {
    return relativeTime(new Date(session.last_seen_at), this.now());
  }

  protected whereOf(session: Session): string {
    const project = session.project;
    return project ? (this.projectNames().get(project.id) ?? project.key) : 'no project';
  }

  protected submit(event: Event): void {
    event.preventDefault();
    if (this.busy() || this.over()) return;
    const one = this.here().find((session) => session.id === this.selected());
    if (one) this.carry.emit(one);
  }
}
