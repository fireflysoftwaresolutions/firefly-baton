import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {BusyButton, CopyDetails, Banner, Clock, Icon, READER_TIME_ZONE, Skeleton, absoluteTime, problemSlug, relativeTime, type PersonConfirmationView} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {askedBy, confirmWords, isConfirmationId, operationWords, visibleState} from './confirm-model';

type Stage =
  | {readonly kind: 'loading'}
  | {readonly kind: 'shown'; readonly view: PersonConfirmationView; readonly justNow: boolean}
  | {readonly kind: 'missing'}
  | {readonly kind: 'error'; readonly failure: ApiError | null};

type Answer = 'approve' | 'decline';

/**
 * Confirm a request (ADR 0047, D169, C-FE-07): a write that an agent's token could not make, sent with the device
 * token, waits here for its person. The page shows baton's own summary of that exact request, the device that asked
 * and until when, and nothing the requester wrote; Decline is one click, Approve goes with the console session's CSRF
 * header, and a request that is no longer pending shows no action.
 */
@Component({
  selector: 'bt-confirm-page',
  imports: [BusyButton, CopyDetails, Banner, Icon, RouterLink, Skeleton],
  templateUrl: './confirm.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/gates.css',
})
export class ConfirmPage {
  /** Route parameter: the confirmation's pcf_ id from the link the CLI printed. */
  readonly id = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);
  private readonly result = viewChild<ElementRef<HTMLElement>>('result');

  protected readonly stage = signal<Stage>({kind: 'loading'});
  /** The failure the read met, for the error banner's Copy details. */
  protected readonly readFailure = computed(() => {
    const stage = this.stage();
    return stage.kind === 'error' ? stage.failure : null;
  });
  protected readonly busy = signal<Answer | null>(null);
  protected readonly actionError = signal<string | null>(null);
  /** The one polite announcement while the request loads (the skeleton itself is hidden from screen readers). */
  protected readonly status = signal('');
  /** One key per answer the reader gives, reused when the same answer is sent again after no reply (ADR 0014). */
  private keys = new Map<Answer, string>();

  protected readonly view = computed(() => {
    const stage = this.stage();
    return stage.kind === 'shown' ? stage.view : null;
  });
  /** pending, approved, declined, used or expired: the clock turns a pending request past its end into expired. */
  protected readonly state = computed(() => {
    const view = this.view();
    return view ? visibleState(view, this.clock.now()) : null;
  });
  protected readonly justNow = computed(() => {
    const stage = this.stage();
    return stage.kind === 'shown' && stage.justNow;
  });
  protected readonly device = computed(() => this.view()?.device.name ?? 'your device');
  protected readonly action = computed(() => operationWords(this.view()?.operation ?? ''));
  protected readonly words = computed(() => confirmWords(this.view()?.operation ?? ''));
  protected readonly asker = computed(() => {
    const view = this.view();
    const person = this.session.me()?.member.display_name;
    return view ? (person ? askedBy(person, view.device) : askedBy('You', view.device)) : '';
  });
  protected readonly asked = computed(() => this.time(this.view()?.created_at));
  /** "10:46, in 4 min" */
  protected readonly ends = computed(() => {
    const view = this.view();
    if (!view) return '';
    const ends = new Date(view.expires_at);
    return `${this.time(view.expires_at)}, ${relativeTime(ends, this.clock.now())}`;
  });
  protected readonly ended = computed(() => this.time(this.view()?.expires_at));
  protected readonly decided = computed(() => this.time(this.view()?.decided_at));
  /** When the terminal used the approval, once it did. */
  protected readonly used = computed(() => (this.view()?.used_at ? this.time(this.view()?.used_at) : null));

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected retry(): void {
    void this.load(this.id());
  }

  private async load(id: string | undefined): Promise<void> {
    this.actionError.set(null);
    if (!id || !isConfirmationId(id)) {
      this.stage.set({kind: 'missing'});
      return;
    }
    this.stage.set({kind: 'loading'});
    // The status region is on the page before its text arrives, so screen readers announce it (a live region reads
    // changes only).
    setTimeout(() => {
      if (this.stage().kind === 'loading') this.status.set('Reading the request…');
    }, 100);
    try {
      const view = await firstValueFrom(this.api.get('/v1/auth/confirmations/{confirmationId}', {path: {confirmationId: id}}));
      this.keys = new Map();
      this.stage.set({kind: 'shown', view, justNow: false});
    } catch (error) {
      const failure = toApiError(error);
      this.stage.set(this.missing(failure) ? {kind: 'missing'} : {kind: 'error', failure});
    } finally {
      this.status.set('');
    }
  }

  /** Another person's confirmation answers 404 (getPersonConfirmation): the page cannot tell it from a wrong link. */
  private missing(failure: ApiError): boolean {
    return failure.status === 404 || failure.status === 403;
  }

  protected async answer(answer: Answer): Promise<void> {
    const view = this.view();
    if (!view || this.busy()) return;
    if (visibleState(view, this.clock.now()) !== 'pending') return;
    const key = this.keys.get(answer) ?? newIdempotencyKey();
    this.keys.set(answer, key);
    this.busy.set(answer);
    this.actionError.set(null);
    try {
      const path = answer === 'approve' ? '/v1/auth/confirmations/{confirmationId}:approve' : '/v1/auth/confirmations/{confirmationId}:decline';
      const next = await firstValueFrom(this.api.post(path, {path: {confirmationId: view.id}, idempotencyKey: key}));
      this.stage.set({kind: 'shown', view: next, justNow: true});
      this.focusResult();
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (failure.status === 409 || slug === 'transition-not-allowed') {
        // Expired, used, or answered from the terminal meanwhile: show what it is now.
        await this.load(view.id);
        this.focusResult();
      } else if (this.missing(failure)) {
        this.stage.set({kind: 'missing'});
        this.focusResult();
      } else {
        const what = answer === 'approve' ? 'approved' : 'declined';
        this.actionError.set(failure.unreachable ? `baton did not answer, so nothing was ${what}. Try again in a moment.` : `baton could not record your answer (${slug ?? failure.status}), so nothing was ${what}. Try again.`);
      }
    } finally {
      this.busy.set(null);
    }
  }

  /** After an answer the page's question changes, so focus moves to the new heading (WCAG 2.4.3). */
  private focusResult(): void {
    afterNextRender(() => this.result()?.nativeElement.focus(), {injector: this.injector});
  }

  private time(at: string | null | undefined): string {
    return at ? absoluteTime(new Date(at), this.clock.now(), this.zone) : '';
  }
}
