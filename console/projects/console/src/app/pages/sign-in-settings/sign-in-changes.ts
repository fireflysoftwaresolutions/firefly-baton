import {Injectable, signal} from '@angular/core';
import type {Observable} from 'rxjs';

/** The channel the test sign-in's window tells the Sign-in page's tab on when the test ended (/org/sign-in/tested, D346). */
export const PROVIDER_TEST_CHANNEL = 'baton-provider-test';

/**
 * One change of the organization's sign-in, as the page's confirm dialog asks it (ADR 0049 decision 7): the
 * question, what changes for whom, the action named by its result, and the request to send with the reason. Every
 * sign-in write needs a console sign-in under 15 minutes old, except the few that only confirm what is there (a
 * domain lookup, revoking an open link), which set `fresh: false`.
 */
export interface SignInChange {
  readonly heading: string;
  readonly consequences: readonly string[];
  readonly actionLabel: string;
  readonly busyLabel: string;
  readonly safeLabel: string;
  readonly tone: 'primary' | 'danger';
  /** Whether the API takes a reason (SignInReasonText, 10 to 500 characters). */
  readonly reason: boolean;
  readonly fresh: boolean;
  /** Sends the request with the reason the admin wrote and one idempotency key per opened dialog (ADR 0014). */
  readonly send: (reason: string, idempotencyKey: string) => Observable<unknown>;
  /** The toast once baton accepted it, in the words of its result. */
  readonly done: (answer: unknown) => string;
  /** Words for a refusal this change expects (a 409 of its own); null leaves it to the page. */
  readonly refused?: (slug: string | null, status: number) => string | null;
}

/** The page's channel for changes: sections ask, the page's one dialog confirms, and every section reads again. */
@Injectable()
export class SignInChanges {
  readonly asked = signal<SignInChange | null>(null);
  /** Moves after every accepted change, and after a save another admin's save made stale, so every section reads again. */
  readonly saved = signal(0);

  ask(change: SignInChange): void {
    this.asked.set(change);
  }
}
