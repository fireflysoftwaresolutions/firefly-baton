import {ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, linkedSignal, output, signal, viewChild} from '@angular/core';
import {
  BusyButton,
  ClaimPill,
  Clock,
  Icon,
  SessionPick,
  absoluteTime,
  acceptOutcome,
  acceptToast,
  claimTargets,
  declineLines,
  firstName,
  isCodingSession,
  possessive,
  type AcceptFacts,
  type ClaimTarget,
} from 'baton-ui';
import type {HandoffCard as HandoffNeed, Reader} from './board-model';
import {BoardStore} from './board-store';
import {Said} from './said';

const REASON_MIN = 10;
const REASON_MAX = 2000;
let next = 0;

/**
 * A handoff waiting for the reader: who sends it and until when, the claims it carries, its current state folded,
 * "Give the claims to" with the outcome line, then Accept handoff (the one amber button) and Decline…, which opens
 * the reason field in place with what declining does (docs/design/mcp-app.md, Actions).
 */
@Component({
  selector: 'bt-handoff-card',
  imports: [BusyButton, ClaimPill, Icon, SessionPick, Said],
  template: `
    <article class="card need" [attr.aria-labelledby]="id + '-t'">
      <header>
        <span class="kind asks"><bt-icon name="send" /></span>
        <div class="t">
          <h3 [id]="id + '-t'">{{ need().title }}</h3>
          <p class="meta">{{ need().meta }}</p>
        </div>
      </header>
      @if (handoff().claims.length) {
        <ul class="chips" aria-label="Claims it carries">
          @for (claim of handoff().claims; track claim.id) {
            <li><bt-claim-pill [claim]="claim" [reader]="reader().memberId" /></li>
          }
        </ul>
      }
      @if (handoff().context.current_state; as state) {
        <!-- Show all opens it in place and calls nothing: baton is told nothing for reading (D388). -->
        <bt-said [text]="state" [lines]="2" />
      }
      @if (declining()) {
        <!-- No form submission: a host's sandboxed frame may not allow forms, so the buttons act on click. -->
        <div class="reason" role="group" [attr.aria-label]="'Decline the handoff from ' + senderName()" (keydown.escape)="closeDecline()">
          <label class="field" [for]="id + '-why'">
            Why are you declining? {{ senderFirst() }} sees this.
            <textarea
              #why
              [id]="id + '-why'"
              rows="3"
              [attr.maxlength]="max"
              [attr.aria-invalid]="tooShort() ? 'true' : null"
              [attr.aria-describedby]="tooShort() ? id + '-short' : null"
              [value]="reason()"
              (input)="reason.set(why.value)"
            ></textarea>
          </label>
          @if (tooShort()) {
            <p class="error" [id]="id + '-short'"><bt-icon name="circle-alert" [size]="14" />Write at least 10 characters, so {{ senderFirst() }} knows why.</p>
          }
          @for (line of declineSays(); track $index) {
            <p class="consequence">{{ line }}</p>
          }
          <div class="actions">
            <button type="button" class="btn" [btBusy]="busy() === 'decline'" (click)="decline()">{{ busy() === 'decline' ? 'Declining…' : 'Decline handoff' }}</button>
            <button type="button" class="btn quiet" [disabled]="busy() === 'decline'" (click)="closeDecline()">Cancel</button>
          </div>
        </div>
      } @else {
        @if (pick().choices.length) {
          <bt-session-pick [choices]="pick().choices" [(chosen)]="chosen" [project]="projectName()" [claims]="handoff().claims" [parkedUntil]="parkedUntil()" [maxHoldHours]="maxHoldHours()" />
        }
        @if (outcome(); as outcome) {
          <p class="consequence">{{ outcome }}</p>
        }
      }
      @if (problem(); as problem) {
        <p class="problem" role="status"><bt-icon name="circle-alert" [size]="14" />{{ problem }}</p>
      }
      @if (!declining()) {
        <footer>
          <button type="button" class="btn primary" data-first [btBusy]="busy() === 'accept'" (click)="accept()">{{ busy() === 'accept' ? 'Accepting…' : 'Accept handoff' }}</button>
          <button #declineButton type="button" class="btn quiet" [disabled]="!!busy()" (click)="openDecline()">Decline…</button>
        </footer>
      }
    </article>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {style: 'display: block'},
})
export class HandoffCard {
  readonly need = input.required<HandoffNeed>();
  readonly reader = input.required<Reader>();
  readonly projectName = input.required<string>();
  /** The handoff is answered: the board says how, and moves focus. */
  readonly done = output<string>();

  protected readonly store = inject(BoardStore);
  private readonly clock = inject(Clock);
  protected readonly id = `bt-handoff-${next++}`;
  protected readonly max = REASON_MAX;
  /** The project's policy, from the answer the card comes from. */
  private readonly limits = computed(() => this.need().limits);
  protected readonly maxHoldHours = computed(() => this.limits().max_hold_minutes / 60);

  protected readonly handoff = computed(() => this.need().handoff);
  protected readonly senderName = computed(() => this.handoff().sender.member?.display_name ?? 'the sender');
  protected readonly senderFirst = computed(() => firstName(this.senderName()));
  private readonly mySessions = computed(() => {
    const member = this.reader().memberId;
    return (this.store.snapshot()?.sessions ?? []).filter((session) => !!member && session.member?.id === member);
  });
  protected readonly pick = computed(() => claimTargets(this.mySessions(), this.handoff().sender.session?.id ?? null, this.handoff().claims));
  protected readonly chosen = linkedSignal<ClaimTarget | null>(() => this.pick().preselected);
  protected readonly parkedUntil = computed(() => absoluteTime(new Date(this.clock.now().getTime() + this.limits().max_hold_minutes * 60_000), this.clock.now(), this.store.zone()));
  private readonly firstWaiters = computed(() => {
    const keys = new Set(this.handoff().claims.map((claim) => claim.resource_key));
    return (this.store.snapshot()?.claims ?? []).filter((claim) => claim.state === 'waiting' && claim.queue_position === 1 && keys.has(claim.resource_key));
  });
  private readonly facts = computed<AcceptFacts>(() => ({
    claims: this.handoff().claims,
    firstWaiters: this.firstWaiters(),
    items: this.need().items,
    runs: this.handoff().runs.length,
    project: this.projectName(),
    parkedUntil: this.parkedUntil(),
    maxHoldHours: this.maxHoldHours(),
    connectorLeaseMinutes: this.limits().connector_claim_lease_minutes,
  }));
  protected readonly outcome = computed(() => {
    const target = this.chosen();
    const now = this.clock.now();
    const after = (minutes: number) => absoluteTime(new Date(now.getTime() + minutes * 60_000), now, this.store.zone());
    // A chat's git-path claims end 10 minutes after its last call (ADR 0040); its other claims after the project's connector lease.
    if (target?.kind === 'session' && !isCodingSession(target.session)) return acceptOutcome(target, this.facts(), {code: after(10), other: after(this.limits().connector_claim_lease_minutes)});
    return acceptOutcome(target, this.facts());
  });
  private readonly senderLive = computed(() => {
    const session = this.handoff().sender.session?.id;
    return (this.store.snapshot()?.sessions ?? []).some((one) => one.id === session && (one.state === 'active' || one.state === 'idle'));
  });
  protected readonly declineSays = computed(() => declineLines(this.senderName(), this.senderLive(), this.handoff().claims, this.firstWaiters(), this.need().items, this.handoff().runs.length));

  protected readonly declining = signal(false);
  protected readonly reason = signal('');
  protected readonly tooShort = signal(false);
  /** The answer being sent: only its button works, and the other way out waits for baton's answer. */
  protected readonly busy = signal<'accept' | 'decline' | null>(null);
  protected readonly problem = signal<string | null>(null);
  private readonly why = viewChild<ElementRef<HTMLTextAreaElement>>('why');
  private readonly declineButton = viewChild<ElementRef<HTMLButtonElement>>('declineButton');

  protected async accept(): Promise<void> {
    const target = this.chosen();
    const args: Record<string, unknown> = {handoff: this.handoff().id, action: 'accept'};
    if (target?.kind === 'session') args['claims_session'] = target.session.id;
    await this.run('accept', args, () => acceptToast(target, this.handoff().claims, this.projectName(), this.parkedUntil()));
  }

  protected openDecline(): void {
    this.problem.set(null);
    this.declining.set(true);
    setTimeout(() => this.why()?.nativeElement.focus());
  }

  protected closeDecline(): void {
    // While the decline is sent, the reason stays open: Esc would otherwise bring back an Accept nobody pressed.
    if (this.busy() === 'decline') return;
    this.declining.set(false);
    this.tooShort.set(false);
    setTimeout(() => this.declineButton()?.nativeElement.focus());
  }

  protected async decline(): Promise<void> {
    const reason = this.reason().trim();
    if (reason.length < REASON_MIN) {
      this.tooShort.set(true);
      this.why()?.nativeElement.focus();
      return;
    }
    this.tooShort.set(false);
    const back = this.handoff().claims.length ? (this.senderLive() ? ` The claims went back to ${possessive(this.senderName())} session.` : ' The claims were released.') : '';
    await this.run('decline', {handoff: this.handoff().id, action: 'decline', reason}, () => `Declined.${back}`);
  }

  private async run(action: 'accept' | 'decline', args: Record<string, unknown>, said: () => string): Promise<void> {
    this.busy.set(action);
    this.problem.set(null);
    const message = said();
    const outcome = await this.store.act('baton_handoff_respond', args);
    this.busy.set(null);
    if (outcome.ok) this.done.emit(message);
    else this.problem.set(outcome.message);
  }
}
