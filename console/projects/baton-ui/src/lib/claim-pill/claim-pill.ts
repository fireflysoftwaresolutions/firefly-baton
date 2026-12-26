import {ChangeDetectionStrategy, Component, computed, inject, input} from '@angular/core';
import type {Claim} from '../api';
import {actingWords} from '../attribution/agents';
import {Icon} from '../icon/icon';
import {StateChip} from '../state-chip/state-chip';
import {count, ordinal} from '../text/words';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {absoluteTime, relativeTime} from '../time/format';
import {modeIcon, modeWord, pillMode, resourceWords} from './claim-words';

let next = 0;

const CHIP_STATE: Record<string, string> = {
  exclusive: 'exclusive',
  shared: 'shared',
  intent: 'intent',
  waiting: 'waiting',
  parked: 'parked',
  conflict: 'conflict',
  expired: 'expired',
};

/**
 * The claim pill, the baton (DESIGN.md, Chips and claim pills): the mode's fill and border (amber with its gold edge
 * for exclusive), the mode icon, and the resource as a person names it. Everything else is in its popover: the
 * resource with its kind and source, the claim as a chip, who holds it with which agent, until when, who waits, and
 * the actions projected as `[pill-action]` ("Open in the claims map").
 */
@Component({
  selector: 'bt-claim-pill',
  imports: [Icon, StateChip],
  template: `
    <button type="button" class="pill" [class]="'m-' + mode()" [attr.popovertarget]="popId" [attr.aria-label]="spoken()">
      <bt-icon [name]="icon()" [size]="14" />
      <span class="lbl" [class.key]="words().key">{{ words().label }}</span>
    </button>
    <div class="pop" popover role="dialog" [id]="popId" [attr.aria-labelledby]="popId + '-t'">
      <header>
        <bt-icon [name]="words().icon" [size]="20" />
        <div class="t">
          <h3 [id]="popId + '-t'"><span [class.key]="words().key">{{ words().label }}</span></h3>
          <p class="meta">{{ words().where }}</p>
        </div>
        <!-- A popover that is a dialog has a visible Close (DESIGN.md, Overlays): a phone shows no outside to tap. -->
        <button type="button" class="btn quiet icon pop-close" aria-label="Close" [attr.popovertarget]="popId" popovertargetaction="hide"><bt-icon name="x" /></button>
      </header>
      <dl class="facts">
        @if (mode() === 'waiting') {
          <dt>Request</dt>
          <dd><bt-state-chip group="claims" state="waiting" />{{ place() ? ' ' + place() + ' in line' : '' }}</dd>
          @if (since(); as since) {
            <dt>Since</dt>
            <dd>{{ since }}</dd>
          }
          <dt>Asked by</dt>
          <dd>{{ holderLine() }}</dd>
          @if (claim().reason; as reason) {
            <dt>Why</dt>
            <dd dir="auto">“{{ reason.text }}”</dd>
          }
        } @else {
          <dt>Claim</dt>
          <dd><bt-state-chip group="claims" [state]="chipState()" />{{ claim().enforcement === 'advisory' ? ' advisory' : '' }}</dd>
          <dt>Held by</dt>
          <dd>{{ holderLine() }}</dd>
          @if (past()) {
            @if (heldSince(); as since) {
              <dt>Held since</dt>
              <dd>{{ since }}</dd>
            }
          } @else if (until(); as until) {
            <dt>Until</dt>
            <dd>{{ until }}</dd>
          }
          <dt>Waiting</dt>
          <dd>{{ waitingLine() }}</dd>
        }
      </dl>
      @if (claim().enforcement === 'advisory') {
        <p class="meta">Advisory: baton keeps agents that ask from colliding; an edit made outside baton is not stopped.</p>
      }
      <footer><ng-content select="[pill-action]" /></footer>
    </div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    :host {
      display: contents;
    }
  `,
})
export class ClaimPill {
  readonly claim = input.required<Claim>();
  /** The reader's member id: their own claims read "you". */
  readonly reader = input<string | null>(null);
  /** Who waits, when the page knows it ("Ben Okafor, 1st, since 10:31"); otherwise the queue's length. */
  readonly waiting = input<string | null>(null);
  /** At a past moment the claim says since when it was held, with no lease countdown. */
  readonly past = input(false);

  protected readonly popId = `bt-claim-${next++}`;
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly mode = computed(() => pillMode(this.claim()));
  protected readonly icon = computed(() => modeIcon(this.mode()));
  protected readonly words = computed(() => resourceWords(this.claim().resource, this.claim().source));
  protected readonly chipState = computed(() => CHIP_STATE[this.mode()]);
  private readonly mine = computed(() => {
    const member = this.claim().holder.member;
    return !!member && member.id === this.reader();
  });
  private readonly holderName = computed(() => (this.mine() ? 'you' : (this.claim().holder.member?.display_name ?? 'a former member')));
  protected readonly holderLine = computed(() => {
    const holder = this.claim().holder;
    const who = this.mine() ? 'You' : this.holderName();
    return holder.agent ? `${who}, ${actingWords(holder.agent, holder.device)}` : who;
  });
  protected readonly until = computed(() => {
    const end = this.claim().lease_end?.at;
    if (!end) return null;
    const at = new Date(end);
    const now = this.clock.now();
    return `${absoluteTime(at, now, this.zone)} (${relativeTime(at, now)})`;
  });
  protected readonly heldSince = computed(() => {
    const granted = this.claim().granted_at;
    return granted ? absoluteTime(new Date(granted), this.clock.now(), this.zone) : null;
  });
  protected readonly place = computed(() => {
    const position = this.claim().queue_position;
    return position ? ordinal(position) : null;
  });
  protected readonly since = computed(() => {
    const asked = this.claim().requested_at;
    if (!asked) return null;
    const at = new Date(asked);
    const now = this.clock.now();
    return `${absoluteTime(at, now, this.zone)} (${relativeTime(at, now)})`;
  });
  protected readonly waitingLine = computed(() => {
    const given = this.waiting();
    if (given) return given;
    const length = this.claim().queue_length;
    return length > 0 ? `${count(length, 'person', 'people')} waiting` : 'Nobody';
  });
  protected readonly spoken = computed(() => {
    const words = this.words();
    const mode = this.mode();
    const claim = this.claim();
    const parts = [words.label, words.phrase];
    if (mode === 'waiting') {
      parts.push(`${this.mine() ? 'you wait' : `${this.holderName()} waits`}${this.place() ? `, ${this.place()}` : ''}`);
      return parts.join(', ');
    }
    parts.push(modeWord(mode));
    if (claim.enforcement === 'advisory') parts.push('advisory');
    parts.push(`held by ${this.holderName()}`);
    const end = claim.lease_end?.at;
    if (this.past()) {
      if (this.heldSince()) parts.push(`held since ${this.heldSince()}`);
    } else if (end && mode !== 'expired') parts.push(`until ${absoluteTime(new Date(end), this.clock.now(), this.zone)}`);
    if (claim.queue_length > 0) parts.push(`${claim.queue_length} waiting`);
    return parts.join(', ');
  });
}
