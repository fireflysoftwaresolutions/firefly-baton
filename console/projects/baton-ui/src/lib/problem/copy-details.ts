import {Component, DestroyRef, booleanAttribute, computed, inject, input, linkedSignal} from '@angular/core';
import type {Problem} from '../api';
import {LiveAnnouncer} from '../live/live-announcer';
import {isKnownProblem, problemDetails} from './problems';

/** A failure as Copy details needs it: the problem baton sent, the request id it answered with, and when. */
export interface FailureDetails {
  readonly problem: Problem | null;
  readonly requestId: string | null;
  readonly at: Date;
  /** The HTTP status of the answer, 0 when there was none; what it means when the answer has no problem detail. */
  readonly status?: number;
}

/**
 * Copy details beside a failure the console has no sentence of its own for (console.md, Errors, "Any other"): it
 * copies the problem's type, status, time and request id for the reader's admin, never a body or a token. It shows
 * nothing for a known problem, or when baton did not answer. After copying it reads "Copied" for 2 seconds; when the
 * browser refuses, the details show under it to select.
 */
@Component({
  selector: 'bt-copy-details',
  template: `
    @if (details(); as text) {
      <button type="button" class="btn" [class.quiet]="quiet()" (click)="copy(text)">{{ copied() ? 'Copied' : 'Copy details' }}</button>
      @if (refused()) {
        <code class="details">{{ text }}</code>
      }
    }
  `,
  styles: `
    :host {
      display: contents;
    }
    .details {
      display: block;
      flex-basis: 100%;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      user-select: all;
    }
  `,
})
export class CopyDetails {
  readonly failure = input<FailureDetails | null>(null);
  /** The quiet look, for a failure inside one part of a page whose Retry is quiet too. */
  readonly quiet = input(false, {transform: booleanAttribute});

  protected readonly details = computed(() => {
    const failure = this.failure();
    return failure?.problem && !isKnownProblem(failure.problem) ? problemDetails(failure.problem, failure.at, failure.requestId) : null;
  });
  /** Each new failure starts with the button, whatever the one before it did. */
  protected readonly copied = linkedSignal({source: this.details, computation: () => false});
  protected readonly refused = linkedSignal({source: this.details, computation: () => false});
  private readonly announcer = inject(LiveAnnouncer);
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => this.timer && clearTimeout(this.timer));
  }

  protected async copy(text: string): Promise<void> {
    if (this.timer) clearTimeout(this.timer);
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      this.copied.set(false);
      this.refused.set(true);
      this.announcer.announce('Copying did not work here. Select the details and copy them.');
      return;
    }
    this.copied.set(true);
    this.announcer.announce('Copied the details for your admin.');
    this.timer = setTimeout(() => this.copied.set(false), 2000);
  }
}
