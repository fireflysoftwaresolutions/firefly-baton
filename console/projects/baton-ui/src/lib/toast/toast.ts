import {Component, Injectable, computed, inject, signal} from '@angular/core';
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

/** Shows the Toasts message, bottom right (bottom center on phones), paused on hover and focus. */
@Component({
  selector: 'bt-toasts',
  imports: [Icon],
  template: `
    <div class="region" role="status" aria-live="polite" aria-atomic="true">
      @if (toast(); as toast) {
        <div class="toast" (mouseenter)="toasts.pause()" (mouseleave)="toasts.resume()" (focusin)="toasts.pause()" (focusout)="toasts.resume()">
          <bt-icon name="circle-check" />
          <span class="text">{{ toast.text }}</span>
          @if (toast.action; as action) {
            <button type="button" class="btn small action" (click)="run(action)">{{ action.label }}</button>
          }
          <button type="button" class="iconbtn dismiss" aria-label="Dismiss" (click)="toasts.dismiss()"><bt-icon name="x" /></button>
        </div>
      }
    </div>
  `,
  styles: `
    .region {
      position: fixed;
      right: var(--space-6);
      bottom: var(--space-6);
      z-index: 40;
      max-width: 440px;
    }
    .toast {
      background: var(--text);
      color: var(--surface);
      border-radius: var(--radius-md);
      padding: var(--space-2) var(--space-2) var(--space-2) var(--space-4);
      box-shadow: var(--shadow-2);
      display: flex;
      gap: var(--space-3);
      align-items: center;
    }
    .text {
      flex: 1;
      padding: var(--space-1) 0;
    }
    .dismiss {
      color: var(--surface);
    }
    .dismiss:hover {
      background: transparent;
      text-decoration: underline;
    }
    .dismiss:focus-visible,
    .action:focus-visible {
      outline-color: var(--accent);
    }
    @media (max-width: 759.98px) {
      .region {
        left: var(--space-3);
        right: var(--space-3);
        bottom: var(--space-16);
        max-width: none;
      }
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
