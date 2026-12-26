import {DestroyRef, Injectable, InjectionToken, inject} from '@angular/core';
import {ConsoleSession} from './session';

export const STEP_UP_CHANNEL = 'baton-step-up';
export const STEP_UP_RETURN = '/step-up-done';

/** Opens the step-up sign-in window; tests replace it. */
export const OPEN_STEP_UP_WINDOW = new InjectionToken<(url: string) => Window | null>('OPEN_STEP_UP_WINDOW', {
  factory: () => (url: string) => window.open(url, 'baton-step-up', 'popup,width=520,height=720'),
});

export type StepUpOutcome = 'signed-in' | 'blocked';

/**
 * A fresh sign-in for actions that affect other people (ADR 0024), without leaving the page: the BFF's sign-in runs
 * in a small window, which comes back to /step-up-done and tells this tab over a same-origin BroadcastChannel. The
 * dialog the reader filled stays in memory, so nothing they typed goes to browser storage (C-FE-06).
 */
@Injectable({providedIn: 'root'})
export class StepUp {
  private readonly session = inject(ConsoleSession);
  private readonly open = inject(OPEN_STEP_UP_WINDOW);
  private readonly channel = new BroadcastChannel(STEP_UP_CHANNEL);
  private waiting: ((outcome: StepUpOutcome) => void) | null = null;

  constructor() {
    this.channel.onmessage = () => void this.finish();
    inject(DestroyRef).onDestroy(() => this.channel.close());
  }

  /** Resolves once the reader signed in again (and GET /v1/me says so), or at once when the window was blocked. */
  start(): Promise<StepUpOutcome> {
    const url = `/auth/login?step_up=true&return_to=${encodeURIComponent(STEP_UP_RETURN)}`;
    const opened = this.open(url);
    if (!opened) return Promise.resolve('blocked');
    return new Promise((resolve) => (this.waiting = resolve));
  }

  private async finish(): Promise<void> {
    await this.session.load(true);
    this.waiting?.('signed-in');
    this.waiting = null;
  }
}
