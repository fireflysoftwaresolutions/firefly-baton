import {ChangeDetectionStrategy, Component, Injectable, computed, inject, signal} from '@angular/core';
import {Icon} from '../icon/icon';

export interface ToastAction {
  readonly label: string;
  readonly run: () => void;
}

interface ToastMessage {
  readonly id: number;
  readonly text: string;
  readonly action?: ToastAction;
}

const TOAST_MS = 6000;

/**
 * One toast at a time, for the result of an action the reader took ("Claim broken. Ben Okafor holds
 * src/api/users.py now."). Errors are never only a toast: they show in place.
 */
@Injectable({providedIn: 'root'})
export class Toasts {
  private next = 0;
  private readonly current = signal<ToastMessage | null>(null);
  readonly message = this.current.asReadonly();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private paused = false;

  show(text: string, action?: ToastAction): void {
    this.current.set({id: this.next++, text, action});
    this.restart();
  }

  /** Confirms an optimistic change and offers to take it back: "Moved “Desk research” to In review." Undo. */
  undoable(text: string, undo: () => void): void {
    this.show(text, {label: 'Undo', run: undo});
  }

  dismiss(): void {
    this.clear();
    this.current.set(null);
  }

  pause(): void {
    this.paused = true;
    this.clear();
  }

  resume(): void {
    this.paused = false;
    this.restart();
  }

  private restart(): void {
    this.clear();
    if (this.paused || !this.current()) return;
    this.timer = setTimeout(() => this.dismiss(), TOAST_MS);
  }

  private clear(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }
}

/**
 * Shows the Toasts message bottom right (bottom, full width on phones) in a named polite region, paused on hover
 * and focus. An optimistic change offers Undo, drawn as an underlined button.
 */
@Component({
  selector: 'bt-toasts',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="toasts" role="status" aria-live="polite" aria-atomic="true" aria-label="Notifications">
      @if (toast(); as toast) {
        <div class="toast" (mouseenter)="toasts.pause()" (mouseleave)="toasts.resume()" (focusin)="toasts.pause()" (focusout)="toasts.resume()">
          <span class="msg">{{ toast.text }}</span>
          @if (toast.action; as action) {
            <button type="button" class="btn" [class.undo]="action.label === 'Undo'" (click)="run(action)">{{ action.label }}</button>
          }
          <button type="button" class="btn icon" aria-label="Dismiss" (click)="toasts.dismiss()"><bt-icon name="x" /></button>
        </div>
      }
    </div>
  `,
  styles: `
    .toast .btn:focus-visible {
      outline-color: var(--accent);
    }
  `,
})
export class ToastOutlet {
  protected readonly toasts = inject(Toasts);
  protected readonly toast = computed(() => this.toasts.message());

  protected run(action: ToastAction): void {
    action.run();
    this.toasts.dismiss();
  }
}
