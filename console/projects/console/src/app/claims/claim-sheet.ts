import {Component, computed, inject, input, output, viewChild} from '@angular/core';
import {Sheet, StateChip, type Project} from 'baton-ui';
import {TimeControl} from '../core/time-control';
import {ClaimDetail} from './claim-detail';

/**
 * A claim in a side sheet (the board, and the claims map on narrow screens): the claim's details with their actions,
 * under the claim's pattern and state.
 */
@Component({
  selector: 'bt-claim-sheet',
  imports: [ClaimDetail, Sheet, StateChip],
  template: `
    <bt-sheet [open]="open()" [actionsOff]="actionsOff()" (backToNow)="time.backToNow()" (closed)="closed.emit()">
      <span sheet-title><code>{{ detail.claim() ? detail.pattern() : 'Claim' }}</code></span>
      @if (detail.claim()) {
        <span sheet-chips>
          @if (detail.live()) {
            <bt-state-chip group="claims" [state]="detail.style()" />
          } @else {
            <bt-state-chip group="claims" state="expired" [label]="detail.endedLabel()" />
          }
        </span>
      }
      <bt-claim-detail #detail [claimId]="claimId()" [project]="project()" [mapLink]="mapLink()" (changed)="changed.emit($event)" />
    </bt-sheet>
  `,
})
export class ClaimSheet {
  readonly claimId = input.required<string | null>();
  /** The project the claim belongs to, for its name, its policy and the reader's role. */
  readonly project = input<Project | null>(null);
  /** Shown on the board, where the claims map is one link away. */
  readonly mapLink = input<readonly string[] | null>(null);
  readonly closed = output<void>();
  /** A change the reader made (release, break): the page reloads what it shows. */
  readonly changed = output<{readonly claimId: string; readonly holderNow: string | null}>();
  private readonly detailRef = viewChild.required(ClaimDetail);
  protected readonly open = computed(() => this.claimId() !== null);
  protected readonly time = inject(TimeControl);
  /** While a past moment is shown the sheet says why it offers no action. */
  protected readonly actionsOff = computed(() => (this.time.active() ? `No actions while you look at ${this.time.moment()}.` : null));

  /** Reads the claim again, after a live change. */
  refresh(): void {
    this.detailRef().refresh();
  }
}
