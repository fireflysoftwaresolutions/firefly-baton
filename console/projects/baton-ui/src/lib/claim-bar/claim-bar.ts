import {Component, computed, inject, input, output} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {Claim, claimIsKey, claimPattern, claimStyle} from './claim-model';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {absoluteTime, relativeTime} from '../time/format';
import {Icon} from '../icon/icon';
import {STATES} from '../../brand/states';
import {count, firstName, ordinal, possessive} from '../text/words';

const SOON_SECONDS = 120;

/**
 * The baton: a claim as a pill holding the mode icon and the pattern, then the mode, the holder, the lease and the
 * queue in words. Pill and text are one button that opens the claim. Amber is the exclusive holder's alone.
 */
@Component({
  selector: 'bt-claim-bar',
  imports: [Icon, NgTemplateOutlet],
  template: `
    @if (interactive()) {
      <button type="button" class="claim" [attr.data-mode]="style()" [class.dense]="dense()" (click)="open.emit(claim())">
        <ng-container *ngTemplateOutlet="body" />
      </button>
    } @else {
      <span class="claim" [attr.data-mode]="style()" [class.dense]="dense()">
        <ng-container *ngTemplateOutlet="body" />
      </span>
    }
    <ng-template #body>
      <span class="baton" [class.words]="!isKey()">
        <bt-icon [name]="icon()" [size]="14" />
        <span class="pattern">{{ label() ?? pattern() }}<span class="vh">, {{ whose() }}, </span></span>
      </span>
      <span class="meta">
        @for (part of parts(); track $index) {
          @if (!$first) {
            <span class="sep" aria-hidden="true"> · </span><span class="vh">, </span>
          }
          @if (part.soon) {
            <span class="soon"><bt-icon name="triangle-alert" [size]="14" /> {{ part.text }}</span>
          } @else {
            <span>{{ part.text }}</span>
          }
        }
      </span>
    </ng-template>
  `,
  styleUrl: './claim-bar.css',
})
export class ClaimBar {
  readonly claim = input.required<Claim>();
  /** Adds the holder's first name, for rows that are not the holder's own. */
  readonly showHolder = input(false);
  /** For a shared claim: how many hold it. */
  readonly holders = input<number | undefined>(undefined);
  /** For a shared claim: the holders' first names ("Ben, Lea"), written instead of the count after the mode. */
  readonly holderNames = input<readonly string[] | undefined>(undefined);
  /** Replaces the pattern on the pill, for a tree node whose path the claim equals ("Ben", "3 holders"). */
  readonly label = input<string | undefined>(undefined);
  readonly dense = input(false);
  /** A bar inside a tree node is described by the node, not focused on its own. */
  readonly interactive = input(true);
  /** The pending handoff that carries the claim: it follows the handoff, not the holder's lease (R35.5). */
  readonly handoff = input<{readonly to: string; readonly until: string} | null>(null);
  readonly open = output<Claim>();

  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly style = computed(() => claimStyle(this.claim()));
  protected readonly icon = computed(() => STATES.claims[this.style()].icon);
  protected readonly pattern = computed(() => claimPattern(this.claim()));
  /** A git path stays in the code face; every other claim reads in plain words (D266). A label override keeps it. */
  protected readonly isKey = computed(() => this.label() !== undefined || claimIsKey(this.claim()));
  private readonly holderName = computed(() => this.claim().holder.member?.display_name ?? 'someone');

  private readonly lease = computed(() => {
    const end = this.claim().lease_end;
    if (!end || this.claim().state === 'waiting') return null;
    const at = new Date(end.at);
    const now = this.clock.now();
    const left = Math.round((at.getTime() - now.getTime()) / 1000);
    return {at, left, abs: absoluteTime(at, now, this.zone), rel: relativeTime(at, now)};
  });

  protected readonly parts = computed(() => {
    const claim = this.claim();
    if (this.style() === 'parked') {
      const until = claim.hold_until ?? claim.lease_end;
      const parts: {text: string; soon?: boolean}[] = [{text: `Parked for ${this.holderName()}`}];
      if (until) parts.push({text: `until ${absoluteTime(new Date(until.at), this.clock.now(), this.zone)}`});
      if (claim.queue_length > 0) parts.push({text: `${claim.queue_length} waiting`});
      return parts;
    }
    const parts: {text: string; soon?: boolean}[] = [{text: STATES.claims[this.style()].label}];
    if (claim.state === 'waiting') {
      if (claim.queue_position) parts.push({text: ordinal(claim.queue_position)});
      if (this.showHolder()) parts.push({text: firstName(this.holderName())});
      return parts;
    }
    const holders = this.holders();
    const names = this.holderNames();
    if (claim.mode === 'shared' && holders && holders > 1) parts.push({text: names?.length ? names.join(', ') : count(holders, 'holder')});
    else if (this.showHolder()) parts.push({text: firstName(this.holderName())});
    const handoff = this.handoff();
    const lease = this.lease();
    if (handoff) {
      parts.push({text: `in a handoff to ${handoff.to} until ${absoluteTime(new Date(handoff.until), this.clock.now(), this.zone)}`});
    } else if (lease) {
      if (lease.left <= 0) parts.push({text: 'lapses now', soon: true});
      else if (lease.left < SOON_SECONDS) parts.push({text: `lapses ${lease.rel}`, soon: true});
      else parts.push({text: `until ${lease.abs} (${lease.rel})`});
    }
    if (claim.queue_length > 0) parts.push({text: `${claim.queue_length} waiting`});
    return parts;
  });

  /** Read after the pattern by screen readers: who holds it, or whose request it is. */
  protected readonly whose = computed(() => {
    const claim = this.claim();
    if (claim.state === 'waiting') return `${possessive(this.holderName())} request`;
    if (this.style() === 'parked') return `parked for ${this.holderName()}`;
    const holders = this.holders();
    if (claim.mode === 'shared' && holders && holders > 1) return `shared by ${count(holders, 'holder')}`;
    return `held by ${this.holderName()}`;
  });
}
