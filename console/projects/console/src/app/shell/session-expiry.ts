import {Component, DestroyRef, ElementRef, computed, effect, inject, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {Clock, durationWords} from 'baton-ui/core';
import {ConsoleSession} from '../core/session';

const WARN_MS = 2 * 60_000;

/**
 * The session-expiry warning (WCAG 2.2.1): two minutes before the console session ends, a dialog offers to stay
 * signed in. The session ends 12 hours after sign-in, or after 8 hours without a request (ADR 0009); the server
 * names both ends.
 */
@Component({
  selector: 'bt-session-expiry',
  template: `
    <dialog #dialog aria-labelledby="expiry-title" aria-describedby="expiry-text">
      <div class="dlg">
        <h1 id="expiry-title">Your session ends in {{ left() }}</h1>
        <p id="expiry-text">{{ absolute() ? 'Sign in again now to keep working without losing this page.' : 'Stay signed in to keep working.' }}</p>
        <div class="actions">
          <button type="button" class="btn" (click)="signOut()">Sign out</button>
          <button type="button" class="btn primary" autofocus (click)="stay()">Stay signed in</button>
        </div>
      </div>
    </dialog>
  `,
  styles: `
    .dlg {
      display: grid;
      gap: var(--space-4);
      padding: var(--space-6);
    }
    h1 {
      font: var(--type-title-md);
    }
  `,
})
export class SessionExpiry {
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly router = inject(Router);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  /** The server clock, like the session's ends; the browser's own clock can be hours off. */
  private readonly now = signal(this.clock.now().getTime());

  /**
   * The end that comes first, and whether it is the 12-hour one (which only a new sign-in extends). The server
   * says both ends in GET /v1/me; the idle end moves with every request the console sends after that answer.
   */
  private readonly end = computed(() => {
    const principal = this.session.me()?.principal;
    const loadedAt = this.session.meLoadedAt();
    const absolute = principal?.session_expires_at ? new Date(principal.session_expires_at).getTime() : Number.POSITIVE_INFINITY;
    let idle = Number.POSITIVE_INFINITY;
    if (principal?.session_idle_expires_at && loadedAt) {
      const window = new Date(principal.session_idle_expires_at).getTime() - loadedAt;
      idle = Math.max(loadedAt, this.session.lastRequest()) + window;
    }
    return absolute <= idle ? {at: absolute, absolute: true} : {at: idle, absolute: false};
  });
  protected readonly absolute = computed(() => this.end().absolute);
  protected readonly left = computed(() => durationWords(Math.max(0, Math.round((this.end().at - this.now()) / 1000))));

  constructor() {
    const timer = setInterval(() => this.now.set(this.clock.now().getTime()), 1000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
    effect(() => {
      const end = this.end();
      const now = this.now();
      const dialog = this.dialog().nativeElement;
      if (!Number.isFinite(end.at)) return;
      if (end.at - now <= 0) {
        clearInterval(timer);
        if (dialog.open) dialog.close();
        void this.session.expired(end.absolute ? 'absolute' : 'idle');
      } else if (end.at - now <= WARN_MS && !dialog.open && !document.querySelector('dialog:modal')) {
        dialog.showModal();
      }
    });
  }

  protected async stay(): Promise<void> {
    const dialog = this.dialog().nativeElement;
    if (this.absolute()) {
      this.session.signIn(this.router.url, true);
      return;
    }
    dialog.close();
    await this.session.load(true);
  }

  protected async signOut(): Promise<void> {
    this.dialog().nativeElement.close();
    await this.session.signOut();
  }
}
